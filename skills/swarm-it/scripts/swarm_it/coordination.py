"""Read-only, version-scoped coordination projection. No clocks, I/O or host inferences."""

from __future__ import annotations

from collections import defaultdict

from . import model
from .exchange import WORKING, unresolved


def _working(row):
    return row["status"] in WORKING and not row.get("host_stopped") and not row.get("invalid_source")


def _relations(tasks, active_rows, active):
    """The plan describes possible collaboration. It does not establish a transfer."""
    routes = defaultdict(list)
    for key, row in active_rows.items():
        if not row.get("sources") and not row.get("previous_sources"):
            routes[row["task"]].append(key)
    peers, competitions = [], []
    for tid, task in tasks.items():
        if len(routes[tid]) > 1:
            competitions.append(dict(task=tid, keys=routes[tid]))
        elif routes[tid]:
            for other in task.get("peers", ()):
                if tid >= other or len(routes[other]) != 1 or tid not in tasks[other].get("peers", ()):
                    continue
                left, right = routes[tid][0], routes[other][0]
                enabled = active and _working(active_rows[left]) and _working(active_rows[right])
                peers.append(dict(left=left, right=right, active=enabled))
    return peers, competitions


def _impact(tasks, producer):
    """List task IDs, not agents. Only an upstream dispute warrants dependency traversal."""
    children = defaultdict(list)
    for task in tasks.values():
        for parent in task.get("depends", ()):
            children[parent].append(task["id"])
    impacted = {producer}
    queue = [producer]
    while queue:
        for task in children[queue.pop()]:
            if task not in impacted:
                impacted.add(task)
                queue.append(task)
    return [tid for tid in tasks if tid in impacted]


def _edge(msg, rows):
    sender, recipient = msg["sender"], msg["recipient"]
    keys = {sender, recipient} - {"main"}
    if msg.get("source"):
        keys.add(msg["source"])
    return dict(
        id=msg["id"],
        sender=sender,
        recipient=recipient,
        direction="down" if sender == "main" else "up" if recipient == "main" else "peer",
        kind=msg.get("kind"),
        status=msg["status"],
        source=msg.get("source"),
        correction=msg.get("correction"),
        replaces=msg.get("replaces"),
        replacement=msg.get("replacement"),
        reply_to=msg.get("reply_to"),
        historical=any(key not in rows or rows[key]["status"] == "stopped" for key in keys),
        actor="",
        action="",
        affected=[],
    )


def _issue(msg, rows, messages, positions, fixes, selected, peers):
    """Do not infer a replacement or signature from matching file or route names."""
    sender, recipient = msg["sender"], msg["recipient"]
    route = (sender, recipient)
    if sender == recipient or not ({sender, recipient} - {"main"} <= rows.keys()):
        return "Check the version and round for both sender and recipient"
    if "main" not in route and frozenset(route) not in peers:
        return "These tasks are not peers. Check the confirmed diagram"
    if source := msg.get("source"):
        producer = rows.get(source)
        if not (
            sender == "main"
            and recipient in rows
            and producer
            and producer["status"] == "selected"
            and selected.get(producer["task"]) == source
            and rows[recipient].get("inputs", {}).get(producer["task"]) == source
            and msg.get("files")
            and producer.get("artifacts") == msg["files"]
        ):
            return "Verify the selected version, downstream inputs and handoff manifest before accepting"
    for attr, opposite in (("replacement", "replaces"), ("replaces", "replacement")):
        if ref := msg.get(attr):
            other = messages.get(ref)
            if not (
                other
                and (positions[ref] > positions[msg["id"]]) == (attr == "replacement")
                and other is not msg
                and (msg if attr == "replacement" else other)["status"] == "rejected"
                and other["status"] in {"rejected", "pending"}
                and other.get(opposite) == msg["id"]
                and route == (other["sender"], other["recipient"])
                and other.get("kind") == msg.get("kind")
            ):
                return "Check the original and replacement records. Do not reuse the previous receipt"
    if cid := msg.get("correction"):
        if fixes.get((sender, cid), {}).get("message") != msg["id"]:
            return "Check the rejected message and the correction ID for this round"
    return ""


