"""运行真实 DSH 和本地脚本模型，核对未确认派工与同会话恢复。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "tools" / "native"))

from loopback import launch  # noqa: E402


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(launcher: Path):
    require(launcher.is_absolute() and launcher.is_file(), "需要本机 DSH 绝对路径")
    lab = PROJECT / ".lab"
    lab.mkdir(exist_ok=True)
    require(lab.resolve().parent == PROJECT, "测试目录必须位于本项目内")
    base = Path(tempfile.mkdtemp(prefix="dsh-recovery-", dir=lab))
    work = base / "work"
    work.mkdir()
    skill = PROJECT / "skills" / "swarm-it"
    (work / "plan.json").write_bytes((skill / "assets" / "plan.four.json").read_bytes())
    config = {
        "python": sys.executable,
        "bridge": str(skill / "scripts" / "dsh_bridge.py"),
        "cwd": str(work),
        "capacity": 8,
    }
    plugin = {"id": "swarm-it", "name": (PROJECT / "plugin" / "index.mjs").as_uri(), "config": config}
    patch = base / "overlay.yml"
    patch.write_text(json.dumps([{"insert": [plugin]}]), encoding="utf-8")
    session_id = None
    results = []
    for resumed in (False, True):
        queue = []
        if not resumed:
            queue.extend(
                [
                    ("swarm_it", {"args": ["doctor"]}),
                    ("swarm_it", {"args": ["--run", "example", "init", "plan.json", "--capacity", "4"]}),
                ]
            )
        queue.append(("subagent", {"name": "probe", "description": "check gate", "prompt": "test"}))
        notices = []
        outputs = []

        def callback(request, notices=notices, outputs=outputs, queue=queue):
            blocks = request["messages"][-1]["content"]
            notices.append("SWARM_IT plugin • recovery data only" in str(blocks))
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    outputs.append(block)
            return [queue.pop(0)] if queue else "done"

        result = launch(
            base,
            launcher,
            callback,
            "SWARM_IT gate probe",
            patches=[patch],
            timeout=150,
            resume=session_id,
        )
        require(result.returncode == 0 and not queue, "DSH 探针未正常完成")
        session = next(
            item
            for line in result.stdout.splitlines()
            if (item := json.loads(line)).get("type") == "session"
        )
        if resumed:
            require(session["sessionId"] == session_id, "恢复后根会话发生变化")
            require(notices[0] and sum(notices) == 1, "首个恢复请求缺少提示或重复注入")
        else:
            session_id = session["sessionId"]
            require(not any(notices), "全新任务不应注入恢复提示")
            doctor = json.loads(outputs[0]["content"][0]["text"])
            require(doctor["ok"] and doctor["host"] == "dsh", "插件自检未通过")
            require(json.loads(outputs[1]["content"][0]["text"])["phase"] == "draft", "建档失败")
        require(outputs[-1].get("is_error"), "未确认派工没有收到错误")
        results.append({"resume": resumed, "notice_count": sum(notices), "rejected": True})

    db = work / ".swarm-it" / "dsh.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute("SELECT kind, tool, status FROM native ORDER BY seq").fetchall()
        distinct = conn.execute("SELECT count(DISTINCT agent) FROM native").fetchone()[0]
    require(distinct == 1, "出现了未授权的子代理")
    require(rows.count(("tool_start", "subagent", "denied")) == 2, "派工拒绝回执不完整")
    require(rows.count(("tool_end", "subagent", "error")) == 2, "派工失败回执不完整")
    require(sum(kind == "restore" for kind, _, _ in rows) == 1, "恢复事件数量不符")
    summary = {
        "host": "DSH headless",
        "model": "loopback scripted",
        "phases": results,
        "events": rows,
        "distinct_agents": distinct,
    }
    report = base / "summary.json"
    report.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, required=True)
    print(run(parser.parse_args().launcher))
