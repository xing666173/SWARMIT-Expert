#!/usr/bin/env python3
"""Read-only regression check of Codex discovery and a SWARM_IT run's receipts.

No turns, synthetic events, trust edits, state repair, or preflight mutations.
The installed target's Python code is never imported.
"""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "swarm-it" / "scripts"))

from swarm_it import codex, hooks, model, records, user_routes
from swarm_it.common import SwarmError, age, digest, dumps, require, safe, slug
from swarm_it.runtime import compact_gap, missing_stops, missing_tools, relevant_receipt
from swarm_it.store import Store, principal


@contextmanager
def _reader(store):
    """Pin the ledger while reading projections. Never load a write connection."""
    require(
        store.db.is_file() and store.db.stat().st_nlink == 1, "找不到独立任务库，请先在目标项目初始化任务"
    )
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = safe(store.root, f"{store.base.name}/{store.db.name}{suffix}")
        require(not sidecar.exists(), "任务库在写入或有待恢复的日志，等待写入结束后重试")
    # Even mode=ro may create -wal and -shm files. SWARM_IT uses rollback
    # journaling, identified by the database header's write/read versions.
    with store.db.open("rb") as source:
        require(source.read(20)[18:20] == b"\x01\x01", "任务库日志格式不符，请核对原任务库")
    with closing(sqlite3.connect(store.db.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


def _read_ledger(root: Path, run, *, user=False):
    store = Store(root, user=user)
    with _reader(store) as db:
        name = slug(run) if run else store.lookup(principal(), db)
        require(name, "未找到本线程绑定，请显式指定 --run 任务编号")
        state, dirty, owner = store._load(db, name)
        if store.overlay_fault(db, state):
            raise SwarmError("存在尚未处理的 hook 回读故障，请核对四份记录并恢复后再检查")
        receipts = store.receipts(name, db)
        expected = store.expected_records(state, db)
        directory = store.directory(name)
        files = {}
        for filename in records.NAMES:
            try:
                target = safe(directory, filename)
                valid = target.is_file() and target.stat().st_nlink == 1
                raw = target.read_bytes() if valid else None
                files[filename] = digest(raw) if raw == expected[filename].encode("utf-8") else None
            except (OSError, ValueError):
                files[filename] = None
        return state, dirty, owner, receipts, files


def local(root: Path, run=None, *, user=False) -> dict:
    """Read existing state and summarize it without echoing IDs, prompts or paths."""
    state, dirty, owner, receipts, files = _read_ledger(root, run, user=user)
    errors, pending = [], []
    if user and owner:
        workspace = Path(root).resolve(strict=True)
        if user_routes.other_scope(workspace, owner, user=True):
            errors.append("当前主会话同时绑定了项目版，请核实两个入口并安全解除冲突")
        try:
            routed = user_routes.route(workspace, owner)
        except ValueError:
            errors.append("用户会话索引冲突或损坏。请先核实当前工作目录与上级目录的绑定")
            routed = None
        if routed != workspace:
            errors.append(
                "用户会话索引缺失或异常。核对原工作目录及 CODEX_HOME，由绑定主线程执行 "
                "--run <任务编号> recover --preserve 后重新核对回执"
            )
    if dirty:
        errors.append("投影写入尚未完成。保持现场，核查中断后再按需 recover --preserve")
    if not all(files.values()):
        errors.append("四文件缺失、链接异常或内容不一致。先保留差异，再按需 recover --preserve")
    history_only = not owner and state["phase"] in model.TERMINAL
    if history_only:
        pending.append("任务已结束并解除绑定。历史回执的主、子线程归属未知，仅供查阅，不能据此判定通过")
    elif not owner:
        errors.append("任务没有绑定主会话，请在对应 Codex 会话中核查 bind")
    elif principal() != owner:
        pending.append("当前终端无法确认主线程归属。回到绑定的 Codex 主会话核查 identify")
    if gap := compact_gap(state):
        errors.append(gap)
    current = digest(dumps(files)) if not dirty and all(files.values()) else None
    missing = set(missing_tools(state, receipts, owner)) if owner else set()
    events = {}
    for event in hooks.EVENTS:
        rows = [r for r in receipts if r["event"] == event]
        main = [r for r in rows if owner and r["subject"] == owner]
        children = [r for r in rows if owner and r["subject"] != owner]
        # Child tool observations cannot satisfy a parent's recent tool check.
        relevant = [r for r in rows if relevant_receipt(r, owner)]
        verified = False
        for r in rows:
            valid = (
                type(r["count"]) is int
                and r["count"] > 0
                and type(r["seq"]) is int
                and 1 <= r["seq"] <= state["seq"]
                and re.fullmatch("[0-9a-f]{64}", r["record_hash"])
                and re.fullmatch("[0-9a-f]{64}", r["subject"])
                and age(r["at"]) != float("inf")
            )
            if not valid:
                errors.append(f"{event} 回执字段异常，检查任务库及系统时间")
            if current and r["seq"] == state["seq"]:
                if r["record_hash"] != current:
                    errors.append(f"{event} 同一序号的四文件摘要冲突")
                elif valid and r in relevant:
                    verified = True
        latest = max(relevant if owner else rows, key=lambda r: (r["seq"], r["at"]), default=None)
        if not latest:
            evidence = "未观察" if not rows else "缺目标主体回执"
        elif not owner:
            evidence = "历史回执（归属未知）"
        elif verified:
            evidence = "本版回读"
        elif latest["seq"] < state["seq"]:
            evidence = "历史回读"
        else:
            evidence = "未能核对"
        if event in missing:
            pending.append(f"缺少当前会话近期主线程 {event}。在绑定会话执行正常的 verify 后再核查")
        events[event] = {
            "evidence": evidence,
            "main": sum(r["count"] for r in main),
            "child": sum(r["count"] for r in children),
            "unattributed": 0 if owner else sum(r["count"] for r in rows),
            "seq": latest["seq"] if latest else None,
            "at": latest["at"] if latest else None,
        }
    if not history_only and any(not item["seq"] for item in events.values()):
        pending.append("部分事件尚无目标主体回执。仅在真实发生对应操作后复核，无需人为触发权限请求")
    post = events["PostCompact"]["seq"]
    if owner and post and not compact_gap(state) and state.get("compact_trigger_seq") != post:
        pending.append("缺少本次压缩前后 trigger 匹配记录，请结合宿主事件核查")
    # bind retains historical SubagentStop evidence. It cannot stand in for
    # another worker, a later start, or new work on a previously idle worker.
    starts = {r["subject"]: r for r in receipts if r["event"] == "SubagentStart"}
    stops = {r["subject"]: r for r in receipts if r["event"] == "SubagentStop"}
    waiting = {
        who
        for who, start in starts.items()
        if not (stop := stops.get(who))
        or stop["seq"] < start["seq"]
        or (stop["at"], stop["seq"]) <= (start["at"], start["seq"])
    }
    if waiting:
        pending.append(
            f"{len(waiting)} 个子线程尚无对应的停止回执。待线程正常完成后核实，历史停止记录不能替代"
        )
    for row in missing_stops(state, receipts):
        # Only the individual IDs have a 48-character limit.
        key = f"{slug(row['task'])}-{slug(row['variant'])}-{int(row['round'])}"
        pending.append(f"{key} 缺少本轮派工后的停止回执，请核对原生线程状态")
    if not history_only and not any(item["evidence"] == "本版回读" for item in events.values()):
        pending.append("没有与当前四文件同序号的回执。状态变化后，等待下一次正常回读")
    return {
        "run": state["id"],
        "seq": state["seq"],
        "phase": slug(state["phase"]),
        "confirmed": bool(state["confirmed"]),
        "bound": bool(owner),
        "files": {k: v is not None for k, v in files.items()},
        "events": events,
        "errors": errors,
        "pending": pending,
    }


def check(root, run=None, *, user=False) -> dict:
    """Use discovery, not the state-changing preflight command."""
    root = Path(root).resolve(strict=True)
    registration = codex.inspect(root, user_home=hooks.codex_home()) if user else codex.inspect(root)
    errors = list(registration["errors"])
    ledger = None
    pending = []
    try:
        ledger = local(root, run, user=user)
        errors.extend(ledger["errors"])
        pending.extend(ledger["pending"])
    except (KeyError, OSError, TypeError, sqlite3.Error, OverflowError, ValueError) as exc:
        # Database contents and error messages from SQLite may be user-controlled.
        errors.append(
            str(exc) if isinstance(exc, SwarmError) else "无法只读核实状态，请核对任务库、编号与软件版本"
        )
    if not registration["ok"]:
        errors.append(
            "宿主未确认用户级注册与信任。核对 CODEX_HOME 和策略，并由用户在桌面端设置的 Hooks 页面审阅"
            if user
            else "宿主未确认完整注册与信任。核对项目路径、个人或组织策略，并由用户在 /hooks 审阅"
        )
    return {
        "code": 2 if errors else 3 if pending else 0,
        **({"scope": "user"} if user else {}),
        "registration": registration,
        "ledger": ledger,
        "errors": errors,
        "pending": pending,
        "boundary": "本地回执可核查记录。请结合 Codex 界面或原生 hook/completed 日志确认真实来源及模型回读。",
    }


def render(report):
    reg = report["registration"]
    ledger = report["ledger"]
    label = {0: "已观察全部事件", 2: "存在阻塞", 3: "尚待观察"}[report["code"]]
    print(f"SWARM_IT 宿主核验 · {label}")
    scope = "用户级" if report.get("scope") == "user" else "项目"
    print(f"Codex CLI {reg['version'] or '未知'} · {scope} Skill {'已发现' if reg['skill'] else '未核实'}")
    if ledger:
        print(f"任务 {ledger['run']} · 序号 {ledger['seq']} · 阶段 {ledger['phase']}")
        print("  ".join(f"{name} {'一致' if ok else '异常'}" for name, ok in ledger["files"].items()))
    print("事件 | 注册 | 回读 | 主 / 子 / 归属未知次数 | 记录序号 | 最近回执 UTC")
    for event in hooks.EVENTS:
        status = reg["hooks"].get(event, {})
        if status.get("ok"):
            installation = "可信"
        elif not status.get("count"):
            installation = "未发现" if status else "未核实"
        elif status["count"] > 1:
            installation = "重复"
        elif not status.get("enabled"):
            installation = "已禁用"
        elif not status.get("matches"):
            installation = "定义或来源不符"
        else:
            installation = {"untrusted": "未信任", "modified": "已变化"}.get(status["trust"], "待核实")
        row = ledger["events"][event] if ledger else None
        detail = (
            (
                f"{row['evidence']} | {row['main']} / {row['child']} / {row['unattributed']} | "
                f"{row['seq'] or '—'} | {row['at'] or '—'}"
            )
            if row
            else "无法读取"
        )
        print(f"{event} | {installation} | {detail}")
    for problem in report["errors"]:
        print("阻塞 ·", problem)
    for note in report["pending"]:
        print("待验证 ·", note)
    print(report["boundary"])


def main():
    parser = argparse.ArgumentParser(
        description="只读核查真实 Codex 注册与已有任务回执，不发起会话、不补造事件"
    )
    parser.add_argument("--root", type=Path, required=True, help="任务所在的工作目录")
    parser.add_argument(
        "--user", action="store_true", help="核查用户级安装及工作目录的 .swarm-it-user 记录"
    )
    parser.add_argument("--run", help="已有任务编号，省略时按当前主线程查找")
    parser.add_argument("--json", action="store_true", help="输出可解析的检查结果")
    args = parser.parse_args()
    try:
        report = check(args.root, args.run, user=args.user)
    except (OSError, ValueError):
        parser.error("请核对工作目录及 CODEX_HOME" if args.user else "目标项目目录不可读取")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        render(report)
    return report["code"]


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
