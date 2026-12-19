"""Planning contract and transitions with no host-side effects."""

from __future__ import annotations

import copy
import heapq
from collections import Counter, deque
from graphlib import CycleError, TopologicalSorter

from .common import clean, now, require, safe, slug, SwarmError
from .records import plan_hash

LIVE = {"reserved", "running", "blocked", "correcting", "paused"}
TERMINAL = {"delivered", "cancelled"}
REVIEWABLE = {"passed", "failed", "rejected", "selected"}
CLOSED = REVIEWABLE | {"stopped", "superseded"}
INVALID_SOURCE_STOP = (
    "Merge source invalid. Ask the agent to stop at a safe checkpoint, verify the stop and run stop"
)
PAUSED_SOURCE_STOP = (
    "Merge source invalid. Verify all unregistered agents have stopped and run stop for each before "
    "resuming"
)


def _list(value, field, empty=False):
    require(
        isinstance(value, list) and (empty or value),
        f"{field} must be a list" + ("" if empty else " and cannot be empty"),
    )
    return value


def _labels(items, field):
    items = _list(items, field)
    require(all(isinstance(x, dict) for x in items), f"Each entry in {field} must be an object")
    ids = [slug(x.get("id")) for x in items]
    require(len(ids) == len(set(i.lower() for i in ids)), f"Duplicate ID in {field}")
    return set(ids)


def _only(obj, keys):
    require(
        not set(obj).difference(keys.split()),
        "Unsupported plan fields · " + ", ".join(sorted(set(obj).difference(keys.split()))),
    )


def task_levels(tasks):
    """Return dependency waves, preserving plan order only within a wave."""
    deps = {task["id"]: tuple(task.get("depends", ())) for task in tasks}
    require(tasks and len(deps) == len(tasks), "The task list is empty or contains duplicate IDs")
    require(
        all(parent in deps for parents in deps.values() for parent in parents),
        "A dependency refers to an unknown task",
    )
    graph = TopologicalSorter(deps)
    graph.prepare()
    index = {name: i for i, name in enumerate(deps)}
    levels = []
    while graph.is_active():
        batch = sorted(graph.get_ready(), key=index.get)
        levels.append(batch)
        graph.done(*batch)
    return levels


def validate(plan):
    require(isinstance(plan, dict), "The plan must be a JSON object")
    _only(plan, "version goal clarifications planner requirements tasks")
    slug(plan.get("version"))
    clean(plan.get("goal"), "goal", 16000)
    clean(plan.get("planner"), "planner")
    # Preserve the exact submitted plan for confirmation and archived hashes.
    for item in _list(plan.get("clarifications", []), "clarifications", empty=True):
        clean(item, "clarifications")
    reqs = _labels(plan.get("requirements"), "requirements")
    tasks = _labels(plan.get("tasks"), "tasks")
    for r in plan["requirements"]:
        _only(r, "id text acceptance")
        clean(r.get("text"), "text")
        clean(r.get("acceptance"), "acceptance")
    covered, keys = set(), set()
    for task in plan["tasks"]:
        _only(task, "id title acceptance depends requirements variants peers")
        clean(task.get("title"), "title", 300)
        clean(task.get("acceptance"), "acceptance")
        for field, allowed in (("requirements", reqs), ("depends", tasks)):
            values = _list(task.get(field), field, field == "depends")
            require(
                all(isinstance(x, str) and x in allowed for x in values)
                and len(set(values)) == len(values),
                "Duplicate or unknown reference in " + field,
            )
        covered.update(task["requirements"])
        _labels(task.get("variants"), "variants")
        for v in task["variants"]:
            _only(v, "id tool checks reason")
            clean(v.get("tool"), "tool", 300)
            clean(v.get("reason"), "reason")
            for item in _list(v.get("checks"), "checks", True):
                clean(item, "Checkpoint")
            key = (task["id"] + "-" + v["id"]).lower()
            require(key not in keys, "Task and variant IDs form a duplicate key")
            keys.add(key)
    require(covered == reqs, "At least one requirement has no assigned task")
    try:
        levels = task_levels(plan["tasks"])
    except CycleError as exc:
        raise SwarmError("Dependency cycle detected") from exc
    indexed = {t["id"]: t for t in plan["tasks"]}
    ancestors = {}
    for wave in levels:
        for tid in wave:
            deps = indexed[tid]["depends"]
            ancestors[tid] = set(deps).union(*(ancestors[d] for d in deps))
    for tid, task in indexed.items():
        peers = _list(task.get("peers", []), "peers", True)
        require(all(isinstance(x, str) and x in indexed for x in peers), "Unknown task in peers")
        require(len(set(peers)) == len(peers), "Duplicate ID in peers")
        for other in peers:
            require(
                other != tid and tid in _list(indexed[other].get("peers", []), "peers", True),
                "Peer tasks must be distinct and list each other in peers",
            )
            require(
                len(task["variants"]) == len(indexed[other]["variants"]) == 1,
                "Competing variants must stay independent. Select one before handing it off via depends",
            )
            require(
                other not in ancestors[tid] and tid not in ancestors[other],
                "These tasks already have a dependency. Hand off the selected version",
            )
    return plan