def _message_step(msg, rows, fixes):
    sender, recipient = msg["sender"], msg["recipient"]
    if any(not _working(rows[key]) for key in {sender, recipient} - {"main"}):
        return (
            "main",
            "stop",
            "Verify both parties' active assignments and sources. "
            "Only the recipient can acknowledge receipt",
        )
    if msg["status"] == "pending":
        text = (
            "Compute each file hash and check the content before accepting or rejecting"
            if msg.get("files")
            else "Check the content before accepting or rejecting"
        )
        return recipient, "receipt", text
    if msg.get("replacement"):
        return None
    if msg.get("source"):
        return (
            "main",
            "source",
            "Check the downstream environment and selected source. "
            "Identify affected assignments before deciding on reassignment or rework",
        )
    if sender == "main":
        return "main", "replace", "Revise the main agent's message and send a replacement"
    if not msg.get("correction"):
        return (
            "main",
            "correct",
            "Check the rejected original against the requirements and send the sender a linked correction",
        )
    fix = fixes[sender, msg["correction"]]
    if not fix.get("ack"):
        return None  # Ordered acknowledgements belong to the correction queue.
    return (
        sender,
        "replace",
        "Make and test the requested changes, then send a replacement linked to the rejected message",
    )


def _correction_status(row, fix, messages, verified):
    """Acknowledgement, peer acceptance, submission and independent review are distinct."""
    if row["status"] in {"stopped", "superseded"}:
        return "retired"
    if fix.get("version", row["version"]) != row["version"] or fix.get("key", row["key"]) != row["key"]:
        return "conflict"
    if mid := fix.get("message"):
        msg = messages.get(mid)
        if not msg or msg["sender"] != row["key"] or msg.get("correction") != fix.get("id"):
            return "conflict"
    if fix.get("retest"):
        if fix.get("passed") is False:
            return "failed"
        if fix.get("passed") is not True:
            return "unverified"
        if row["key"] not in verified:
            try:
                model.verify_corrections(row, reviewed=True)
            except (ValueError, KeyError, TypeError):
                verified[row["key"]] = False
            else:
                verified[row["key"]] = True
        return "passed" if verified[row["key"]] else "conflict"
    if row["status"] == "submitted":
        return "review"
    if not fix.get("ack"):
        return "ack"
    if mid and messages[mid]["status"] == "rejected":
        return "handoff"
    return "rework"


