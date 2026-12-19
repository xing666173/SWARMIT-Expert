"""Current round addresses. Discovery never activates a handoff or modifies the plan."""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations

WORKING = {"running", "blocked", "correcting"}


def working(row):
    return row["status"] in WORKING and not row.get("host_stopped") and not row.get("invalid_source")


def _addresses(s, tasks, projected):
    # Include superseded rounds in the privacy check. Reassigning a former
    # competitor or merger to a single route cannot erase its prior context.
    version = s["plan"]["version"]
    private = set()
    busy = Counter()
    current = {}
    for row in s["rows"]:
        if row["version"] != version or row["task"] not in tasks:
            continue
        agent, subject = row.get("agent"), row.get("subject")
        names = {(k, v) for k, v in (("agent", agent), ("subject", subject)) if v}
        task = tasks[row["task"]]
        if len(task["variants"]) != 1 or row.get("sources") or row.get("previous_sources"):
            private.update(names)
        if not working(row) or row.get("local"):
            continue
        names.add(("task", row["task"]))
        busy.update(names)
        # The public board strips subjects. Never use this fallback for a send.
        if not subject and not (projected and "subject" not in row):
            continue
        if not agent or agent in {"main", "/root"} or not row.get("started_at"):
            continue
        current[row["key"]] = (row, names)
    return {
        key: row
        for key, (row, names) in current.items()
        if private.isdisjoint(names) and all(busy[name] == 1 for name in names)
    }


def links(s, *, key=None, projected=False):
    """Yield eligible pairs once for the board, or incident pairs with key first."""
    if s["phase"] != "active" or not s.get("confirmed"):
        return
    tasks = {t["id"]: t for t in s["plan"]["tasks"]}
    rows = _addresses(s, tasks, projected)
    if len(rows) < 2 or (key is not None and key not in rows):
        return
    children = defaultdict(set)
    for task in tasks.values():
        for parent in task["depends"]:
            children[parent].add(task["id"])

    ancestors = {}

    def upstream(tid):
        if tid not in ancestors:
            seen = set()
            pending = list(tasks[tid]["depends"])
            while pending:
                parent = pending.pop()
                if parent not in seen:
                    seen.add(parent)
                    pending.extend(tasks[parent]["depends"])
            ancestors[tid] = seen
        return ancestors[tid]

    ordered = sorted(rows.values(), key=lambda r: r["task"])
    pairs = (
        combinations(ordered, 2) if key is None else ((rows[key], r) for r in ordered if r["key"] != key)
    )
    for left, right in pairs:
        a, b = left["task"], right["task"]
        if a == b or a in upstream(b) or b in upstream(a):
            continue
        first, second = tasks[a], tasks[b]
        declared = b in first.get("peers", ()) and a in second.get("peers", ())
        if (
            declared
            or not set(first["requirements"]).isdisjoint(second["requirements"])
            or not set(first["depends"]).isdisjoint(second["depends"])
            or not children[a].isdisjoint(children[b])
        ):
            yield left, right, declared


def _entry(row, titles):
    return dict(key=row["key"], task=row["task"], title=titles[row["task"]], status=row["status"])


def directories(s) -> dict[str, list[dict]]:
    """Project all nonempty directories in one pass over the current relationships."""
    titles = {task["id"]: task["title"] for task in s["plan"]["tasks"]}
    result = defaultdict(list)
    for left, right, _ in links(s):
        result[left["key"]].append(_entry(right, titles))
        result[right["key"]].append(_entry(left, titles))
    return dict(result)


def directory(s, key) -> list[dict]:
    """Call after actor verification on the full ledger. Expose only plan titles and routing data."""
    if not key:
        return []
    titles = {task["id"]: task["title"] for task in s["plan"]["tasks"]}
    return [_entry(row, titles) for _, row, _ in links(s, key=key)]


def allowed(s, sender, recipient):
    return bool(sender) and any(row["key"] == recipient for _, row, _ in links(s, key=sender))