def event(s, kind, message, row=None):
    stamp = now()
    s["events"].append({"at": stamp, "kind": kind, "message": message, "key": row["key"] if row else ""})
    if row:
        row["history"].append({"at": stamp, "status": row["status"], "message": message})


def lookup(s, key, allowed=None):
    for row in s["rows"]:
        if row["key"] == key:
            if allowed is not None:
                require(
                    row["version"] == s["plan"]["version"] and row["status"] in allowed,
                    f"Rejected stale operation for {key} due to a version or status mismatch",
                )
            return row
    raise SwarmError(f"Unknown variant {key}")


def task_for(s, task_id):
    for t in s["plan"]["tasks"]:
        if t["id"] == task_id:
            return t
    raise SwarmError("Unknown task")


def add_row(s, t, v, sources=None):
    prefix = t["id"] + "-" + v["id"]
    rounds = [r["round"] for r in s["rows"] if r["key"].rsplit("-", 1)[0].casefold() == prefix.casefold()]
    n = max(rounds, default=0) + 1
    key = f"{prefix}-{n}"
    row = {
        "key": key,
        "task": t["id"],
        "title": t["title"],
        "requirements": list(t["requirements"]),
        "depends": list(t["depends"]),
        "variant": v["id"],
        "round": n,
        "version": s["plan"]["version"],
        "tool": v["tool"],
        "reason": v["reason"],
        "agent": None,
        "subject": None,
        "directory": "work/" + key,
        "status": "pending",
        "done": 0,
        "total": len(v["checks"]),
        "checks": list(v["checks"]),
        "current": "Awaiting dispatch",
        "next": "Check dependencies",
        "reported_at": None,
        "blocker": "",
        "artifacts": [],
        "evidence": [],
        "corrections": [],
        "review": "",
        "sources": sources or [],
        "history": [],
        "inputs": {},
    }
    s["rows"].append(row)
    return row


def _install_plan(s, plan, reason):
    validate(plan)
    require(
        not any(v["version"].lower() == plan["version"].lower() for v in s["versions"]),
        "Use a new version ID",
    )
    reason = clean(reason)
    if "plan" in s:
        for r in current(s):
            r["status"] = "superseded"
            event(s, "superseded", "Superseded by a new plan", r)
    s.pop("previous_phase", None)
    s["plan"] = copy.deepcopy(plan)
    s["versions"].append({"version": plan["version"], "hash": plan_hash(plan), "reason": reason})
    s.update(
        phase="draft",
        confirmed=False,
        confirmation="",
        selected={},
        acceptance={},
        pause_reason="",
        diagram_seq=s["seq"] + 1,
        integration=None,
    )
    for task in plan["tasks"]:
        for v in task["variants"]:
            add_row(s, task, v)
    event(s, "plan", plan["version"] + " · " + reason)


