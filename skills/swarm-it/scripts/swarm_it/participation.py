"""Minimum distinct native workers per confirmed plan, independently of host capacity."""

from __future__ import annotations

from .common import require
from .model import LIVE, TERMINAL

MINIMUM = 8


def plan_issue(plan):
    """Count independent assignments, including competitors on a single task."""
    count = sum(len(task["variants"]) for task in plan["tasks"])
    if count >= MINIMUM:
        return None
    return (
        f"The plan has only {count} assignments. At least {MINIMUM} distinct native subagents are "
        "required. "
        "If the work cannot be split further, assign independent variants of the same task. "
        "Review them against the same criteria, then select or merge. "
        "Revise the task diagram and confirm it again. Use batches if capacity is limited."
    )


def check_plan(plan):
    issue = plan_issue(plan)
    require(not issue, issue)


def _native(row):
    # runtime._worker verifies the host callback and excludes the owner before
    # registration. Names alone, permits and empty reservations are not identities.
    return (
        row.get("subject")
        and row.get("agent")
        and row["agent"] not in {"main", "/root"}
        and not row.get("local")
        and row.get("started_at")
    )


def _version_rows(s):
    # Rework supersedes even the losing competitors. Their participation
    # remains real, but their files are never reselected by this module.
    return {r["key"]: r for r in s["rows"] if r["version"] == s["plan"]["version"]}


def summary(s):
    """Replay committed transitions. Return counts, never native thread IDs."""
    rows = _version_rows(s)
    started, submitted, reviewed, busy = set(), set(), set(), set()
    peak = 0
    for event in s["events"]:
        key, kind = event["key"], event["kind"]
        row = rows.get(key)
        if not row or not _native(row):
            continue
        subject = row["subject"]
        if kind == "start" and key not in started:
            started.add(key)
            if not row.get("host_stopped") or row["host_stopped"] >= row["started_at"]:
                busy.add(subject)
                peak = max(peak, len(busy))
        elif key in started:
            if kind in {"stop", "submit", "SubagentStop", "superseded"}:
                busy.discard(subject)
            # A progress report does not prove authorship of a later submission.
            attributable = row.get("submitted_by") == "worker"
            if kind == "submit" and attributable and row["evidence"] and row["artifacts"]:
                submitted.add(key)
            if kind == "review" and key in submitted and row["review"]:
                reviewed.add(subject)

    # Forecast only viable unfinished registrations, not merely every thread
    # ever started. A stopped worker with no review must be replaced via retry.
    potential = set(reviewed)
    remaining = 0
    for key, row in rows.items():
        if row.get("invalid_source"):
            continue
        if row["status"] in {"pending", "reserved", "stopped"}:
            remaining += 1
        elif key in started and row["status"] in LIVE | {"submitted"}:
            potential.add(row["subject"])
    return {
        "minimum": MINIMUM,
        "distinct": len({rows[key]["subject"] for key in started}),
        "reviewed": len(reviewed),
        "peak": peak,
        "fresh_needed": 0 if s["phase"] in TERMINAL else max(0, MINIMUM - len(potential)),
        "remaining": remaining,
    }


def _check_routes(s):
    if not MINIMUM:
        return
    rows = _version_rows(s)
    routes, editors = {}, set()
    # A reserved merge can start after a later-created retry. Only its first
    # committed start gives the assigned worker access to the originals.
    for event in s["events"]:
        if event["kind"] != "start":
            continue
        row = rows.pop(event["key"], None)
        # An alias excluded from headcounts still cannot hide prior access.
        if not row or row.get("local") or not row.get("subject"):
            continue
        pair = (row["task"], row["subject"])
        if row["sources"]:
            editors.add(pair)
            continue
        if row.get("previous_sources"):
            continue  # Reworking a selected merge only carries reference keys.
        require(
            pair not in editors,
            "A thread that handled merge sources cannot produce an independent variant of the same task. "
            "Assign a new subagent",
        )
        require(
            routes.setdefault(pair, row["variant"]) == row["variant"],
            "Independent variants of the same task cannot share a native thread. Assign a new subagent",
        )


def check_start(s):
    """Reject a binding that would leave too few independent assignments."""
    stats = summary(s)
    require(
        stats["fresh_needed"] <= stats["remaining"],
        f"This version requires at least {MINIMUM} distinct native subagents. Too few assignments remain. "
        "Check active work and use new threads. Run retry first for stopped rounds.",
    )
    _check_routes(s)


def check_result(s):
    """No start-only credit. Reviewed failures count as work, never as selected outputs."""
    stats = summary(s)
    require(
        stats["reviewed"] >= MINIMUM,
        f"Only {stats['reviewed']} distinct native subagents have submitted work that has been reviewed. "
        f"At least {MINIMUM} are required. "
        "Check for missing reports or reassign. Update and reconfirm the task diagram if necessary.",
    )
    _check_routes(s)
