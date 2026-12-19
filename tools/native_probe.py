"""Opt-in, billable Codex App Server probes. Output is a reduced event trace.

Uses the current login with ordinary client policy. Never grants approvals, copies
credentials, trusts hooks or sends a shell command on behalf of the client.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import queue
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def tag(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:12]


class Client:
    def __init__(self, root, log):
        self.root = root
        self.log = log
        self.q = queue.Queue()
        self.n = 0
        self.tid = None
        candidate = shutil.which("codex")
        if not candidate:
            raise RuntimeError("Codex CLI not found")
        program = Path(candidate).resolve(strict=True)
        if program.is_relative_to(self.root) or (os.name == "nt" and program.suffix.lower() != ".exe"):
            raise RuntimeError("Use an installed Codex binary outside the test directory")
        self.proc = subprocess.Popen(
            [str(program), "app-server", "--stdio"],
            cwd=root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(target=self.receive, daemon=True).start()
        try:
            self.request(
                "initialize",
                {
                    "clientInfo": {"name": "swarm_it_probe", "version": "0.1.0"},
                    "capabilities": {"experimentalApi": False},
                },
            )
            self.send({"method": "initialized", "params": {}})
        except BaseException:
            self.close()
            raise

    def receive(self):
        try:
            for line in self.proc.stdout:
                self.q.put(json.loads(line))
        finally:
            self.q.put(None)

    def send(self, data):
        self.proc.stdin.write(json.dumps(data) + "\n")
        self.proc.stdin.flush()

    def note(self, name, **kw):
        self.log.append({"at": now(), "name": name, **kw})

    def read(self, until):
        if time.monotonic() >= until:
            raise TimeoutError("protocol timeout")
        obj = self.q.get(timeout=max(0.01, until - time.monotonic()))
        if obj is None:
            raise RuntimeError("server disconnected")
        name, p = obj.get("method"), obj.get("params", {})
        if name and "id" in obj:
            self.send({"id": obj["id"], "error": {"code": -32601, "message": "Unsupported by probe"}})
            self.note("request-declined", method=name)
        elif name == "hook/completed":
            run = p["run"]
            self.note(
                name,
                event=run["eventName"],
                status=run["status"],
                source=run.get("source"),
                outputs=[e["kind"] for e in run["entries"]],
            )
        elif name in ("item/started", "item/completed"):
            it = p["item"]
            rec = {"item": it["type"], "status": it.get("status"), "thread": tag(p.get("threadId"))}
            if it["type"] == "subAgentActivity":
                rec.update(activity=it["kind"], child=tag(it["agentThreadId"]))
            if it.get("tool") in (
                "spawnAgent",
                "sendMessage",
                "wait",
                "followupTask",
                "interruptAgent",
                "closeAgent",
                "resumeAgent",
                "sendInput",
                "listAgents",
            ):
                rec.update(
                    tool=it["tool"],
                    targets=[tag(s) for s in it.get("receiverThreadIds", [])],
                    states=[s["status"] for s in it.get("agentsStates", {}).values()],
                )
            if it.get("type") == "agentMessage":
                rec["chars"] = len(it.get("text", ""))
            self.note(name, **rec)
        elif name in ("turn/started", "turn/completed", "thread/compacted", "thread/started", "error"):
            self.note(
                name,
                thread=tag(p.get("threadId", p.get("thread", {}).get("id"))),
                status=p.get("turn", {}).get("status"),
                retry=p.get("willRetry"),
            )
        return obj

    def request(self, method, params, timeout=60):
        self.n += 1
        self.send({"id": self.n, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            r = self.read(deadline)
            if r.get("id") == self.n and "method" not in r:
                if "error" in r:
                    self.note("rpc-error", method=method, code=r["error"].get("code"))
                    raise RuntimeError(method + " " + str(r["error"]["message"])[:240])
                return r["result"]

    def start(self):
        r = self.request(
            "thread/start",
            {
                "cwd": str(self.root),
                "sandbox": "read-only",
                "ephemeral": True,
                "approvalPolicy": "on-request",
            },
        )
        self.tid = r["thread"]["id"]
        self.note("session", thread=tag(self.tid), model=r["model"])

    def wait(self, timeout=320):
        deadline = time.monotonic() + timeout
        messages = []
        while True:
            r = self.read(deadline)
            p = r.get("params", {})
            if p.get("threadId") != self.tid:
                continue
            if r.get("method") == "item/completed" and p["item"]["type"] == "agentMessage":
                messages.append(p["item"]["text"])
            if r.get("method") == "turn/completed":
                if p["turn"]["status"] != "completed":
                    raise RuntimeError(
                        "turn "
                        + p["turn"]["status"]
                        + " "
                        + str((p["turn"].get("error") or {}).get("message", ""))[:240]
                    )
                return messages

    def ask(self, prompt, skill=None):
        inputs = [{"type": "text", "text": prompt, "text_elements": []}]
        if skill:
            inputs.append({"type": "skill", "name": "swarm-it", "path": str(skill)})
        self.request("turn/start", {"threadId": self.tid, "input": inputs})
        return self.wait()

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        self.proc.stdout.close()


TASKS = {
    "compare": "Option A uses file locks to write four Markdown files. Option B uses SQLite transactions and rebuildable projections. Delegate one option each to two independent subagents in parallel to analyze when a crash could cause inconsistency. Summarize the trade-offs and recommend one runnable failure test.",
    "steer": "Delegate to one subagent an analysis of how SWARM_IT can prevent stale reports from affecting corrections and rework. Immediately after dispatch, while the agent is working, ask it to include late reports from earlier rounds of the same version. Wait for its acknowledgment and summarize.",
    "resume": "Ask a subagent how to cache unaffected branches when reassigning work in a task DAG. After receiving the answer, assign the same subagent a separate task to provide two minimal counterexamples. Combine the results into test cases.",
}


def run(name, lab):
    case = lab / name
    case.mkdir(parents=True, exist_ok=False)
    log = []
    c = None
    token = "CODE-" + secrets.token_hex(5)
    try:
        c = Client(case, log)
        c.start()
        answers = c.ask(
            TASKS[name]
            + " Use only this prompt. Do not read or write files, go online or use tools other than subagent tools. Subagents must not delegate further. "
            "Limit the entire reply to 240 characters. End it with this exact session verification token "
            + token
        )
        c.note("answer", has_marker=any(token in m for m in answers))
        (case / "answer.txt").write_text("\n".join(answers), encoding="utf-8")
        if name == "resume":
            c.request("thread/compact/start", {"threadId": c.tid})
            c.wait()
            replies = c.ask(
                "Do not use tools. Reply only with the verification token we agreed on earlier."
            )
            c.note("recall", has_marker=any(token in m for m in replies))
    except Exception as exc:
        log.append({"at": now(), "exception": type(exc).__name__})
        print(name, "failed", type(exc).__name__, str(exc)[:350], flush=True)
    finally:
        if c:
            c.close()
        (case / "events.json").write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(name, len(log), "events", flush=True)
    return not any("exception" in e for e in log)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-live", action="store_true", required=True, help="Use the signed-in Codex account")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--case", choices=[*TASKS, "all"], default="all")
    args = p.parse_args()
    jobs = list(TASKS) if args.case == "all" else [args.case]
    with concurrent.futures.ThreadPoolExecutor(len(jobs)) as pool:
        results = list(pool.map(lambda job: run(job, args.output.resolve()), jobs))
    raise SystemExit(0 if all(results) else 1)
