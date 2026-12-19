"""Planning contract and transitions with no host-side effects."""

from __future__ import annotations

import copy
import heapq
from collections import Counter, deque
from graphlib import CycleError, TopologicalSorter

from .common import clean, now, relative_parts, require, safe, slug, SwarmError
from .records import plan_hash

LIVE = {"reserved", "running", "blocked", "correcting", "paused"}
TERMINAL = {"delivered", "cancelled"}
REVIEWABLE = {"passed", "failed", "rejected", "selected"}
CLOSED = REVIEWABLE | {"stopped", "superseded"}
INVALID_SOURCE_STOP = "合并来源已失效，请通知代理在安全点停止，核实后记录 stop"
PAUSED_SOURCE_STOP = "合并来源已失效，核实所有未登记代理已停止，逐项记录 stop 后再恢复"


def _list(value, field, empty=False):
    require(
        isinstance(value, list) and (empty or value),
        f"{field} 必须为列表" + ("" if empty else "且不能为空"),
    )
    return value


def _labels(items, field):
    items = _list(items, field)
    require(all(isinstance(x, dict) for x in items), f"{field} 元素须为对象")
    ids = [slug(x.get("id")) for x in items]
    require(len(ids) == len(set(i.lower() for i in ids)), f"{field} 编号重复")
    return set(ids)


def _only(obj, keys):
    require(
        not set(obj).difference(keys.split()),
        "不支持的计划字段 " + ", ".join(sorted(set(obj).difference(keys.split()))),
    )


def task_levels(tasks):
    """Return dependency waves, preserving plan order only within a wave."""
    deps = {task["id"]: tuple(task.get("depends", ())) for task in tasks}
    require(tasks and len(deps) == len(tasks), "任务为空或编号重复")
    require(all(parent in deps for parents in deps.values() for parent in parents), "依赖含未知任务")
    graph = TopologicalSorter(deps)
    graph.prepare()
    index = {name: i for i, name in enumerate(deps)}
    levels = []
    while graph.is_active():
        batch = sorted(graph.get_ready(), key=index.get)
        levels.append(batch)
        graph.done(*batch)
    return levels


def validate_budget(rule):
    require(
        isinstance(rule, dict) and set(rule) - {"final_reserve"} == {"limit", "evaluator"},
        "预算须指定 limit 和 evaluator，可选 final_reserve",
    )
    require(type(rule["limit"]) is int and rule["limit"] > 0, "实验预算须为正整数")
    if "final_reserve" in rule:
        reserve = rule["final_reserve"]
        require(
            type(reserve) is int and 0 < reserve < rule["limit"], "final_reserve 须为小于总限额的正整数"
        )
    path = clean(rule["evaluator"], "评估器路径", 300)
    require(
        path == rule["evaluator"] and path.endswith(".py") and "\\" not in path,
        "使用项目相对路径和 / 分隔的 Python 入口",
    )
    tuple(relative_parts(path))


def validate(plan):
    require(isinstance(plan, dict), "计划须为 JSON 对象")
    _only(plan, "version goal clarifications planner requirements tasks budget")
    if "budget" in plan:
        validate_budget(plan["budget"])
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
                "存在重复或未知引用 " + field,
            )
        covered.update(task["requirements"])
        _labels(task.get("variants"), "variants")
        for v in task["variants"]:
            _only(v, "id tool checks reason")
            clean(v.get("tool"), "tool", 300)
            clean(v.get("reason"), "reason")
            for item in _list(v.get("checks"), "checks", True):
                clean(item, "检查点")
            key = (task["id"] + "-" + v["id"]).lower()
            require(key not in keys, "任务与方案组合编号冲突")
            keys.add(key)
    require(covered == reqs, "存在没有任务负责的需求")
    try:
        levels = task_levels(plan["tasks"])
    except CycleError as exc:
        raise SwarmError("依赖存在循环") from exc
    indexed = {t["id"]: t for t in plan["tasks"]}
    ancestors = {}
    for wave in levels:
        for tid in wave:
            deps = indexed[tid]["depends"]
            ancestors[tid] = set(deps).union(*(ancestors[d] for d in deps))
    for tid, task in indexed.items():
        peers = _list(task.get("peers", []), "peers", True)
        require(all(isinstance(x, str) and x in indexed for x in peers), "横向协作含未知任务")
        require(len(set(peers)) == len(peers), "横向协作编号重复")
        for other in peers:
            require(
                other != tid and tid in _list(indexed[other].get("peers", []), "peers", True),
                "横向任务必须不同且双向声明 peers",
            )
            require(
                len(task["variants"]) == len(indexed[other]["variants"]) == 1,
                "竞争候选必须独立，先择优再按 depends 交接",
            )
            require(
                other not in ancestors[tid] and tid not in ancestors[other],
                "已有上下游依赖，使用选定版交接",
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
                    f"{key} 版本或状态不符，拒绝过期操作",
                )
            return row
    raise SwarmError(f"没有方案 {key}")