def _empty(name, plan, capacity, stale_after):
    require(type(stale_after) is int and stale_after >= 5, "The stale threshold must be at least 5 seconds")
    return {
        "schema": 1,
        "id": slug(name),
        "seq": 0,
        "capacity": capacity,
        "stale_after": stale_after,
        "original": copy.deepcopy(plan),
        "rows": [],
        "events": [],
        "findings": [],
        "versions": [],
        "gates": {"persistent": "unknown", "hooks": "unknown", "board": False, "issues": []},
        "temporary": {},
        "updated_at": now(),
    }


def intake(name, goal, stale_after=300):
    """Capture the initial request before selecting a planner or proposing a DAG."""
    p = {
        "version": "intake",
        "goal": clean(goal, "Initial goal", 16000),
        "planner": "",
        "clarifications": [],
        "requirements": [],
        "tasks": [],
    }
    s = _empty(name, p, 0, stale_after)
    reason = "Request received. Plan assignments and verify tools"
    s.update(
        plan=p,
        phase="intake",
        confirmed=False,
        confirmation="",
        selected={},
        acceptance={},
        pause_reason="",
        diagram_seq=None,
        integration=None,
    )
    s["versions"].append({"version": "intake", "hash": plan_hash(p), "reason": reason})
    event(s, "intake", reason)
    return s


def initial(name, plan, capacity, stale_after=300):
    require(
        type(capacity) is int and capacity >= 1,
        "Capacity must be a positive integer reflecting current availability",
    )
    s = _empty(name, plan, capacity, stale_after)
    _install_plan(s, plan, "Initial plan")
    return s


def revise(s, plan, reason):
    require(s["phase"] not in TERMINAL, "Closed runs are read-only")
    for r in s["rows"]:
        if r["status"] in LIVE:
            require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
            # Local work has no SubagentStop receipt. A hold is only a checkpoint.
            require(
                not r.get("local"),
                "Verify local sequential work has stopped and run stop first · " + r["key"],
            )
            require(r["status"] == "paused", "Ask active agents to pause at a safe checkpoint and confirm")
    _install_plan(s, plan, reason)


def confirm(s, fingerprint, evidence):
    require(
        s["phase"] == "draft" and plan_hash(s["plan"]) == fingerprint,
        "Check the draft plan and its full SHA-256 digest",
    )
    evidence = clean(evidence, "Evidence of user confirmation")
    s["gates"]["hooks"] = "unknown"  # Recheck this approval before recommending a dispatch.
    s.update(
        confirmed=True,
        confirmation=evidence,
        phase="active",
        diagram_seq=s["seq"] + 1,
    )
    event(s, "confirm", s["plan"]["version"] + " · " + fingerprint + " · " + s["confirmation"])


def empty_directory(home, row):
    """Only a readable, empty work directory rules out untracked output."""
    try:
        folder = safe(home, row["directory"])
        return folder.is_dir() and not any(folder.iterdir())
    except (OSError, ValueError):
        return False


def release_reservation(s, row, message, next_step):
    for field in ("reserved_at", "reserved_seq", "permitted"):
        row.pop(field, None)
    row.update(status="pending", current="Reservation released", next=next_step, inputs={}, released=True)
    event(s, "release", message, row)


def uncertain_release(row, home):
    """Output may arrive after the last empty-directory check on pause or shrink."""
    return (
        row["status"] == "pending"
        and row.get("released")
        and home is not None
        and not empty_directory(home, row)
    )


