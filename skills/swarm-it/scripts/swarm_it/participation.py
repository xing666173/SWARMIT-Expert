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
        f"当前仅 {count} 个分工，至少需要 {MINIMUM} 名不同原生子代理。"
        "若任务无法细分，请安排同题独立方案，以同一标准复验后择优或合并。"
        "请修订任务图并重新确认。容量不足可分批执行。"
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
        require(pair not in editors, "已接手合并原稿的线程不能再独立完成同题候选，请另派新子代理")
        require(
            routes.setdefault(pair, row["variant"]) == row["variant"],
            "同题独立候选不能复用另一候选的原生线程，请另派新子代理",
        )


def check_start(s):
    """Reject a binding that would leave too few independent assignments."""
    stats = summary(s)
    require(
        stats["fresh_needed"] <= stats["remaining"],
        f"本版至少需要 {MINIMUM} 名不同原生子代理，剩余分工不足。"
        "请核对在途任务并改用新线程，已停止的轮次需先 retry。",
    )
    _check_routes(s)


def check_result(s):
    """No start-only credit. Reviewed failures count as work, never as selected outputs."""
    stats = summary(s)
    require(
        stats["reviewed"] >= MINIMUM,
        f"只有 {stats['reviewed']} 名不同原生子代理已提交并完成复验，至少需要 {MINIMUM} 名。"
        "核实缺少的回报或改派，必要时更新任务图并重新确认。",
    )
    _check_routes(s)