def task_for(s, task_id):
    for t in s["plan"]["tasks"]:
        if t["id"] == task_id:
            return t
    raise SwarmError("未知任务")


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
        "current": "等待分派",
        "next": "核对依赖",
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
    if s.get("workflow") == 2:
        row["acceptance"] = t["acceptance"]
    s["rows"].append(row)
    return row


def _install_plan(s, plan, reason):
    validate(plan)
    old = s.get("plan", {}).get("budget")
    require(not old or old == plan.get("budget"), "改版必须沿用已登记的预算、入口和已用额度")
    require(not any("result" not in t for t in s.get("trials", ())), "请核对未结实验后再改版")
    require(
        not any(v["version"].lower() == plan["version"].lower() for v in s["versions"]), "请使用新的版本号"
    )
    reason = clean(reason)
    if "plan" in s:
        for r in current(s):
            r["status"] = "superseded"
            event(s, "superseded", "已被新设计替代", r)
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
    require(type(stale_after) is int and stale_after >= 5, "过期阈值至少 5 秒")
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


def intake(name, goal, stale_after=300, *, budget=None):
    """Capture the initial request before selecting a planner or proposing a DAG."""
    p = {
        "version": "intake",
        "goal": clean(goal, "初始目标", 16000),
        "planner": "",
        "clarifications": [],
        "requirements": [],
        "tasks": [],
    }
    if budget is not None:
        validate_budget(budget)
        p["budget"] = copy.deepcopy(budget)
    s = _empty(name, p, 0, stale_after)
    reason = "收到任务，待规划分工和核验工具"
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
    require(type(capacity) is int and capacity >= 1, "容量必须为当前实际可用的正整数")
    s = _empty(name, plan, capacity, stale_after)
    _install_plan(s, plan, "初始设计")
    return s


def revise(s, plan, reason):
    require(s["phase"] not in TERMINAL, "已结束任务只读")
    for r in s["rows"]:
        if r["status"] in LIVE:
            require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
            # Local work has no SubagentStop receipt. A hold is only a checkpoint.
            require(not r.get("local"), "请先核实本地串行工作已停止并记录 stop · " + r["key"])
            require(r["status"] == "paused", "先通知在途代理在安全点暂停并确认")
    _install_plan(s, plan, reason)


def confirm(s, fingerprint, evidence):
    require(s["phase"] == "draft" and plan_hash(s["plan"]) == fingerprint, "请核对待确认方案和完整 SHA-256")
    evidence = clean(evidence, "用户确认依据")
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
    row.update(status="pending", current="已释放预留", next=next_step, inputs={}, released=True)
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
                    PAUSED_SOURCE_STOP if r.get("invalid_source") else "核实代理已停止，记录 stop 后再恢复"
                )
                event(s, "pause", "启动情况未核实，保留目录和轮次", r)
                continue
            release_reservation(s, r, "暂停前未登记代理，取消预留", "恢复后重新核对名额和依赖")
        elif r["status"] in {"running", "blocked", "correcting"}:
            r["next"] = INVALID_SOURCE_STOP if r.get("invalid_source") else "在安全检查点暂停并回报"
    event(s, "pause", reason)


def resume(s, note):
    require(s["phase"] == "paused", "当前没有暂停")
    note = clean(note)
    waiting = [r["key"] for r in current(s) if r["status"] in LIVE - {"paused"}]
    require(not waiting, "请收齐安全暂停回执或核实停止：" + "、".join(waiting))
    s.update(phase=s.pop("previous_phase", "active" if s["confirmed"] else "draft"), pause_reason="")
    for r in current(s):
        if r["status"] == "paused":
            if r.get("invalid_source"):
                # Keep the slot occupied until stop, without delaying independent work.
                r["next"] = INVALID_SOURCE_STOP
                continue
            r["status"] = r.pop("previous_status", "running")
            r["next"] = "核对最新指令和检查点"
            event(s, "resume", "恢复前检查 · " + note, r)
    event(s, "resume", note)