def pause(s, reason, home=None):
    if s["phase"] in TERMINAL:
        return
    reason = clean(reason)
    if s["phase"] == "paused" and s["pause_reason"] == reason:
        return
    if s["phase"] != "paused":
        s["previous_phase"] = s["phase"]
    s.update(phase="paused", pause_reason=reason)
    for r in current(s):
        if r["status"] == "reserved":
            # A worker may have started before its receipt could be paired.
            if (
                r.get("permitted")
                or r.get("launch_seen")
                or r.get("invalid_source")
                or (home is not None and not empty_directory(home, r))
            ):
                r["next"] = (
                    PAUSED_SOURCE_STOP
                    if r.get("invalid_source")
                    else "Verify the agent has stopped and run stop before resuming"
                )
                event(s, "pause", "Launch unverified. Preserve the work directory and round", r)
                continue
            release_reservation(
                s,
                r,
                "No agent registered before the pause. Reservation released",
                "Recheck slots and dependencies after resuming",
            )
        elif r["status"] in {"running", "blocked", "correcting"}:
            r["next"] = (
                INVALID_SOURCE_STOP
                if r.get("invalid_source")
                else "Pause at a safe checkpoint and report progress"
            )
    event(s, "pause", reason)


def resume(s, note):
    require(s["phase"] == "paused", "The run is not paused")
    note = clean(note)
    waiting = [r["key"] for r in current(s) if r["status"] in LIVE - {"paused"}]
    require(
        not waiting,
        "Collect all safe pause acknowledgments or verify that work has stopped · " + ", ".join(waiting),
    )
    s.update(phase=s.pop("previous_phase", "active" if s["confirmed"] else "draft"), pause_reason="")
    for r in current(s):
        if r["status"] == "paused":
            if r.get("invalid_source"):
                # Keep the slot occupied until stop, without delaying independent work.
                r["next"] = INVALID_SOURCE_STOP
                continue
            r["status"] = r.pop("previous_status", "running")
            r["next"] = "Check the latest instructions and checkpoints"
            event(s, "resume", "Checks before resuming · " + note, r)
    event(s, "resume", note)


def cancel(s, reason):
    require(s["phase"] not in TERMINAL, "Closed runs are read-only")
    require(
        not any(r["status"] in LIVE for r in current(s)),
        "Verify all active work has stopped and run stop for each assignment",
    )
    require(
        all(x.get("restored") for x in s["temporary"].values()),
        "Some temporary settings still need to be restored",
    )
    reason = clean(reason, "Reason for cancellation")
    s.pop("previous_phase", None)
    s.update(phase="cancelled", pause_reason="", cancel_reason=reason)
    for row in current(s):
        if row["status"] in {"pending", "submitted"}:
            row["status"] = "stopped"
        row["next"] = "Run cancelled. Records retained"
        event(s, "cancel", reason, row)
    event(s, "cancel", reason)


def current(s, task_id=None):
    return [
        r
        for r in s["rows"]
        if r["version"] == s["plan"]["version"]
        and r["status"] != "superseded"
        and (task_id is None or r["task"] == task_id)
    ]


def available(s, slots=None, *, exclude=()):
    """Fair to independent tasks, then fill every remaining slot with alternatives."""
    ready = {t["id"]: deque() for t in s["plan"]["tasks"]}
    live, assigned = Counter(), Counter()
    for r in current(s):
        if r["status"] != "pending":
            assigned[r["task"]] += 1
            if r["status"] in LIVE:
                live[r["task"]] += 1
        elif r["key"] not in exclude and all(dep in s["selected"] for dep in r["depends"]):
            ready[r["task"]].append(r)
    free = max(0, s["capacity"] - live.total())
    if slots is not None:
        require(type(slots) is int and slots >= 0, "Available slots must be a nonnegative integer")
        free = min(free, slots)
    # Break ties across waves by coverage, then the original task order.
    queue = [(live[k], assigned[k], i, k) for i, k in enumerate(ready) if ready[k]]
    heapq.heapify(queue)
    ordered = []
    while queue:
        busy, count, index, task = heapq.heappop(queue)
        ordered.append(ready[task].popleft())
        if ready[task]:
            heapq.heappush(queue, (busy + 1, count + 1, index, task))
    return ordered[:free], ordered[free:]


def reserve(s, slots, *, exclude=()):
    require(s["phase"] == "active" and s["confirmed"], "The plan must be confirmed and the run active")
    ready, _ = available(s, slots, exclude=exclude)
    for r in ready:
        r.pop("released", None)
        r.update(
            status="reserved",
            current="Waiting for native agent to start",
            next="Register the actual agent ID",
            reserved_at=now(),
            reserved_seq=s["seq"] + 1,
            inputs={d: s["selected"][d] for d in r["depends"]},
        )
        event(s, "reserve", "Reserved a dedicated work directory and a concurrency slot", r)
    return ready