def analyze(s):
    """Project an owner's detached snapshot. Never use this as a dispatch or approval gate."""
    version = s["plan"]["version"]
    tasks = {t["id"]: t for t in s["plan"]["tasks"]}
    rows = {r["key"]: r for r in model.current(s)}
    messages = {m["id"]: m for m in s.get("messages", ()) if m["version"] == version}
    positions = {mid: index for index, mid in enumerate(messages)}
    fixes = {
        (r["key"], c.get("id") or f"C{i}"): c
        for r in s["rows"]
        if r["version"] == version
        for i, c in enumerate(r.get("corrections", ()), 1)
    }
    active = s["phase"] == "active" and bool(s.get("confirmed"))
    paused = s["phase"] == "paused"
    peers, competitions = _relations(tasks, rows, active)
    pairs = {frozenset((p["left"], p["right"])) for p in peers}
    edges, actions, corrections = [], [], []
    counts = dict(peer=0, up=0, down=0, source=0, open=0, corrections=len(fixes), stale=0)
    affected, waiting = set(), set()
    impacts, verified = {}, {}

    def add(ref, key, actor, kind, text, *, item=None):
        priority = "normal" if kind in {"receipt", "review", "rework"} else "urgent"
        if item is not None:
            item.update(actor=actor, action=text)
        actions.append(dict(id=ref, key=key, actor=actor, kind=kind, priority=priority, action=text))

    for mid, msg in messages.items():
        edge = _edge(msg, rows)
        edges.append(edge)
        counts[edge["direction"]] += 1
        counts["source"] += bool(edge["source"])
        if not unresolved(msg):
            continue
        counts["open"] += 1
        waiting.update((msg["sender"], msg["recipient"]))
        if not active:
            continue
        key = msg["sender"] if msg["sender"] != "main" else msg["recipient"]
        if msg.get("needs_check"):
            add(
                mid,
                key,
                "main",
                "disposition",
                "Verify the impact of the stop, repeat the handoff if needed and record the outcome",
                item=edge,
            )
        elif issue := _issue(msg, rows, messages, positions, fixes, s.get("selected", {}), pairs):
            add(mid, key, "main", "conflict", issue, item=edge)
        elif step := _message_step(msg, rows, fixes):
            if step[1] == "source":
                producer = rows[msg["source"]]["task"]
                if producer not in impacts:
                    impacts[producer] = _impact(tasks, producer)
                    affected.update(impacts[producer])
                edge["affected"] = impacts[producer]
            if step[1] == "stop" and any(
                ep in rows
                and rows[ep]["status"] in model.LIVE
                and not _working(rows[ep])
                and (rows[ep].get("host_stopped") or rows[ep].get("invalid_source"))
                for ep in (msg["sender"], msg["recipient"])
            ):
                # The row below carries a single stop check even with many open messages.
                edge.update(actor=step[0], action=step[2])
            else:
                add(mid, key, *step, item=edge)

    next_ack, reworking = set(), {}
    for (key, cid), fix in fixes.items():
        row = rows.get(key)
        status = _correction_status(row, fix, messages, verified) if row else "retired"
        item = dict(id=cid, key=key, message=fix.get("message"), status=status, actor="", action="")
        corrections.append(item)
        if not active or not row:
            continue
        if status == "conflict":
            add(
                cid,
                key,
                "main",
                "conflict",
                "Verify the correction record against the round, originals and review evidence",
                item=item,
            )
        elif status == "review":
            item.update(actor="main", action="Independently review this round's revised submission")
        elif _working(row):
            if status == "ack":
                if key not in next_ack:
                    add(
                        cid,
                        key,
                        key,
                        "ack",
                        "Acknowledge each instruction yourself in order and keep the evidence from "
                        "before the correction",
                        item=item,
                    )
                    next_ack.add(key)
                    if mid := item["message"]:
                        edge = edges[positions[mid]]
                        if not edge["actor"]:
                            edge.update(actor=key, action=item["action"])
                else:
                    item["status"] = "queued"
            elif (
                status == "rework"
                and key not in waiting
                and row["task"] not in affected
                and not row.get("blocker")
            ):
                reworking.setdefault(key, []).append(item)

    for key, row in rows.items():
        status = row["status"]
        if status in model.LIVE and row.get("stale"):
            counts["stale"] += 1
        if not (active or paused):
            continue
        if status in model.LIVE:
            if row.get("host_stopped") or row.get("invalid_source"):
                add(
                    key,
                    key,
                    "main",
                    "stop",
                    "Verify the stop and its impact. Preserve the workspace and evidence",
                )
            elif paused:
                if status == "reserved":
                    add(
                        key,
                        key,
                        "main",
                        "stop",
                        "Verify the unregistered agent has stopped, then record the stop",
                    )
                elif status != "paused":
                    add(key, key, key, "hold", "Pause at a safe checkpoint and report progress")
            elif row.get("stale"):
                add(
                    key,
                    key,
                    "main",
                    "stale",
                    "Needs verification. Check the artifacts and native status before following up",
                )
            elif row.get("blocker"):
                add(
                    key,
                    key,
                    "main",
                    "blocker",
                    "Check the blocker and its impact. Resolve the dependency or verify whether "
                    "reassignment is possible",
                )
            elif key in reworking and key not in next_ack:
                text = "Retest the correction and submit new file hashes and evidence"
                for item in reworking[key]:
                    item.update(actor=key, action=text)
                add(key, key, key, "rework", text)
        elif active and status == "submitted":
            add(
                key,
                key,
                "main",
                "review",
                "Check this round's files, correction records and test evidence. Review independently",
            )
        elif active and status in {"failed", "stopped"} and row["task"] not in s["selected"]:
            add(
                key,
                key,
                "main",
                "retry",
                "Check the stop or failure evidence, then compare remaining candidates or reassign",
            )

    actions.sort(key=lambda a: a["priority"] != "urgent")
    return dict(
        version=version,
        seq=s["seq"],
        counts=counts,
        edges=edges,
        actions=actions,
        corrections=corrections,
        peers=peers,
        competitions=competitions,
    )
