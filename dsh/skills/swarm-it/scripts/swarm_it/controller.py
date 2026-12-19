"""The single write boundary for all model-driven commands."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import board, codex, discovery, hooks, model, quality, runtime, user_routes
from . import budget, exchange, participation, reading, contacts
from .common import SwarmError, clean, now, require, safe
from .records import plan_hash
from .store import Store, is_dsh, parent_id, principal

GATED = {
    "trial",
    "reserve",
    "start",
    "retry",
    "merge",
    "select",
    "integrate",
    "assemble",
    "accept",
    "deliver",
    "resume",
    "rework",
}
REPORTS = {"read", "report", "submit", "send", "receipt"}


def read_plan(path):
    def unique(pairs):
        out = {}
        for field, value in pairs:
            require(field not in out, "计划 JSON 字段重复 · " + field)
            out[field] = value
        return out

    return model.validate(json.loads(Path(path).read_text("utf-8-sig"), object_pairs_hook=unique))


def diagram_issue(s, home):
    """Never offer a stale review page as the current plan during handoff."""
    if s["diagram_seq"] is None:
        return None
    from .diagram import render

    try:
        page = safe(home, "plan.html")
        expected = render(s["plan"], confirmed=s["confirmed"]).encode("utf-8")
        if page.is_file() and page.stat().st_nlink == 1 and page.read_bytes() == expected:
            return None
    except (OSError, ValueError):
        pass
    return "plan.html 缺失、不可读或与方案不符，请先检查差异再用 recover --preserve 恢复"


def _same_generation(store, s):
    """Recheck after reading the page outside the writer transaction."""
    try:
        return store.read(s["id"])["seq"] == s["seq"]
    except (OSError, ValueError, sqlite3.Error):
        return None


def summary(s, home, store):
    result = {
        "id": s["id"],
        "phase": s["phase"],
        "version": s["plan"]["version"],
        "seq": s["seq"],
        "confirmed": s["confirmed"],
        "fingerprint": plan_hash(s["plan"]),
        "directory": str(home),
        "diagram": str(home / "plan.html") if s["diagram_seq"] is not None else None,
    }
    result.update(budget.balance(s))
    if s["diagram_seq"] is None:
        return result
    issue = diagram_issue(s, home)
    current = _same_generation(store, s)
    # The command committed. Keep its version and never replay it or link
    # the caller to a newer plan using this command's old fingerprint.
    if current is None:
        result.update(diagram=None, diagram_issue="操作已提交，暂时无法核对最新序号，请执行 verify")
    elif not current:
        result.update(
            diagram=None, state_changed=True, notice="操作已提交，方案可能已更新，请重读 status 和 verify"
        )
    elif issue:
        result.update(diagram=None, diagram_issue=issue)
    return result


def brief(s, home, row):
    folder = safe(home, row["directory"])
    folder.mkdir(parents=True, exist_ok=True)
    require(not any(folder.iterdir()), "新轮次工作目录必须为空，请保护旧产物并核对目录")

    def source(key):
        src = model.lookup(s, key)
        return {"key": key, "directory": str(safe(home, src["directory"])), "files": src["artifacts"]}

    return {
        "key": row["key"],
        "run": s["id"],
        "version": row["version"],
        "title": row["title"],
        "requirements": [q for q in s["plan"]["requirements"] if q["id"] in row["requirements"]],
        "acceptance": model.task_for(s, row["task"])["acceptance"],
        "tool": row["tool"],
        "reason": row["reason"],
        "checks": row["checks"],
        "directory": str(folder),
        **({} if s.get("host") == "dsh" else {"fork_turns": "none"}),
        "peers": model.task_for(s, row["task"]).get("peers", []),
        "inputs": [source(k) for k in row["inputs"].values()],
        "sources": [source(k) for k in row["sources"]],
        "replaces": row.get("replaces"),
        "previous_sources_for_reference_only": row.get("previous_sources", []),
    }


def edit_action(a, store, home, s, db, bound, owner):
    cmd = a.command
    if cmd in {"revise", "unbind", "cancel"} and s["phase"] not in model.TERMINAL:
        # Archiving a submission or dropping the owner must not lose track of
        # an active worker. Manual evidence is accepted for cancellation only.
        unresolved = [r["key"] for r in model.current(s) if model.uncertain_release(r, home)]
        require(
            not unresolved, "已释放预留的目录发生变化，请核实停工并记录 stop · " + "、".join(unresolved)
        )
        pending = {
            r["key"]: r
            for r in runtime.missing_stops(s, store.receipts(s["id"], db), allow_interrupted=True)
        }
        if cmd == "cancel":
            for key, note in a.stop_evidence or []:
                require(key in pending, "停工依据须逐项对应缺少回执的轮次 · " + key)
                row = pending.pop(key)
                require(row["status"] not in model.LIVE, "先逐项核实在途任务并记录 stop")
                model.event(s, "cancel_check", "仅用于取消的停工核查 · " + clean(note), row)
        require(not pending, "等待原生 SubagentStop，先核实停工 · " + "、".join(pending))
    if cmd == "bind":
        reading.invalidate(s)
        store.bind(db, s["id"], owner)
        # A repeated pause reason is a no-op, a new binding is a new generation.
        model.event(s, "bind", "切换主会话 · " + clean(a.evidence))
        s["gates"].update(persistent="unknown", hooks="unknown", readback_from=s["seq"] + 1)
        s.pop("compact_trigger_seq", None)
        if gap := runtime.compact_gap(s):
            model.event(s, "unconfirmed", "旧会话压缩未验证 · " + gap + " · 从新会话恢复")
            for flag in ("compacting", "compact_trigger", "compact_error", "awaiting_readback"):
                s.pop(flag, None)
        model.pause(s, "切换主会话 · " + clean(a.evidence), home)
        return
    if cmd == "unbind":
        require(not budget.pending(s), "请核实未结实验后再解绑")
        require(
            not runtime.compact_gap(s) or s["phase"] in model.TERMINAL,
            "压缩检查点未闭合，请补齐压缩回执或由新主会话接管",
        )
        require(not any(r["status"] in model.LIVE for r in model.current(s)), "请确认所有代理已停止")
        if s["phase"] not in model.TERMINAL:
            if bound:
                model.event(s, "unbind", "解除主会话绑定")
                s["gates"].update(persistent="unknown", hooks="unknown")
            model.pause(s, "手动解除绑定")
        store.bind(db, s["id"], None, preserve_receipts=s["phase"] in model.TERMINAL)
        return
    require(s["phase"] not in model.TERMINAL, "任务已结束，请新建独立任务")
    if cmd in {"revise", "cancel", "integrate", "rework", "deliver"}:
        require(not budget.pending(s), "上次实验未结，须核对外部记录并 settle 后再继续")
    if cmd == "trial":
        require(bound and owner == bound, "实验仅由绑定主代理执行")
        return budget.claim(s, store.root, home, a)
    if cmd == "settle":
        require(bound and owner == bound, "实验仅由绑定主代理核对")
        return budget.settle(s, a.tag, a.evidence)
    if cmd == "revise":
        model.revise(s, read_plan(a.plan), a.reason)
        budget.pin(s, store.root)
    elif cmd == "confirm":
        if s["phase"] == "paused" and s.get("previous_phase") == "draft":
            raise SwarmError("草稿已暂停，先核对四文件和任务图，再用 resume 恢复本版")
        require(s["phase"] == "draft", "先用 revise 生成完整待确认图")
        require(
            s["diagram_seq"] is not None and not diagram_issue(s, home),
            "确认图与当前方案不一致，请核实再恢复",
        )
        participation.check_plan(s["plan"])
        model.confirm(s, a.fingerprint, a.evidence)
    elif cmd == "persistent":
        require(owner, "须由正在运行的主会话核实持续状态")
        if is_dsh() and a.source in {"host", "user"}:
            signal = a.dsh_signal
            require(signal is not False, "DSH 已明确不可持续，不能登记为可用")
            require(a.source != "host" or signal is True, "DSH 无宿主持续状态证据，请先核实")
        runtime.persistent(s, a.source, a.evidence, home)
    elif cmd == "pause":
        model.pause(s, a.reason, home)
    elif cmd == "cancel":
        model.cancel(s, a.reason)
    elif cmd == "resume":
        model.resume(s, a.evidence)
        reading.invalidate(s)
    elif cmd == "capacity":
        require(a.capacity >= 1, "请输入实际最大并发数")
        s["capacity"] = a.capacity
        runtime.release_excess(s, home)
        model.event(s, "capacity", str(a.capacity) + " · " + clean(a.evidence))
    elif cmd == "finding":
        item = dict(at=now(), kind=a.kind, message=clean(a.message))
        if a.kind == "public" and s.get("workflow") == 2:
            item["version"] = s["plan"]["version"]
            s["public_epoch"] = s.get("public_epoch", 0) + 1
        s["findings"].append(item)
        model.event(s, "finding", a.kind + " · " + a.message)
    elif cmd == "config":
        item = clean(a.name, "临时调整名称", 120)
        if a.restore:
            require(item in s["temporary"] and not s["temporary"][item].get("restored"), "找不到待恢复记录")
            s["temporary"][item]["restored"] = clean(a.evidence)
        else:
            require(item not in s["temporary"], "请为每次调整使用不同编号")
            s["temporary"][item] = {"original": clean(a.evidence)}
        model.event(s, "config", item + (" · 已恢复 · " if a.restore else " · 原值 · ") + a.evidence)
    elif cmd == "reserve":
        participation.check_plan(s["plan"])
        blocked = quality.blocked_inputs(s, home)
        result = model.reserve(s, a.slots, exclude=blocked)
        if blocked and not result:
            raise SwarmError(" · ".join(k + " " + v for k, v in blocked.items()))
        dispatch = [brief(s, home, r) for r in result]
        # Reread the actual inputs after selection and directory preparation.
        quality.verify_batch_dependencies(s, home, result)
        return {"dispatch": dispatch, "blocked": blocked}
    elif cmd == "start":
        if a.local:
            require(not participation.MINIMUM, "正式方案须由原生子代理执行，主代理不能代替独立分工")
        if a.also:
            require(not a.via, "续派方式仅用于单项登记，不能与 --also 合用")
            require(not a.local and a.subject, "整批登记仅支持原生代理，每项须指定 identify 标识")
            runtime.bind_batch(store, s, db, [(a.key, a.agent, a.subject), *a.also])
        else:
            quality.verify_dependencies(s, home, model.lookup(s, a.key, {"reserved"}))
            runtime.bind_agent(store, s, db, a.key, a.agent, a.subject, a.local, via=a.via)
        participation.check_start(s)
        for key in [a.key, *(item[0] for item in a.also or [])]:
            if not a.local:
                exchange.handoffs(s, model.lookup(s, key))
    elif cmd == "usage":
        require(owner and owner == bound and a.generation == s["seq"], "线程绑定或版本变化，请重试")
        require(a.totals, "宿主未提供经核对的线程用量")
        stamp = now()
        for target, subject in [(s, owner)] + [(r, r.get("subject")) for r in model.current(s)]:
            if subject in a.totals and not target.get("local"):
                target["usage"] = dict(a.totals[subject], at=stamp)
            else:
                target.pop("usage", None)
        model.event(s, "usage", "主代理刷新本机线程累计用量")
        return {
            "at": stamp,
            "main": s.get("usage"),
            "workers": {r["key"]: r.get("usage") for r in model.current(s)},
        }
    elif cmd in {"send", "receipt", "read"}:
        actor = exchange.actor(s, owner, bound)
        if cmd == "read":
            require(actor != "main" and actor == a.key, "只允许当前分工本人读取")
            return reading.read(
                s,
                home,
                owner,
                model.lookup(s, actor),
                delta=a.delta,
                profile=getattr(a, "observed_profile", None),
            )
        if actor != "main":
            reading.require_read(s, model.lookup(s, actor))
        method = exchange.send if cmd == "send" else exchange.receipt
        return {"message": method(s, home, actor, a)}
    elif cmd in REPORTS:
        row = model.lookup(s, a.key)
        require(owner and owner in (bound, row["subject"]), "只接受已绑定主会话或本轮指定子代理的回报")
        if owner != bound:
            parent = parent_id()
            require(
                bound and parent and principal(parent) == bound,
                "回报来自旧主会话或父会话未知，请由当前主代理核实进展，必要时另开轮次",
            )
        if cmd == "report" and a.hold and s.get("workflow") == 2:
            require(
                a.ack is None and a.ack_id is None and a.share is None,
                "暂停时只回报安全点，恢复并回读后再确认纠偏或分享",
            )
        if owner != bound and not (cmd == "report" and a.hold):
            require(exchange.actor(s, owner, bound) == row["key"], "本人回报与轮次不符")
            reading.require_read(s, row)
        if cmd == "report" and a.ack is not None and not row.get("local"):
            require(owner == row["subject"] and owner != bound, "纠偏须由绑定子代理亲自回执")
        if cmd == "submit":
            if participation.MINIMUM and owner == bound:
                raise SwarmError("正式成果须由本轮原生子代理亲自提交。已停工时保留原件，核实后另开轮次。")
            exchange.ensure_clear(s, row["key"])
        if cmd != "report" or not a.hold:
            quality.verify_dependencies(s, home, row)
        artifacts = quality.files(safe(home, row["directory"]), a.file) if a.file else None
        if cmd == "report":
            if s.get("workflow") == 2:
                row["reported_by"] = "worker" if owner != bound else "main"
                if a.completed:
                    row["completed"] = clean(a.completed)
                if a.help_request:
                    require(a.blocker, "求助请同时说明 --blocker")
                    row["help"] = clean(a.help_request)
                elif not a.hold and not a.blocker:
                    row.pop("help", None)
                if a.share:
                    peers = contacts.directory(s, row["key"])
                    require(owner != bound and peers, "仅本人向可联系的在途同伴分享")
                    note = clean(a.share, "共享发现", 600)
                    # Capture the exact rounds now. Finishing early must not hide a fact
                    # from its reader or make it available to a later replacement.
                    for peer in peers:
                        receiver = model.lookup(s, peer["key"])
                        facts = receiver.setdefault("received_notes", {}).setdefault(row["key"], [])
                        if note not in facts:
                            facts.append(note)
                            receiver["share_epoch"] = receiver.get("share_epoch", 0) + 1
                if a.completed or a.help_request or a.share:
                    model.event(
                        s,
                        "detail",
                        " · ".join(
                            filter(None, [row["reported_by"], a.completed, a.help_request, a.share])
                        ),
                        row,
                    )
            model.report(
                s,
                a.key,
                a.current,
                a.next,
                a.done,
                a.blocker,
                a.ack,
                a.evidence,
                a.hold,
                artifacts,
                a.ack_id,
            )
        else:
            exchange.verify_delivery(s, row, artifacts)
            model.submit(s, a.key, artifacts, a.evidence)
            row["submitted_by"] = "worker" if owner != bound else "main"
    elif cmd == "disposition":
        exchange.disposition(s, a.message, a.evidence)
    elif cmd == "correct":
        cid = model.correct(s, a.key, a.instruction)
        if a.message:
            exchange.link_correction(s, a.key, a.message)
        return {"key": a.key, "ack_id": cid}
    elif cmd == "stop":
        if a.not_started:
            runtime.reconcile_unstarted(s, a.key, home)
        model.stop(s, a.key, a.reason, home)
        runtime.release_excess(s, home)
    elif cmd == "review":
        extras = getattr(a, "also", None) or []
        require(not extras or a.verdict == "pass", "批量复验仅限逐项通过，失败请单独记录")
        for key, evidence in [(a.key, a.evidence), *extras]:
            row = model.lookup(s, key)
            if a.verdict == "pass":
                exchange.ensure_clear(s, key)
                quality.verify_dependencies(s, home, row)
                quality.verify_row(home, row)
            model.review(s, key, a.verdict == "pass", evidence, home)
    elif cmd == "audit":
        row = model.lookup(
            s, a.key, {"running", "blocked", "correcting", "paused", "submitted", "passed", "selected"}
        )
        quality.verify_dependencies(s, home, row)
        quality.verify_row(home, row)
        row["evidence"].append("主代理核验 · " + clean(a.evidence))
        model.event(s, "audit", a.evidence, row)
    elif cmd == "retry":
        return {"key": quality.retry(s, a.key, a.reason)["key"]}
    elif cmd == "merge":
        return {"key": quality.merge(s, home, a.keys, a.variant, a.tool, a.reason)["key"]}
    elif cmd == "select":
        for key, reason in [(a.key, a.reason), *(getattr(a, "also", None) or [])]:
            quality.select(s, home, key, reason)
    elif cmd == "integrate":
        participation.check_result(s)
        exchange.ensure_clear(s)
        return quality.integrate(s, home)
    elif cmd == "assemble":
        quality.assembled(s, home, a.file, a.evidence)
    elif cmd == "accept":
        quality.accept(s, home, a.requirement, a.evidence)
    elif cmd == "rework":
        quality.rework(s, a.task, a.reason, home)
    elif cmd == "deliver":
        participation.check_result(s)
        exchange.ensure_clear(s)
        return quality.deliver(s, home, a.evidence)
    else:
        raise SwarmError("不支持的操作")


def _profile(store, owner):
    if is_dsh():
        from . import dsh

        return dsh.inspect(store.root)["profile"]
    from . import usage

    return usage.profile(owner, hooks.codex_home())


def _dsh_usage(root, owner, state):
    """Associate only non-ambiguous, complete native counters with current threads."""
    from . import dsh

    snapshot = dsh.snapshot(root, owner, run=state["id"]) or {}
    ids = {owner, *(r["subject"] for r in model.current(state) if r.get("subject"))}
    names = {}
    for subject in ids:
        names.setdefault(subject[:16], []).append(subject)
    totals = {}
    for item in snapshot.get("usage", ()):
        matches = names.get(item["agent"], [])
        if len(matches) != 1 or item["role"] != ("lead" if matches[0] == owner else "worker"):
            continue
        counts = {key: item.get(key) for key in ("cached", "input", "output", "total")}
        if all(type(n) is int and n >= 0 for n in counts.values()) and (
            counts["cached"] + counts["input"] + counts["output"] == counts["total"]
        ):
            totals[matches[0]] = counts
    return totals


def execute(a):
    store = Store(a.root, user=not is_dsh() and hooks.installed_user())
    if is_dsh():
        require(parent_id(), "缺少 DSH 根会话身份")
    owner = principal()
    if a.command in {"trial", "settle"}:
        require(owner, "请在已绑定的主会话操作")
        a.run = a.run or store.lookup(owner)
        require(a.run, "当前会话未绑定任务")
        with user_routes.binding_lock(
            store.directory(a.run), "trial", wait_ms=0, busy="实验运行中，禁止并发计费或人工结清"
        ):
            return _execute(a, store, owner)
    if owner and a.command in {"init", "intake", "bind"}:
        with user_routes.binding_lock(store.root, owner):
            return _execute(a, store, owner)
    return _execute(a, store, owner)


def _execute(a, store, owner):
    cmd = a.command
    parent = parent_id()
    child = parent and owner and principal(parent) != owner
    if child:
        require(
            cmd in REPORTS
            or cmd
            in {
                "inbox",
                "contacts",
                "discover",
                "doctor",
                "validate",
                "identify",
                "profile",
                "status",
                "verify",
                "watch",
                "receipts",
                "plans",
            },
            "子线程只能查看任务和汇报指定轮次，主控操作请交给主会话",
        )
    if cmd == "profile":
        from . import guidance

        role = "solo" if a.solo else "worker" if child else "main"
        return guidance.choose(_profile(store, owner), role)
    if cmd == "identify":
        require(owner, "未检测到 CODEX_THREAD_ID")
        return {"subject": owner[:16]}
    if cmd == "discover":
        if is_dsh():
            # Scan the isolated installation and project only. Metadata is not tool access.
            roots = a.search_root or [store.root / ".agents/skills", store.root / "skills"]
            require(
                all(Path(path).resolve().is_relative_to(store.root) for path in roots),
                "DSH 仅搜索本次工作区",
            )
            installed = Path(__file__).resolve().parents[3]
            if not a.search_root and installed.name == "skills" and installed not in roots:
                roots.append(installed)
            return discovery.discover(store.root, a.query, phase=a.phase, roots=roots, limit=a.limit)
        return discovery.discover(store.root, a.query, phase=a.phase, roots=a.search_root, limit=a.limit)
    if cmd == "doctor":
        if is_dsh():
            from . import dsh

            return dsh.inspect(store.root)
        if store.user:
            return codex.inspect(store.root, user_home=hooks.codex_home())
        return codex.inspect(store.root)
    if cmd == "validate":
        p = read_plan(a.plan)
        participation.check_plan(p)
        return {"version": p["version"], "fingerprint": plan_hash(p)}
    recovery = {}
    if not is_dsh() and cmd in {"init", "intake", "bind"}:
        require(
            not user_routes.other_scope(store.root, owner, user=store.user),
            "同一会话已绑定另一作用域的任务，请在原入口安全解绑或新开对话",
        )
    if store.user and cmd in {"init", "intake", "bind"}:
        require(owner, "请在目标 Codex 对话内绑定用户版")
        cwd = Path.cwd().resolve(strict=True)
        require(store.root == cwd, "请从当前会话工作目录建档，勿切换目录")
        require(
            store.root != hooks.codex_home() and store.root.parent != store.root,
            "不能将配置目录或磁盘根目录用于用户任务",
        )
        found = user_routes.route(cwd, owner)
        if found and found != store.root:
            require(not Store(found, user=True).lookup(owner), "此会话在上级目录已有任务，请恢复原根目录")
    if cmd in {"init", "intake"}:
        require(a.run, "建档需要 --run 任务编号")
        if cmd == "intake":
            limit, path = getattr(a, "limit", None), getattr(a, "evaluator", None)
            rule = None if limit is None and path is None else dict(limit=limit, evaluator=path)
            if getattr(a, "final_reserve", None) is not None:
                require(rule is not None, "终评预留必须与总限额和入口一起登记")
                rule["final_reserve"] = a.final_reserve
            s = model.intake(a.run, a.goal, a.stale_after, budget=rule)
        else:
            s = model.initial(a.run, read_plan(a.plan), a.capacity, a.stale_after)
        reading.enable(s)
        budget.pin(s, store.root)
        store.create(s, owner, recovery=recovery)
        return summary(s, store.directory(a.run), store) | recovery
    name = a.run or store.lookup(principal(parent) if child and is_dsh() else owner)
    require(name, "当前线程没有绑定任务，请指定 --run")
    if is_dsh():
        bound = store.owner(name)
        require(cmd == "bind" or bound == principal(parent), "任务未绑定至当前 DSH 根会话")
        if cmd == "persistent" and a.source in {"user", "host"}:
            from . import dsh

            a.dsh_signal = dsh.inspect(store.root).get("persistent")
    home = store.directory(name)
    if cmd == "board":

        @contextmanager
        def guard():
            # Check the requested version before waiting and again at the marker change.
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                _, _, bound = store._load(db, name, expect=a.expect)
                require(not owner or bound in (None, owner), "请使用绑定主会话管理看板")
                yield
                db.commit()

        if a.action != "url":
            with guard():
                pass
        return board.command(
            store,
            name,
            a.action,
            a.port,
            lambda: runtime.snapshot(store, name, online=True),
            guard=guard,
            expect=a.expect,
        )
    if cmd == "read" and getattr(a, "host_profile", False):
        # Host I/O must not occupy the SQLite writer lock.
        s, bound, _ = store.observed(name, verify=True)
        require(a.key != "main" and exchange.actor(s, owner, bound) == a.key, "只允许当前分工本人读取")
        a.observed_profile = _profile(store, owner)
    if cmd == "usage":
        from .usage import observe

        s, bound, _ = store.observed(name, verify=True)
        require(owner and owner == bound and not child, "仅限绑定主会话刷新用量")
        a.generation = s["seq"]
        if is_dsh():
            a.totals = _dsh_usage(store.root, owner, s)
        else:
            a.totals = observe(s, owner, hooks.codex_home())
    if cmd == "contacts":
        s, bound, _ = store.observed(name, verify=True)
        require(a.expect is None or a.expect == s["seq"], "目录版本变化")
        key = exchange.actor(s, owner, bound)
        require(key != "main", "请用主代理看板查看联系关系")
        row = model.lookup(s, key)
        reading.require_read(s, row)
        peers = contacts.directory(s, key)
        if is_dsh():
            for peer in peers:
                peer["subject"] = model.lookup(s, peer["key"])["subject"][:16]
        return dict(key=key, seq=s["seq"], contacts=peers)
    if cmd == "inbox":
        s, bound, _ = store.observed(name, verify=True)
        require(a.expect is None or s["seq"] == a.expect, "消息序号已变化")
        return exchange.inbox(s, exchange.actor(s, owner, bound), a.all)
    if cmd == "status":
        if child:
            return runtime.snapshot(store, name, worker=owner)
        return runtime.snapshot(store, name)
    if child and cmd in {"plans", "receipts"}:
        s, bound, recs = store.observed(name, verify=True)
        actor = exchange.actor(s, owner, bound)
        if cmd == "plans":
            return [reading.worker_plan(s, model.lookup(s, actor))]
        return [dict(r, subject=r["subject"][:16]) for r in recs if r["subject"] == owner]
    if cmd == "plans":
        return store.plans(name)
    if cmd == "recover":
        return {"backup": store.repair(name, owner, expect=a.expect), "restored": True}
    if cmd == "pulse":
        require(owner, "pulse 仅限当前绑定主会话")
        if a.wait:
            from .monitor import wait

            require(a.expect is None, "等待变化时不要锁定旧序号")
            wait(store, name, owner, a.since, a.wait)
    if cmd in {"watch", "verify", "pulse"}:
        # The page must be read before the final revision check. A newer
        # writer can legitimately replace it after checked() releases its lock.
        for attempt in range(2):
            s, hashes = store.checked(
                name,
                recovery=recovery,
                expect=a.expect,
                reader=owner,
                automatic=bool(child),
                hook_owner=owner
                if cmd == "pulse"
                else principal(parent)
                if child and cmd == "watch"
                else None,
            )
            issue = diagram_issue(s, home)
            if cmd == "verify":
                current = _same_generation(store, s)
                if current is None:
                    return {
                        "ok": False,
                        "seq": s["seq"],
                        "verified": {},
                        "error": "无法核对最新序号，请重读 verify",
                    } | recovery
                if current:
                    result = {"verified": hashes, "seq": s["seq"]}
                else:
                    result = {
                        "ok": False,
                        "seq": s["seq"],
                        "verified": {},
                        "state_changed": True,
                        "error": "状态已变化，请重读 verify",
                    }
            else:
                # checked() pinned the expected parent under the same lock as this revision.
                worker = exchange.actor(s, owner, principal(parent)) if child else None
                result = runtime.advise(s, home, store, worker=worker)
            if result.get("state_changed"):
                if attempt or a.expect is not None or recovery:
                    return result | recovery
                continue
            if issue:
                result["diagram_issue"] = issue
                if cmd in {"watch", "pulse"}:
                    result["checks"].append({"action": issue})
            if cmd == "pulse":
                from .pulse import pulse

                for row in s["rows"]:
                    row["stale"] = runtime.is_stale(s, row)
                result = pulse({**s, **result}, a.since) | budget.balance(s)
                if issue:
                    result["diagram_issue"] = issue
            return result | recovery
    if cmd == "receipts":
        return [dict(r, subject=r["subject"][:16]) for r in store.receipts(name)]
    if cmd in GATED or cmd == "preflight":
        reg, url = runtime.registration(store, name)
    denied = None
    output = None
    binding = cmd == "bind"
    restore = binding and a.preserve
    if restore:
        require(a.takeover and owner, "接管恢复须指定 --takeover 及实际依据")
    if binding:
        clean("切换主会话 · " + clean(a.evidence))
    with store.edit(
        name,
        owner=owner,
        worker=cmd in REPORTS,
        binding=binding,
        takeover=binding and a.takeover,
        restore=restore,
        expect=a.expect,
        recovery=recovery,
        defer_projection=cmd != "read",
    ) as (s, db, _, bound):
        if cmd == "preflight" or cmd in GATED:
            require(s["phase"] not in model.TERMINAL, "任务已结束")
            # A board stop or restart can finish after registration and before
            # this transaction. Compare the marker under the same guard as stop.
            if not board.same_viewer(home, url):
                url = None
            result = runtime.preflight(store, s, db, bound, reg, url, final=cmd == "deliver")
            if cmd == "preflight":
                output = result
            elif not result["ok"] and not (cmd == "resume" and not s["confirmed"]):
                denied = result
        if cmd != "preflight" and denied is None:
            output = edit_action(a, store, home, s, db, bound, owner)
            if cmd in {"stop", "retry", "cancel", "revise", "rework", "review"}:
                exchange.retire(s)
    if denied:
        message = "暂停派工与合并 · " + " · ".join(denied["issues"])
        if "backup" in recovery:
            message += " · 检查差异备份 " + "、".join(recovery.get("backups", [recovery["backup"]]))
        raise SwarmError(message)
    if cmd == "trial":
        return budget.launch(store, owner, name, output, a.arg, url) | recovery
    if cmd == "reserve" and getattr(a, "brief", False):
        output["preflight"] = {k: result[k] for k in ("ok", "not_observed", "url")}
    if cmd in {"revise", "confirm", "bind"}:
        output = summary(s, home, store)
    if output is None:
        # The transaction already verified the reporting subject and its parent.
        # A submitter is no longer active and therefore cannot re-resolve as an actor.
        worker = a.key if cmd in {"report", "submit"} and owner != bound else None
        output = runtime.advise(s, home, store, worker=worker)
    return output | recovery