def cancel(s, reason):
    require(s["phase"] not in TERMINAL, "已结束任务只读")
    require(not any(r["status"] in LIVE for r in current(s)), "请先核实所有在途工作已停止并逐一记录 stop")
    require(all(x.get("restored") for x in s["temporary"].values()), "还有临时配置未恢复")
    reason = clean(reason, "取消依据")
    s.pop("previous_phase", None)
    s.update(phase="cancelled", pause_reason="", cancel_reason=reason)
    for row in current(s):
        if row["status"] in {"pending", "submitted"}:
            row["status"] = "stopped"
        row["next"] = "任务已取消，保留记录"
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
        require(type(slots) is int and slots >= 0, "空位须为非负整数")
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
    require(s["phase"] == "active" and s["confirmed"], "须处于已确认执行阶段")
    ready, _ = available(s, slots, exclude=exclude)
    for r in ready:
        r.pop("released", None)
        r.update(
            status="reserved",
            current="等待原生代理启动",
            next="登记真实代理标识",
            reserved_at=now(),
            reserved_seq=s["seq"] + 1,
            inputs={d: s["selected"][d] for d in r["depends"]},
        )
        event(s, "reserve", "预留独立目录和并发名额", r)
    return ready


def start(s, key, agent, subject=None):
    r = lookup(s, key, {"reserved"})
    require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
    require(s["phase"] == "active", "当前已暂停派工")
    agent = clean(agent, "子代理标识", 200)
    require(
        not any(
            x["status"] in LIVE and (x["agent"] == agent or (subject and x["subject"] == subject))
            for x in current(s)
        ),
        "同一代理还有在途任务",
    )
    r.update(
        agent=agent,
        subject=subject,
        status="running",
        current="已派工，等待首报",
        next="核验首份产物",
        started_at=now(),
    )
    event(s, "start", "已派给 " + agent, r)


