"""Opt-in live cold resume probe. Creates and archives only its own isolated Codex thread."""

import argparse
import json
from pathlib import Path
import secrets
from native_probe import Client, tag


def run(root):
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    log = []
    marker = "COLD-" + secrets.token_hex(7)
    c = Client(root, log)
    thread = None
    try:
        response = c.request(
            "thread/start",
            {"cwd": str(root), "sandbox": "read-only", "ephemeral": False, "approvalPolicy": "on-request"},
        )
        thread = c.tid = response["thread"]["id"]
        c.note("created-new-test-thread", thread=tag(thread))
        answers = c.ask(
            "SWARM_IT 独立跨进程恢复测试。禁止使用工具或派工。请记下这次检查点标识并只原样回复 " + marker
        )
        c.note("checkpoint", exact=any(a.strip() == marker for a in answers))
        c.close()
        c = None
        replacement = Client(root, log)
        c = replacement
        c.note("second-app-server-started")
        resumed = c.request(
            "thread/resume",
            {
                "threadId": thread,
                "cwd": str(root),
                "excludeTurns": True,
                "sandbox": "read-only",
                "approvalPolicy": "on-request",
            },
        )
        if resumed["thread"]["id"] != thread:
            raise RuntimeError("Unexpected resumed thread")
        c.tid = thread
        c.note("resumed", thread=tag(thread))
        replies = c.ask("禁止使用工具或派工。请原样只回复上一次的检查点标识。")
        success = any(a.strip() == marker for a in replies)
        c.note("recall", exact=success)
        if not success:
            raise RuntimeError("Recall did not match the original checkpoint")
    finally:
        try:
            if c and thread:
                c.request("thread/archive", {"threadId": thread})
                c.note("test-thread-archived", thread=tag(thread))
        finally:
            if c:
                c.close()
            (root / "events.json").write_text(json.dumps(log, indent=2), encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-live", action="store_true", required=True)
    p.add_argument("--output", required=True, type=Path)
    run(p.parse_args().output)
