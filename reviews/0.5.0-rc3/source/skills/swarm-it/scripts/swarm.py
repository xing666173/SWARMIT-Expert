#!/usr/bin/env python3
"""SWARM_IT Codex CLI. Use Python 3.11+."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from swarm_it import __version__, hooks, user_routes


def parser():
    from swarm_it import participation

    floor = f"每个确认版本至少需要 {participation.MINIMUM} 名不同原生子代理，容量不足时分批补派"
    p = argparse.ArgumentParser(description="SWARM_IT · Codex 多代理任务协调器")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--root", type=Path, default=Path.cwd(), help="项目根目录")
    p.add_argument("--run", help="任务编号。省略时仅使用当前主会话的绑定")
    p.add_argument("--expect", type=int, help="写操作要求的状态序号，冲突即拒绝")
    p.add_argument(
        "--brief",
        action="store_true",
        help="在子命令前指定。输出单行 JSON，监督和写入省略协作历史，status 仅列当前进度与未结消息",
    )
    cmds = p.add_subparsers(required=True, dest="command")

    def command(name, help, *args, flags=()):
        sub = cmds.add_parser(name, help=help, description=help)
        for field in args:
            sub.add_argument(field)
        for flag in flags:
            sub.add_argument("--" + flag, required=True)
        return sub

    command("identify", "显示本线程的匿名短标识")
    sub = command("discover", "查找本机 Skill、插件、能力与替代方案", "query")
    sub.add_argument("--phase", choices=("plan", "task"), default="task")
    sub.add_argument("--search-root", type=Path, action="append")
    sub.add_argument("--limit", type=int, default=12)
    command("doctor", "核对 Codex 实际发现、启用、来源和信任状态")
    command("validate", f"校验计划与依赖并计算方案指纹，clarifications 可省略或填空列表。{floor}", "plan")
    sub = command("intake", "收到新需求即建立四文件，不生成可确认的分工图", flags=["goal"])
    sub.add_argument("--stale-after", type=int, default=300, help="过期标记秒数")
    sub.add_argument("--limit", type=int, help="登记公榜等稀缺评估上限，和 --evaluator 同用")
    sub.add_argument("--evaluator", help="计费专用 Python 脚本，相对工作区")
    sub.add_argument("--final-reserve", type=int, help="同一总额度内另留的终评次数，须小于 --limit")
    sub = command("init", "创建独立任务、四份记录和待确认图，需求明确时无需补充问答", "plan")
    sub.add_argument(
        "--capacity", type=int, required=True, help="当前实际并发上限，排除主线程，可低于累计人数下限"
    )
    sub.add_argument("--stale-after", type=int, default=300, help="过期标记秒数")
    command("revise", "保留历史并提交新版本，澄清可选，新图必须重新确认", "plan", flags=["reason"])
    command("confirm", "仅在用户明确确认当前图和安排后登记", "fingerprint", flags=["evidence"])
    sub = command("bind", "显式更换绑定，恢复前须复核", flags=["evidence"])
    sub.add_argument("--takeover", action="store_true")
    sub.add_argument("--preserve", action="store_true", help="旧主不可用且投影冲突时，先备份差异再接管")
    command("unbind", "在任务结束或无在途工作时解除当前会话绑定")
    command("persistent", "根据可信宿主信号或本会话用户确认登记持久模式", flags=["evidence"]).add_argument(
        "source", choices=("host", "user", "unknown", "off")
    )
    command("preflight", "实查注册、信任、回读和看板，就绪方可派工")
    sub = command("pulse", "主代理仅回读新增监督信号，省略历史")
    sub.add_argument("--since", help="上次返回的 cursor")
    sub.add_argument("--wait", type=float, default=0, help="无待办时最长等待 120 秒，仅配合 --since")
    command("profile", "只读核对本线程模型和推理强度，不改变持久模式门禁").add_argument(
        "--solo", action="store_true", help="查看独立执行提示"
    )
    sub = command("read", "绑定子代理本人主动读取四份 Markdown 授权段", "key")
    sub.add_argument("--delta", action="store_true")
    sub.add_argument("--host-profile", action="store_true", help="按本机当前线程的真实模型选择开工提示")
    command("contacts", "查看当前分工可自主联系的在途同伴")
    command("usage", "主代理显式读取并更新本机与任务匹配的 Codex 线程累计用量")
    sub = command(
        "trial", "仅主代理复验后显式扣一次额度并运行指定入口", "key", flags=["file", "tag", "execute"]
    )
    sub.add_argument("--stage", choices=("explore", "final"), help="已预留终评的计划须明确阶段")
    sub.add_argument(
        "--arg",
        action="append",
        default=[],
        help="逐个传参，至少含独立 {file}，可传 {sha256}、{tag}、{stage}",
    )
    command("settle", "中断后人工核对实验结果，不退还额度或重试", "tag", flags=["evidence"])
    command("status", "查看完整状态和版本指纹")
    command("plans", "查看各轮已留档的设计输入")
    command("receipts", "查看各事件最近的四文件回读摘要和累计次数")
    command("verify", "重新读取四份 Markdown 并核对投影")
    command("recover", "备份有冲突的文件并从事务记录重建投影").add_argument(
        "--preserve", required=True, action="store_true"
    )
    sub = command("board", "实际启动、查看或关闭本地只读看板")
    sub.add_argument("action", choices=("serve", "start", "url", "stop"))
    sub.add_argument("--port", type=int, default=0)
    command("watch", "核实产物、阻塞、过期与空闲调度建议")
    command("capacity", "更新宿主当前并发容量，不改全局配置", flags=["evidence"]).add_argument(
        "capacity", type=int
    )
    command("pause", "要求在途代理在安全点暂停", flags=["reason"])
    command("cancel", "核实在途工作停止、外部配置已恢复后取消并保留历史", flags=["reason"]).add_argument(
        "--stop-evidence",
        action="append",
        nargs=2,
        metavar=("KEY", "依据"),
        help="仅在取消时逐项记录缺少原生停止回执的已提交轮次及独立停工依据",
    )
    command("resume", "重查门禁、回执和当前确认版本", flags=["evidence"])
    command("finding", "记录发现或约束", "kind", "message")
    command("config", "登记外部临时配置原值或恢复依据", "name", flags=["evidence"]).add_argument(
        "--restore", action="store_true"
    )
    command("reserve", "为所有就绪且有空位的候选生成派工单").add_argument(
        "--slots", type=int, required=True, help="本批实际可用的子代理空位"
    )
    sub = command("start", f"登记已启动的原生代理。{floor}", "key", "agent")
    sub.add_argument("--subject", help="identify 返回的标识")
    sub.add_argument("--local", action="store_true", help=argparse.SUPPRESS)
    via = sub.add_mutually_exclusive_group()
    via.add_argument(
        "--via-message", dest="via", action="store_const", const="message", help="仅用空白预留登记消息唤醒"
    )
    via.add_argument(
        "--via-followup", dest="via", action="store_const", const="followup", help="仅用显式续派许可登记"
    )
    sub.add_argument(
        "--also",
        action="append",
        nargs=3,
        metavar=("KEY", "AGENT", "SUBJECT"),
        help="收齐原生身份后重复添加其余任务，整批核对全部预留与回执",
    )
    sub = command("report", "汇报进度或暂停回执", "key", flags=["current", "next"])
    sub.add_argument("--done", type=int)
    for field in ("blocker", "ack", "ack-id", "evidence"):
        sub.add_argument("--" + field)
    sub.add_argument("--completed", help="本人已完成项和说明")
    sub.add_argument("--help-request", help="受阻时需要的协助，同时提供 --blocker")
    sub.add_argument("--share", help="向可联系对象公开一项非敏感发现")
    sub.add_argument("--hold", action="store_true")
    sub.add_argument("--file", action="append")
    sub = command("send", "按当前线程身份登记可追踪消息，正文不得含凭据", "sender", "recipient", "text")
    sub.add_argument("--kind", choices=("note", "handoff", "feedback"), default="note")
    sub.add_argument("--file", action="append")
    sub.add_argument("--reply-to")
    sub.add_argument("--replace", help="替换被拒收的消息编号")
    command("disposition", "主代理核实对端停工影响", "message", flags=["evidence"])
    command("inbox", "查看本轮消息和纠偏，主代理可核对全部").add_argument("--all", action="store_true")
    sub = command("receipt", "实名签收或拒收，签收文件须逐项提供实测 SHA-256", "message")
    verdict = sub.add_mutually_exclusive_group(required=True)
    verdict.add_argument("--accept", metavar="EVIDENCE")
    verdict.add_argument("--reject", metavar="REASON")
    sub.add_argument("--sha256", action="append")
    command("correct", "下发纠偏并要求回执", "key", flags=["instruction"]).add_argument(
        "--message", help="关联被拒收的消息编号"
    )
    command("submit", "接手产物，按工作目录中的原文件计算指纹", "key", flags=["evidence"]).add_argument(
        "--file", action="append", required=True
    )
    command("stop", "记录经主代理核实的异常停止或派工失败", "key", flags=["reason"]).add_argument(
        "--not-started",
        action="store_true",
        help="仅限已核实新建失败且未启动的空白预留，保留同批其他线程的启动回执",
    )
    command("audit", "核实中间产物与检查点", "key", flags=["evidence"])
    sub = command("review", "登记独立复验结果", "key", flags=["evidence"])
    sub.add_argument("verdict", choices=("pass", "fail"))
    sub.add_argument(
        "--also",
        action="append",
        nargs=2,
        metavar=("KEY", "EVIDENCE"),
        help="仅限 pass，可重复添加其他通过复验的轮次和各自的独立证据",
    )
    command("retry", "保留失败轮次并创建改派轮次", "key", flags=["reason"])
    command(
        "merge", "登记合并稿和来源，仍需派工与独立复验", flags=["variant", "tool", "reason"]
    ).add_argument("keys", nargs="+")
    sub = command("select", "发布唯一已通过的版本", "key", flags=["reason"])
    sub.add_argument(
        "--also",
        action="append",
        nargs=2,
        metavar=("KEY", "REASON"),
        help="可重复添加其他任务的入选轮次和各自的选择理由",
    )
    command("integrate", "复算全部采用稿哈希并复制到新整合目录")
    command("assemble", "登记定制整合文件并重置整体复验", flags=["evidence"]).add_argument(
        "--file", action="append", required=True
    )
    command("accept", "逐条登记整体验收证据", "requirement", flags=["evidence"])
    command("rework", "指定失败任务，保留通过成果并使受影响下游失效", "task", flags=["reason"])
    command("deliver", "核实四文件、采用稿、整体复验与临时配置恢复", flags=["evidence"])
    command("hook", "处理受信任 Codex hook 的标准输入，不接受命令文本")
    command("user-hook", "仅供用户级 Codex hooks 调用")
    return p


def _user_callback(root, event):
    # Unbound conversations do not need the board, controller or scheduler.
    from swarm_it.runtime import callback

    return callback(root, event, user=True)


def main(argv=None):
    values = sys.argv[1:] if argv is None else argv
    if len(values) == 3 and values[0] == "--root" and values[2] == "user-hook":
        args = argparse.Namespace(root=Path(values[1]), command="user-hook")
    else:
        args = parser().parse_args(values)
    if args.command in {"hook", "user-hook"}:
        try:
            raw = sys.stdin.buffer.read(16 * 1024 * 1024 + 1)
            value = json.loads(raw.decode("utf-8-sig"))
            if args.command == "user-hook":
                value = user_routes.handle(args.root, value, _user_callback)
            else:
                from swarm_it.runtime import callback

                value = hooks.handle(args.root, value, callback)
        except Exception:
            print("SWARM_IT hook 输入无效，检查注册和回读。", file=sys.stderr)
            return 1
        print(json.dumps(value, ensure_ascii=True))
        return 0
    try:
        from swarm_it.controller import execute

        output = execute(args)
        if output is not None:
            if args.brief:
                from swarm_it.common import dumps
                from swarm_it.concise import project

                print(dumps(project(args.command, output)))
            else:
                print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
        return 2 if isinstance(output, dict) and output.get("ok") is False else 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
