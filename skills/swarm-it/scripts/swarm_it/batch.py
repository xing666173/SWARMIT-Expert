"""Match a complete unbound wave using only recorded order, permits and callbacks."""

from __future__ import annotations

from collections import deque

from .common import SwarmError, require


GRANT = ("permitted", "dispatch_seq", "dispatch_kind", "grant_exclusions")
LAUNCH = ("launch_seen", "launch_seq")


def fits(source, target):
    """The target must have existed and had an empty directory at grant time."""
    seq = source.get("dispatch_seq", source.get("launch_seq"))
    return (seq is None or seq > target.get("reserved_seq", 0)) and target["key"] not in source.get(
        "grant_exclusions", ()
    )


def _match(options):
    """Bipartite matching via augmenting paths. No recursion or factorial search."""
    assigned = {}
    owner = {}
    for start in sorted(options, key=lambda k: (len(options[k]), k)):
        queue = deque([start])
        previous = {}
        while queue:
            key = queue.popleft()
            for permit in options[key]:
                if permit in previous:
                    continue
                previous[permit] = key
                if permit in owner:
                    queue.append(owner[permit])
                    continue
                # Move only anonymous permits along this path. No ledger writes.
                while permit is not None:
                    key = previous[permit]
                    owner[permit] = key
                    permit, assigned[key] = assigned.get(key), permit
                queue.clear()
                break
        if start not in assigned:
            raise SwarmError(
                "Cannot match each batch permit to the reservation, launch and stop order. "
                "Check the native records"
            )
    return assigned


def recover_mixed(reservations, claims):
    """Move whole provisional bundles when an invalidated editor holds another kind."""
    rows = {}
    for row in reservations:
        if type(row.get("reserved_seq")) is not int or row.get("agent") or row.get("subject"):
            continue
        if row.get("permitted"):
            seq = row.get("dispatch_seq")
            kind = row.get("dispatch_kind")
            if type(seq) is not int or not fits(row, row) or kind not in {"spawn", "followup"}:
                continue
            if row.get("launch_seen") and not (
                kind == "spawn" and type(row.get("launch_seq")) is int and row["launch_seq"] >= seq
            ):
                continue
            if row.get("invalid_source") and row.get("launch_seq", seq) >= row.get("invalidated_seq", 0):
                continue
        elif row.get("invalid_source") or row.get("launch_seen"):
            continue
        rows[row["key"]] = row
    valid = {key for key, row in rows.items() if not row.get("invalid_source")}
    if len(valid) == len(rows) or not claims.keys() <= valid:
        return False
    # A batch will pair the claimed launches with their grants independently.
    # A spare launch stays attached to its grant across an invalidation.
    tokens = {subject[:16] for subject, prior, _ in claims.values() if prior is None}
    launches = {r["launch_seen"]: r["launch_seq"] for r in rows.values() if r.get("launch_seen") in tokens}
    if tokens != launches.keys():
        return False

    def allowed(source, target):
        if not fits(source, target):
            return False
        if target.get("invalid_source"):
            return source.get("launch_seq", source.get("dispatch_seq", 0)) < target["invalidated_seq"]
        if target["key"] not in claims:
            return True
        subject, prior, latest = claims[target["key"]]
        if prior is None:
            return source.get("launch_seen") in tokens and source["dispatch_seq"] <= launches[subject[:16]]
        return (
            source.get("dispatch_kind") == "followup"
            and source["dispatch_seq"] > prior
            and (latest is None or latest <= prior or source["dispatch_seq"] <= latest)
        )

    options = {
        key: sorted((k for k, source in rows.items() if allowed(source, target)), key=lambda k: k != key)
        for key, target in rows.items()
    }
    chosen = _match(options)
    bundles = {k: {f: r.pop(f) for f in GRANT + LAUNCH if f in r} for k, r in rows.items()}
    for key, source in chosen.items():
        rows[key].update(bundles[source])
    return True


def assign(waiting, claims):
    """Return receipt bundles by key. Claims contain (subject, previous stop, latest stop)."""
    require(
        len(waiting) == len(claims) >= 2 and {r["key"] for r in waiting} == set(claims),
        "Batch registration must cover each pending reservation exactly once",
    )
    require(
        len({claim[0][:16] for claim in claims.values()}) == len(claims),
        "Batch registration requires distinct thread IDs",
    )
    grants = {}
    launches = {}
    for row in waiting:
        seq = row.get("dispatch_seq")
        kind = row.get("dispatch_kind")
        require(
            type(seq) is int
            and seq not in grants
            and row.get("permitted")
            and kind in {"spawn", "followup"}
            and type(row.get("reserved_seq")) is int,
            "Batch registration requires complete native permits and reservation sequence numbers. "
            "Register message follow-ups separately",
        )
        grants[seq] = row
        if kind == "spawn":
            token = row.get("launch_seen")
            require(
                token and token not in launches and type(row.get("launch_seq")) is int,
                "The first launch lacks a distinct SubagentStart receipt",
            )
            launches[token] = {name: row[name] for name in LAUNCH}
        else:
            require(not row.get("launch_seen"), "A follow-up permit cannot use a first launch receipt")

    options, callbacks = {}, {}
    for row in waiting:
        key = row["key"]
        subject, prior, latest = claims[key]
        if prior is None:
            kind = "spawn"
            callback = launches.get(subject[:16])
            require(callback, "Batch registration must verify the thread ID for each first launch")
            low, high = 0, callback["launch_seq"]
            callbacks[key] = callback
        else:
            kind = "followup"
            # A previous turn's stop is a lower bound, never proof of this turn.
            low, high = prior, latest if latest is not None and latest > prior else None
            callbacks[key] = {}
        options[key] = sorted(
            seq
            for seq, grant in grants.items()
            if grant["dispatch_kind"] == kind
            and seq > low
            and (high is None or seq <= high)
            and fits(grant, row)
        )
    chosen = _match(options)
    return {
        key: {name: grants[seq][name] for name in GRANT if name != "grant_exclusions"} | callbacks[key]
        for key, seq in chosen.items()
    }