def start(s, key, agent, subject=None):
    r = lookup(s, key, {"reserved"})
    require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
    require(s["phase"] == "active", "Dispatch is paused")
    agent = clean(agent, "Subagent ID", 200)
    require(
        not any(
            x["status"] in LIVE and (x["agent"] == agent or (subject and x["subject"] == subject))
            for x in current(s)
        ),
        "This agent already has an active assignment",
    )
    r.update(
        agent=agent,
        subject=subject,
        status="running",
        current="Dispatched, awaiting first report",
        next="Verify the first artifact",
        started_at=now(),
    )
    event(s, "start", "Assigned to " + agent, r)


def _replace_artifacts(s, row, artifacts):
    """Keep displaced checkpoints in the history, outside the current manifest."""
    if row["artifacts"]:
        current_files = {(item["path"], item["sha256"]) for item in artifacts}
        for item in row["artifacts"]:
            if (item["path"], item["sha256"]) not in current_files:
                event(
                    s,
                    "archive",
                    f"Archived checkpoint {row['reported_at']} · {item['path']} · {item['size']} B · "
                    f"SHA-256 {item['sha256']}",
                    row,
                )
    row["artifacts"] = artifacts


def report(
    s,
    key,
    current_work,
    next_step,
    done=None,
    blocker=None,
    ack=None,
    evidence=None,
    hold=False,
    artifacts=None,
    ack_id=None,
):
    r = lookup(s, key, {"running", "blocked", "correcting", "paused"})
    require(type(hold) is bool, "The pause acknowledgment flag must be a boolean")
    if hold:
        require(s["phase"] == "paused", "The main agent must pause the run first")
    else:
        require(s["phase"] == "active", "Only safe pause acknowledgments are accepted now")
        require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
    require(r["status"] != "paused" or hold, "Resume the run first")
    current_work, next_step = clean(current_work), clean(next_step)
    new_blocker = blocker is not None
    blocker = clean(blocker) if new_blocker else (r["blocker"] if hold else "")
    if evidence is not None:
        evidence = clean(evidence)
    if done is not None:
        require(
            type(done) is int and r["done"] <= done <= r["total"],
            "Checkpoint count is out of range or decreased",
        )
    active = [c for c in r["corrections"] if not c["retest"]]
    require(ack_id is None or ack is not None, "An instruction ID requires an acknowledgment")
    if ack is not None:
        require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
        require(
            not r.get("host_stopped"),
            "The native agent has stopped for this round. No further correction acknowledgments are "
            "allowed",
        )
        ack = clean(ack, "Correction acknowledgment")
        pending = [c for c in active if not c["ack"]]
        require(pending, "No instructions await acknowledgment")
        expected = pending[0].get("id") or "C" + str(r["corrections"].index(pending[0]) + 1)
        require(
            ack_id == expected or (ack_id is None and len(r["corrections"]) == 1),
            "Acknowledge instructions in order. Next expected --ack-id " + expected,
        )
        # The receipt proves notice only. Neither text nor files sent alongside
        # the receipt can count as a subsequent correction.
        pending[0].update(
            ack=ack,
            ack_at=now(),
            ack_artifacts=copy.deepcopy(artifacts if artifacts is not None else r["artifacts"]),
            prior_evidence_count=len(r["evidence"]) + int(evidence is not None),
        )
        ack = expected + " · " + ack
    if active and not ack and not hold and not blocker:
        require(all(c["ack"] for c in active), "Acknowledge each correction instruction first")
    if artifacts is not None:
        _replace_artifacts(s, r, artifacts)
    if done is not None:
        r["done"] = done
    r.update(current=current_work, next=next_step, blocker=blocker, reported_at=now())
    if evidence:
        r["evidence"].append(evidence)
    if hold:
        # A carried blocker must not replace the correction phase on resume.
        if new_blocker:
            r["previous_status"] = "blocked"
        elif r["status"] != "paused":
            r["previous_status"] = r["status"]
        r["status"] = "paused"
        if r.get("invalid_source"):
            r["next"] = INVALID_SOURCE_STOP
    else:
        r["status"] = "blocked" if blocker else "correcting" if active else "running"
    event(s, "report", " · ".join(filter(None, [current_work, next_step, blocker, ack, evidence])), r)


