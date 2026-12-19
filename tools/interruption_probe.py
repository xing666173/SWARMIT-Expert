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
            "Offline interruption and recovery test. Do not use tools or delegate. Remember the checkpoint ID "
            + marker
            + ". Reply with that ID alone, exactly as given."
        )
        c.note("checkpoint", exact=any(r.strip() == marker for r in replies))
        turn = c.request(
            "turn/start",
            {
                "threadId": c.tid,
                "input": [
                    {
                        "type": "text",
                        "text": "Do not use tools or delegate. Suggest 14 tests for consistency across files, each at least 30 characters long.",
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
        after = c.ask(
            "Do not use tools. Ignore the interrupted work and reply only with the original checkpoint ID, exactly as given."
        )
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
