"""Explicit, at-most-once evaluator runs. Accounting precedes all external I/O."""

from __future__ import annotations

import subprocess
import sys
import tempfile

from . import model, participation, quality
from .common import artifact, clean, now, require, safe, slug


def pin(s, root):
    rule = s["plan"].get("budget")
    if rule:
        manifest = artifact(root, rule["evaluator"])
        require(s.setdefault("evaluator_file", manifest) == manifest, "计费入口已变化，请核对原版文件")


def pending(s):
    return next((t for t in s.get("trials", ()) if "result" not in t), None)


def _quota(limit, used):
    return dict(limit=limit, used=used, left=limit - used)


def balance(s):
    rule = s["plan"].get("budget")
    if not rule:
        return {}
    # Failed and unsettled tickets still consume a slot, including after a plan revision.
    trials = s.get("trials", ())
    total = _quota(rule["limit"], len(trials))
    total["pending"] = (pending(s) or {}).get("tag")
    if "final_reserve" in rule:
        reserve = rule["final_reserve"]
        finals = sum(t.get("stage") == "final" for t in trials)
        total.update(
            final_reserve=reserve,
            explore=_quota(rule["limit"] - reserve, len(trials) - finals),
            final=_quota(reserve, finals),
        )
    return {"budget": total}


def _files(s, root, home, key, filename, stage):
    row = model.lookup(s, key, {"passed", "selected"})
    if stage == "final":
        require(
            row["status"] == "selected" and s["selected"].get(row["task"]) == key,
            "终评仅限按统一标准复验并选定的当前采用稿",
        )
    require(
        not row.get("invalid_source") and row.get("submitted_by") == "worker", "须由子代理本人提交有效候选"
    )
    quality.verify_dependencies(s, home, row)
    quality.verify_row(home, row)
    entry = next((f for f in row["artifacts"] if f["path"] == filename), None)
    require(entry, "评估输入必须是本次复验的候选文件")
    pin(s, root)
    return entry, safe(safe(home, row["directory"]), filename)


def claim(s, root, home, a):
    """Called in Store.edit, under the same writer lock as the full preflight."""
    rule = s["plan"].get("budget")
    require(rule, "本任务未登记计费入口与限额")
    require(s["confirmed"] and s["phase"] == "active", "仅在确认后且未暂停的执行阶段评估")
    participation.check_result(s)
    require(a.execute == rule["evaluator"], "须显式指定与登记一致的计费脚本相对路径")
    require(a.arg.count("{file}") == 1, "用且仅用一个 --arg {file} 传递候选文件")
    stage = getattr(a, "stage", None)
    split = "final_reserve" in rule
    if not split:
        require(stage in (None, "explore"), "本计划未登记终评预留额度")
        stage = "explore"
    require(stage in ("explore", "final"), "分账计划须显式指定 --stage explore 或 --stage final")
    if split:
        require(
            a.arg
            in (["{file}", "{stage}"], ["{file}", "{sha256}", "{stage}"], ["{file}", "{tag}", "{stage}"]),
            "分账入口参数须依次为 {file}、可选的 {sha256} 或 {tag}、{stage}，禁止手填阶段",
        )
    tag = slug(a.tag)
    available = balance(s)["budget"]
    require(not available["pending"], "上次评估未结，请核实进程已结束和外部记录后使用 settle，不要重试")
    require(available["left"] > 0, "剩余实验额度为零")
    if split:
        require(available[stage]["left"] > 0, f"{stage} 阶段剩余额度为零")
    trials = s.setdefault("trials", [])
    require(all(t["tag"].casefold() != tag.casefold() for t in trials), "实验编号已使用")
    entry, _ = _files(s, root, home, a.key, a.file, stage)
    require(
        all(t.get("stage", "explore") != stage or t["sha256"] != entry["sha256"] for t in trials),
        "本阶段相同文件已扣费，禁止重复提交",
    )
    ticket = dict(
        tag=tag,
        stage=stage,
        key=a.key,
        version=s["plan"]["version"],
        at=now(),
        path=a.file,
        sha256=entry["sha256"],
    )
    trials.append(ticket)
    model.event(
        s, "trial", f"{tag} · {stage} · {a.key} · {len(trials)}/{rule['limit']} · {entry['sha256']}"
    )
    return ticket


def settle(s, tag, result):
    ticket = pending(s)
    require(ticket and ticket["tag"] == tag, "找不到匹配的未结实验")
    ticket.update(result=clean(result, "评估结果", 500), settled_at=now())
    model.event(s, "settle", tag + " · " + ticket["result"])
    return dict(tag=tag, **balance(s))


def _excerpt(stream):
    stream.seek(0)
    data = stream.read(2049)
    return data[:2048].decode("utf8", "replace").strip() + ("…" if len(data) > 2048 else "")


def launch(store, owner, name, ticket, args, url):
    """No database lock across the subprocess. A crash leaves a charged ticket."""
    from . import runtime, board
    from .common import age

    home = store.directory(name)
    s, _ = store.checked(name, hook_owner=owner, automatic=True)
    require(
        s["phase"] == "active" and s["confirmed"] and pending(s) == ticket, "实验状态变化，核对已扣额度"
    )
    require(not s["gates"]["issues"], "运行条件变化，请核对已扣额度")
    stage = ticket.get("stage", "explore")
    entry, path = _files(s, store.root, home, ticket["key"], ticket["path"], stage)
    require(entry["sha256"] == ticket["sha256"], "候选变化，核对已扣额度")
    evaluator = safe(store.root, s["evaluator_file"]["path"])
    tokens = {"{file}": str(path), "{sha256}": ticket["sha256"], "{tag}": ticket["tag"], "{stage}": stage}
    command = [sys.executable, "-I", "-B", "-X", "utf8", str(evaluator), *(tokens.get(x, x) for x in args)]
    # No stale readback after a long file check or a concurrent interruption.
    require(
        not runtime.compact_gap(s)
        and s["gates"]["persistent"] in {"host", "user"}
        and age(s["gates"].get("persistent_at")) <= runtime.FRESH_SECONDS
        and runtime._confirmed_readback(s, store)
        and url
        and board.same_viewer(home, url)
        and board.live_url(home, name) == url,
        "启动前门禁已变化，请核对未结额度",
    )
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.run(command, cwd=store.root, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
        output = dict(
            ok=proc.returncode == 0, exit=proc.returncode, stdout=_excerpt(out), stderr=_excerpt(err)
        )
    with store.edit(name, owner=owner) as (state, *_):
        require(pending(state) == ticket, "实验已人工核对，勿重试")
        summary = settle(state, ticket["tag"], f"进程退出码 {proc.returncode}，需另核对评分证据")
    return output | summary