def _same_note(note, previous):
    normalized = " ".join(note.split())
    return any(normalized == " ".join(text.split()) for text in previous)


def correct(s, key, instruction):
    r = lookup(s, key, {"running", "blocked", "correcting", "submitted"})
    require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
    # Submission frees a slot. Reopening it could reuse an already assigned agent.
    require(
        r["status"] != "submitted",
        "Review the submitted variant first. Start a new round for rework if it fails",
    )
    require(
        not r.get("host_stopped"),
        "The native agent has stopped for this round. Verify the stop before reassigning",
    )
    require(s["phase"] == "active", "Corrections cannot start while paused")
    instruction = clean(instruction, "Correction instruction")
    require(
        not _same_note(instruction, [c["instruction"] for c in r["corrections"] if not c["retest"]]),
        "An identical correction is already open in this round. Follow up on the original instruction",
    )
    cid = "C" + str(len(r["corrections"]) + 1)
    r["corrections"].append(
        {
            "id": cid,
            "key": key,
            "version": r["version"],
            "instruction": instruction,
            "before": copy.deepcopy(r["artifacts"]),
            "ack": "",
            "retest": "",
            "at": now(),
        }
    )
    r.update(status="correcting", next="Awaiting correction acknowledgment")
    event(s, "correct", cid + " · " + instruction, r)
    return cid


def _check_fix(row, artifacts, evidence):
    """Reject replays even if an old file was renamed or the checkpoint was replaced."""
    prior_hashes = set()
    prior_notes = []
    limit = 0
    for c in row["corrections"]:
        require(c["ack"], "A correction instruction still needs acknowledgment")
        require(
            c.get("version", row["version"]) == row["version"] and c.get("key", row["key"]) == row["key"],
            "The correction instruction refers to a stale version or round",
        )
        prior_notes.extend((c["ack"], c["instruction"]))
        limit = max(limit, c.get("prior_evidence_count", len(row["evidence"])))
        for field in ("before", "ack_artifacts"):
            prior_hashes.update(f["sha256"] for f in c.get(field, ()) if f.get("sha256"))
    prior_notes.extend(row["evidence"][:limit])
    require(
        not _same_note(evidence, prior_notes),
        "Submit fresh evidence of the correction after acknowledgment. Earlier records cannot be reused",
    )
    require(
        not prior_hashes or any(f.get("sha256") and f["sha256"] not in prior_hashes for f in artifacts),
        "Corrections require a new artifact hash. Attach a new verification file if rechecking the "
        "original",
    )


def verify_corrections(row, *, reviewed):
    """Tie each review to the exact submission, including when used as a dependency."""
    for c in row["corrections"]:
        require(c["ack"], "A correction instruction still needs acknowledgment")
        if reviewed:
            require(c["retest"] and c.get("passed", True) is True, "The correction has not passed review")
            if "version" not in c and "submitted_at" not in c:
                # Completed legacy reviews predate per-instruction snapshots.
                continue
            require(
                c.get("passed") is True and c.get("retested_at") and c["retest"] == row["review"],
                "The correction review does not match the selected version",
            )
        require(
            c.get("version") == row["version"]
            and c.get("key") == row["key"]
            and c.get("ack_at")
            and c.get("submitted_at") == row["reported_at"]
            and c.get("artifacts") == row["artifacts"]
            and c.get("evidence")
            and c["evidence"] in row["evidence"],
            "Correction evidence does not match the submission. "
            "Record a failed review and start a new round for rework",
        )