def _replace_artifacts(s, row, artifacts):
    """Keep displaced checkpoints in the history, outside the current manifest."""
    if row["artifacts"]:
        current_files = {(item["path"], item["sha256"]) for item in artifacts}
        for item in row["artifacts"]:
            if (item["path"], item["sha256"]) not in current_files:
                event(
                    s,
                    "archive",
                    f"保留检查点 {row['reported_at']} · {item['path']} · {item['size']} B · SHA-256 {item['sha256']}",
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
    require(type(hold) is bool, "暂停回执标记须为布尔值")
    if hold:
        require(s["phase"] == "paused", "须由主代理先暂停")
    else:
        require(s["phase"] == "active", "当前只接受安全暂停回执")
        require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
    require(r["status"] != "paused" or hold, "暂停后请先恢复")
    current_work, next_step = clean(current_work), clean(next_step)
    new_blocker = blocker is not None
    blocker = clean(blocker) if new_blocker else (r["blocker"] if hold else "")
    if evidence is not None:
        evidence = clean(evidence)
    if done is not None:
        require(
            type(done) is int and r["done"] <= done <= r["total"],
            f"检查点越界或倒退。--done 为累计完成数，允许 {r['done']} 到 {r['total']}",
        )
    active = [c for c in r["corrections"] if not c["retest"]]
    require(ack_id is None or ack is not None, "指令编号必须与回执一起提交")
    if ack is not None:
        require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
        require(not r.get("host_stopped"), "本轮原生代理已停止，不能追加纠偏回执")
        ack = clean(ack, "纠偏回执")
        pending = [c for c in active if not c["ack"]]
        require(pending, "没有待回执的指令")
        expected = pending[0].get("id") or "C" + str(r["corrections"].index(pending[0]) + 1)
        require(
            ack_id == expected or (ack_id is None and len(r["corrections"]) == 1),
            "请按序回执，当前等待 --ack-id " + expected,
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
        require(all(c["ack"] for c in active), "请先逐项回执纠偏指令")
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
    require(r["status"] != "submitted", "已提交方案须先复验，未通过时另开返工轮次")
    require(not r.get("host_stopped"), "本轮原生代理已停止，请核实停工后另派")
    require(s["phase"] == "active", "暂停期间不能开始修正")
    instruction = clean(instruction, "纠偏指令")
    require(
        not _same_note(instruction, [c["instruction"] for c in r["corrections"] if not c["retest"]]),
        "本轮已有相同的未结纠偏指令，请跟进原指令",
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
    r.update(status="correcting", next="等待修正回执")
    event(s, "correct", cid + " · " + instruction, r)
    return cid


def _check_fix(row, artifacts, evidence):
    """Reject replays even if an old file was renamed or the checkpoint was replaced."""
    prior_hashes = set()
    prior_notes = []
    limit = 0
    for c in row["corrections"]:
        require(c["ack"], "仍有未回执的修正指令")
        require(
            c.get("version", row["version"]) == row["version"] and c.get("key", row["key"]) == row["key"],
            "纠偏指令的版本或轮次已失效",
        )
        prior_notes.extend((c["ack"], c["instruction"]))
        limit = max(limit, c.get("prior_evidence_count", len(row["evidence"])))
        for field in ("before", "ack_artifacts"):
            prior_hashes.update(f["sha256"] for f in c.get(field, ()) if f.get("sha256"))
    prior_notes.extend(row["evidence"][:limit])
    require(not _same_note(evidence, prior_notes), "须提交回执后的新修正证据，不能复用旧记录")
    require(
        not prior_hashes or any(f.get("sha256") and f["sha256"] not in prior_hashes for f in artifacts),
        "纠偏后须有新产物指纹。仅复查原件时请另附新验证文件",
    )


def verify_corrections(row, *, reviewed):
    """Tie each review to the exact submission, including when used as a dependency."""
    for c in row["corrections"]:
        require(c["ack"], "仍有未回执的修正指令")
        if reviewed:
            require(c["retest"] and c.get("passed", True) is True, "未通过纠偏复验")
            if "version" not in c and "submitted_at" not in c:
                # Completed legacy reviews predate per-instruction snapshots.
                continue
            require(
                c.get("passed") is True and c.get("retested_at") and c["retest"] == row["review"],
                "纠偏复验与采用版本不符",
            )
        require(
            c.get("version") == row["version"]
            and c.get("key") == row["key"]
            and c.get("ack_at")
            and c.get("submitted_at") == row["reported_at"]
            and c.get("artifacts") == row["artifacts"]
            and c.get("evidence")
            and c["evidence"] in row["evidence"],
            "纠偏证据与提交版本不符，须复验失败后另开返工轮次",
        )


def submit(s, key, artifacts, evidence):
    r = lookup(s, key, {"running", "correcting"})
    require(not r.get("invalid_source"), INVALID_SOURCE_STOP)
    require(not r["blocker"], "阻塞尚未解除，请先回报最新进展")
    require(s["phase"] == "active", "已暂停或检查点未完成。等待主代理恢复任务")
    require(
        r["done"] == r["total"],
        f"已暂停或检查点未完成。当前 {r['done']}/{r['total']}，完成后先 report --done {r['total']} 再提交",
    )
    require(artifacts, "须至少提交一份实际文件或结论记录")
    evidence = clean(evidence)
    if r["corrections"]:
        _check_fix(r, artifacts, evidence)
    r["evidence"].append(evidence)
    _replace_artifacts(s, r, artifacts)
    r.update(status="submitted", reported_at=now(), current="已提交", next="主代理独立复验")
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
    require(s["phase"] == "active", "暂停期间不能验收")
    require(type(passed) is bool, "复验结论须为布尔值")
    require(
        r["status"] != "passed" or (not passed and r["task"] not in s["selected"]),
        "已通过但未选定的方案仅允许追加复验失败证据",
    )
    reason = clean(reason, "按验收标准复验的证据")
    if passed and r["corrections"]:
        verify_corrections(r, reviewed=False)
        prior = [text for c in r["corrections"] for text in (c["instruction"], c["ack"])]
        require(
            not _same_note(reason, r["evidence"] + prior),
            "请记录主代理对修正版本的独立复验证据，不能复用指令、回执或提交说明",
        )
    for c in r["corrections"]:
        c.update(retest=reason, retested_at=now(), passed=passed)
    r.update(
        status="passed" if passed else "failed",
        review=reason,
        next="比较候选成果" if passed else "返工或改派",
    )
    event(s, "review", ("复验通过 · " if passed else "复验失败 · ") + reason, r)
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
                        current="已释放预留的目录发生变化，待核实",
                        reserved_at=now(),
                        reserved_seq=s["seq"] + 1,
                    )
                if item["status"] in {"pending", "passed", "failed", "stopped", "submitted"}:
                    item["status"] = "superseded"
                    event(s, "invalidate", "合并来源复验失败 · " + key, item)
                elif item["status"] in LIVE:
                    if (
                        item["status"] == "reserved"
                        and item.get("permitted")
                        and not item.get("invalid_source")
                    ):
                        item["invalidated_seq"] = s["seq"] + 1
                    item.update(invalid_source=key, next=INVALID_SOURCE_STOP)
                    event(s, "invalidate", "合并来源已失效，待确认停止 · " + key, item)


def stop(s, key, reason, home=None):
    # A later host stop event must not turn a submission into an unreviewed retry.
    r = lookup(s, key, LIVE | {"pending"})
    require(r["status"] in LIVE or uncertain_release(r, home), "未派工或空白预留无需停止")
    r.update(status="stopped", blocker=clean(reason), interrupted_at=now(), next="主代理核实并决定改派")
    event(s, "stop", reason, r)
    if r.get("invalid_source"):
        r.update(status="superseded", next="重新比选有效来源")
        event(s, "invalidate", "保留已失效合并稿 · " + r["invalid_source"], r)
