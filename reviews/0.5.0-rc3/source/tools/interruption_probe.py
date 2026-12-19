"""Opt-in live interruption and resumption in one disposable app-server thread."""

import argparse
import json
from pathlib import Path
import secrets
import time

from native_probe import Client, tag


def run(folder):
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    log = []
    c = Client(folder, log)
    try:
        c.start()
        marker = "RUN-" + secrets.token_hex(8)
        replies = c.ask(
            "这是离线中断恢复试验，禁止使用工具或派工。请记下任务检查点标识 "
            + marker
            + "，原样回复标识即可。"
        )
        c.note("checkpoint", exact=any(r.strip() == marker for r in replies))
        turn = c.request(
            "turn/start",
            {
                "threadId": c.tid,
                "input": [
                    {
                        "type": "text",
                        "text": "禁止使用工具或派工。给出 14 条如何验证多文件一致性的测试建议，每条至少 30 字。",
                    }
                ],
            },
        )["turn"]
        deadline = time.monotonic() + 120
        while True:
            r = c.read(deadline)
            if r.get("method") == "item/agentMessage/delta":
                c.note("partial-answer-observed")
                break
            if r.get("method") == "turn/completed":
                raise RuntimeError("Answer already completed")
        n = len(log)
        c.request("turn/interrupt", {"threadId": c.tid, "turnId": turn["id"]})
        while not any(e["name"] == "turn/completed" for e in log[n:]):
            c.read(deadline)
        if not any(e["name"] == "turn/completed" and e["status"] == "interrupted" for e in log[n:]):
            raise RuntimeError("Interruption unconfirmed")
        try:
            reply = c.request("thread/resume", {"threadId": c.tid, "sandbox": "read-only"})
            c.note("resume-response", same_thread=reply["thread"]["id"] == c.tid)
        except RuntimeError:
            c.note("resume-unavailable")
        after = c.ask("不要运行工具。忽略刚才中断的工作，只原样回复第一次约定的检查点标识。")
        success = any(r.strip() == marker for r in after)
        c.note("recall", same_thread=tag(c.tid), exact=success)
        if not success:
            raise RuntimeError("Checkpoint could not be recalled")
    finally:
        c.close()
        (folder / "events.json").write_text(json.dumps(log, indent=2), encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-live", action="store_true", required=True)
    p.add_argument("--output", required=True, type=Path)
    run(p.parse_args().output)