def submit(s, key, artifacts, evidence):
    r = lookup(s, key, {"running", "correcting"})
    require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
    require(not r["blocker"], "A blocker remains. Report current progress first")
    require(
        s["phase"] == "active" and r["done"] == r["total"],
        "The run is paused or checkpoints are incomplete",
    )
    require(artifacts, "Submit at least one file or a written record of the findings")
    evidence = clean(evidence)
    if r["corrections"]:
        _check_fix(r, artifacts, evidence)
    r["evidence"].append(evidence)
    _replace_artifacts(s, r, artifacts)
    r.update(
        status="submitted",
        reported_at=now(),
        current="Submitted",
        next="Independent review by the main agent",
    )
    for c in r["corrections"]:
        c.update(
            key=key,
            version=r["version"],
            evidence=evidence,
            artifacts=copy.deepcopy(artifacts),
            submitted_at=r["reported_at"],
        )
    event(s, "submit", evidence, r)


def review(s, key, passed, reason, home=None):
    r = lookup(s, key, {"submitted", "passed"})
    require(s["phase"] == "active", "Reviews cannot proceed while paused")
    require(type(passed) is bool, "The review result must be a boolean")
    require(
        r["status"] != "passed" or (not passed and r["task"] not in s["selected"]),
        "Only evidence of a failed review can be added to a passed but unselected variant",
    )
    reason = clean(reason, "Review evidence against the acceptance criteria")
    if passed and r["corrections"]:
        verify_corrections(r, reviewed=False)
        prior = [text for c in r["corrections"] for text in (c["instruction"], c["ack"])]
        require(
            not _same_note(reason, r["evidence"] + prior),
            "Record independent review evidence from the main agent for the correction. "
            "Do not reuse instructions, acknowledgments or submission notes",
        )
    for c in r["corrections"]:
        c.update(retest=reason, retested_at=now(), passed=passed)
    r.update(
        status="passed" if passed else "failed",
        review=reason,
        next="Compare candidates" if passed else "Rework or reassign",
    )
    event(s, "review", ("Review passed · " if passed else "Review failed · ") + reason, r)
    if not passed:
        # Merge references always point to older rows. A forward pass therefore
        # invalidates the whole dependency chain without editing active work.
        invalid = {key}
        for item in current(s, r["task"]):
            if invalid.intersection(item["sources"]):
                invalid.add(item["key"])
                if uncertain_release(item, home):
                    # A late checkpoint is evidence of a possible launch. Hold
                    # its slot for stop, even if the directory changes again.
                    item.pop("released", None)
                    item.update(
                        status="reserved",
                        current=(
                            "The directory changed after the reservation was released. Verify its contents"
                        ),
                        reserved_at=now(),
                        reserved_seq=s["seq"] + 1,
                    )
                if item["status"] in {"pending", "passed", "failed", "stopped", "submitted"}:
                    item["status"] = "superseded"
                    event(s, "invalidate", "Merge source failed review · " + key, item)
                elif item["status"] in LIVE:
                    if (
                        item["status"] == "reserved"
                        and item.get("permitted")
                        and not item.get("invalid_source")
                    ):
                        item["invalidated_seq"] = s["seq"] + 1
                    item.update(invalid_source=key, next=INVALID_SOURCE_STOP)
                    event(
                        s, "invalidate", "Merge source invalid. Awaiting stop confirmation · " + key, item
                    )


def stop(s, key, reason, home=None):
    # A later host stop event must not turn a submission into an unreviewed retry.
    r = lookup(s, key, LIVE | {"pending"})
    require(
        r["status"] in LIVE or uncertain_release(r, home),
        "Unassigned work and empty reservations need no stop",
    )
    r.update(
        status="stopped",
        blocker=clean(reason),
        interrupted_at=now(),
        next="Main agent to verify and decide whether to reassign",
    )
    event(s, "stop", reason, r)
    if r.get("invalid_source"):
        r.update(status="superseded", next="Compare valid sources again")
        event(s, "invalidate", "Invalid merge retained · " + r["invalid_source"], r)
