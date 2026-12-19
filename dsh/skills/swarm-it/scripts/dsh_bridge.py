#!/usr/bin/env python3
"""Private JSON bridge for the DSH plugin. Never execute arbitrary CLI entry points."""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from swarm_it import dsh
from swarm_it.common import require, safe
from swarm_it.store import dsh_identity


def tool(root, packet):
    import swarm
    from swarm_it import controller

    args = packet["args"]
    require(
        isinstance(args, list)
        and 0 < len(args) <= 512
        and all(isinstance(arg, str) and "\0" not in arg for arg in args),
        "需要命令参数数组",
    )
    require(not any(a.split("=", 1)[0] == "--root" for a in args), "工作区由 DSH 绑定")
    parser = swarm.parser()
    parser.allow_abbrev = False
    usage, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(usage), contextlib.redirect_stderr(errors):
        try:
            parsed = parser.parse_args(args)
        except SystemExit as exc:
            if exc.code == 0 and ({"--help", "-h"} & set(args)):
                if len(args) == 1:
                    return {
                        "help": "DSH 运行命令见 references/dsh.md，单条命令参数用 [命令, --help]。"
                        "子代理先用 [identify]，收到登记通知后用 [read, KEY]。"
                    }
                return {"help": usage.getvalue().replace("dsh_bridge.py", "swarm_it").strip()[:3000]}
            hint = errors.getvalue().split("error:", 1)[0].strip().replace("dsh_bridge.py", "swarm_it")
            if "identify" in args:
                hint = '["identify"] 只返回本人的标识，KEY 在 send_message 中另行告知主代理。'
            raise ValueError("命令格式无效。用法 " + hint[:560]) from exc
    parsed.root = root
    command = parsed.command
    require(command not in {"hook", "user-hook", "bind"}, "禁止手动注入宿主事件或接管其他会话")
    require(command != "board" or parsed.action != "serve", "使用 board start 启动本地只读看板")
    if command in {"init", "validate", "revise"}:
        path = safe(root, parsed.plan)
        require(path.is_file() and path.stat().st_nlink == 1, "计划须为本项目独立文件")
        parsed.plan = path
    if command in {"capacity", "init"}:
        cap = dsh.inspect(root)["capacity"]
        require(cap and 0 < parsed.capacity <= cap, "容量超出 DSH 的实际配置")
    if command == "trial":
        require(packet.get("allowTrials") is True, "仅允许用户显式启用已审阅的专项评估入口")
    result = controller.execute(parsed)
    if parsed.brief:
        from swarm_it.concise import project

        result = project(command, result)
    if command == "contacts":
        paths = {dsh_identity(k)[:16]: v for k, v in packet.get("contacts", {}).items()}
        for entry in result["contacts"]:
            if entry.get("subject") in paths:
                entry["path"] = paths[entry["subject"]]
    return result


def invoke(action, packet):
    root = dsh.configure(packet)
    owner = dsh_identity(packet["rootId"])
    run = dsh.binding(root, owner)
    if action == "probe":
        return {"active": bool(run)}
    if action == "event":
        if not run:
            return {"active": False, "allow": True}
        return dsh.events(root, run, packet["events"])
    require(action == "tool", "未知插件请求")
    try:
        result = tool(root, packet)
    except (ValueError, OSError, sqlite3.Error) as exc:
        message = str(exc)
        if message == "当前线程没有唯一有效分工" and packet["agentId"] != packet["rootId"]:
            message += "。若已发身份，请用 wait_agent 等待主代理登记后再读。已提交者可直接结束。"
        return {"active": bool(dsh.binding(root, owner)), "ok": False, "error": message}
    ok = not isinstance(result, dict) or result.get("ok") is not False
    return {"active": bool(dsh.binding(root, owner)), "ok": ok, "result": result}


def respond(action, raw, bound):
    try:
        require(len(raw) <= 2**20, "插件请求过大")
        packet = json.loads(raw.decode("utf-8"))
        if action == "stream":
            action, packet = packet["action"], packet["packet"]
            require(isinstance(packet, dict), "无效数据包")
            lead = dsh_identity(packet["rootId"])
            require(lead == bound.setdefault("owner", lead), "拒绝跨主会话复用")
        result = invoke(action, packet)
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except (OSError, ValueError, IndexError, TypeError, KeyError, OverflowError, sqlite3.Error) as exc:
        error = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        encoded = json.dumps(dict(ok=False, allow=False, error=error, reason=error))
    finally:
        dsh.reset()
    sys.stdout.buffer.write(encoded.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def main():
    if len(sys.argv) != 2:
        raise SystemExit(2)
    stream = sys.stdin.buffer
    if sys.argv[1] != "stream":
        return respond(sys.argv[1], stream.read(2**20 + 1), {})
    bound = {}
    while raw := stream.readline(2**20 + 2):
        if not raw.endswith(b"\n"):
            raise SystemExit(2)
        respond("stream", raw[:-1], bound)
        del raw


if __name__ == "__main__":
    main()
