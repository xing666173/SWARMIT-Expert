"""Exercise actual DSH agents and inboxes with a scripted, local-only model."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import threading
import time
from pathlib import Path

from loopback import launch


def call(name, **arguments):
    return [(name, arguments)]


def wait():
    return call("wait_agent", timeout_ms=10000)


def spawn(*names):
    return [
        ("subagent", {"name": name, "description": f"Probe {name}", "prompt": f"ROLE_{name}"})
        for name in names
    ]


def send(agent, message):
    return call("send_message", agent=agent, message=message)


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Turn:
    """Only inspect tool results and inboxes supplied by the real host."""

    def __init__(self, request):
        messages = request["messages"]
        self.agent = re.search(r"ROLE_([a-z0-9-]+)", str(messages[0]))[1]
        self.calls = []
        self.inbox = []
        self.results = []
        self.tools = {item["name"] for item in request.get("tools", [])}
        for message in messages:
            for block in message["content"]:
                if block["type"] == "tool_use":
                    self.calls.append(block["name"])
                if block["type"] == "tool_result":
                    self.results.append(block["content"][0]["text"])
                if message["role"] == "user" and block["type"] == "text":
                    self.inbox.append(block["text"])
        self.latest = self.results[-1] if self.results else ""
        self.last = self.calls[-1] if self.calls else ""

    def received(self, sender, payload):
        return any(
            left.strip() == f"Agent {sender} sent a message:" and right == payload
            for left, right in zip(self.inbox, self.inbox[1:], strict=False)
        )


class Probe:
    def __init__(self):
        self.checks = {}
        self.errors = []
        self.lock = threading.Lock()
        self.gate = threading.Event()

    def __call__(self, request):
        try:
            turn = Turn(request)
            require(len(turn.calls) < 30 and turn.calls.count("wait_agent") < 12, f"{turn.agent} timed out")
            reply = self.respond(turn)
            if isinstance(reply, list):
                require(all(n in turn.tools for n, _ in reply), f"Missing tool in {reply}")
            return reply
        except Exception as exc:
            self.errors.append(str(exc))
            self.gate.set()
            return "PROBE_FAILED"


class Capacity(Probe):
    """Count eight independent shards through native file reads and completion notices."""

    names = [f"shard-{i}" for i in range(1, 9)]

    def prepare(self, work):
        self.present = set()
        self.ready = threading.Event()
        self.expected = {}
        for i, name in enumerate(self.names, 1):
            values = [i, -i, 3 * i + 2, 19 - i]
            (work / f"{name}.txt").write_text("".join(f"units={v}\n" for v in values), encoding="utf-8")
            self.expected[name] = sum(values)

    def respond(self, t):
        if t.agent != "lead":
            require(t.agent in self.names, f"unexpected child {t.agent}")
            if not t.calls:
                with self.lock:
                    self.present.add(t.agent)
                    if len(self.present) == 8:
                        self.ready.set()
                require(self.gate.wait(20), "child synchronization timed out")
                return call("read", file_path=f"{t.agent}.txt")
            values = re.findall(r"(?m)^\d+: units=(-?\d+)$", t.latest)
            require(t.last == "read" and len(values) == 4, f"{t.agent} read failed")
            return f"COUNT {t.agent} {sum(map(int, values))}"
        if not t.calls:
            self.checks["default_tools"] = sorted(
                t.tools & {"interrupt_agent", "team_task_create", "list_agents", "send_message"}
            )
            return spawn(*self.names)
        if len(t.calls) == 8:
            require(self.ready.wait(20), "eight overlapping child requests not observed")
            return call("list_agents")
        if t.last == "list_agents":
            require("running=8, limit=8" in t.latest, t.latest)
            require(all(f"{name} [running]" in t.latest for name in self.names), t.latest)
            self.checks["host_snapshot"] = t.latest.splitlines()[0]
            return spawn("extra")
        if t.last == "subagent":
            require("subagent limit reached" in t.latest, t.latest)
            self.checks["overflow"] = t.latest
            self.gate.set()
        counts = {
            match[1]: int(match[2])
            for text in t.inbox
            if (match := re.fullmatch(r"COUNT (shard-\d+) (\d+)", text))
        }
        if len(counts) < 8:
            return wait()
        require(counts == self.expected, "incorrect shard values")
        self.checks["child_totals"] = dict(sorted(counts.items()))
        self.checks["total"] = sum(counts.values())
        return "PASS"


class Messaging(Probe):
    """Require explicit body delivery at each destination, including an idle child."""

    def respond(self, t):
        if t.agent == "lead":
            if not t.calls:
                return spawn("alpha", "beta")
            if t.last == "subagent":
                self.gate.set()
            if not t.received("alpha", "CHECK_SCHEMA"):
                return wait()
            self.checks["alpha_to_lead"] = "CHECK_SCHEMA"
            if "send_message" not in t.calls:
                return send("alpha", "USE_V2")
            if "UPDATED" not in t.inbox or "PEER_DONE" not in t.inbox:
                return wait()
            if t.calls.count("send_message") == 1:
                return send("alpha", "VERIFY_AGAIN")
            if "VERIFIED_V2" not in t.inbox:
                return wait()
            require(any('{"timedOut":false}' in r for r in t.results), "no inbox wakeup")
            self.checks["lead_wait_woke"] = True
            return "PASS"
        if t.agent == "beta":
            if not t.received("alpha", "SCHEMA?"):
                return wait()
            self.checks["alpha_to_beta"] = "SCHEMA?"
            if "send_message" not in t.calls:
                return send("alpha", "SCHEMA_V2")
            return "PEER_DONE"
        require(t.agent == "alpha", t.agent)
        if not t.calls:
            require(self.gate.wait(20), "spawn timeout")
            return call("list_agents")
        if t.last == "list_agents":
            peer = re.search(r"(?m)^(\S+) \[running\] — Probe beta$", t.latest)
            require(peer is not None, t.latest)
            self.checks["discovered_peer"] = peer[1]
            return send(peer[1], "SCHEMA?")
        if not t.received("beta", "SCHEMA_V2"):
            return wait()
        self.checks["beta_to_alpha"] = "SCHEMA_V2"
        if t.calls.count("send_message") == 1:
            return send("lead", "CHECK_SCHEMA")
        if not t.received("lead", "USE_V2"):
            return wait()
        self.checks["lead_to_alpha"] = "USE_V2"
        if t.received("lead", "VERIFY_AGAIN"):
            self.checks["idle_wakeup_with_history"] = True
            return "VERIFIED_V2"
        return "UPDATED"


class Team(Probe):
    """Use Agent Teams revisions and interrupt an active native child."""

    def respond(self, t):
        if t.agent == "lead":
            if not t.calls:
                return call("team_task_create", subject="Inventory", description="Count files")
            if t.last == "team_task_create":
                created = json.loads(t.latest)
                require(created["revision"] == 1 and created["status"] == "pending", t.latest)
                self.task = created["id"]
                return spawn("owner", "waiting")
            if t.last == "subagent":
                require(self.gate.wait(20), "child never activated")
                return call("interrupt_agent", agent="waiting")
            if t.last == "interrupt_agent":
                require("interrupt requested for agent waiting" in t.latest, t.latest)
            if not any("Background subagent waiting was stopped" in text for text in t.inbox):
                return wait()
            self.checks["stopped_notice"] = True
            if "TEAM_DONE" not in t.inbox:
                return wait()
            if t.last != "team_task_get":
                return call("team_task_get", task_id=self.task)
            completed = json.loads(t.latest)
            require(
                completed["status"] == "completed"
                and completed["owner"] == "owner"
                and completed["revision"] == 3,
                t.latest,
            )
            self.checks["task"] = completed
            return "PASS"
        if t.agent == "waiting":
            self.gate.set()
            return wait()
        require(t.agent == "owner", t.agent)
        if not t.calls:
            return call("team_task_list", ready=True)
        if t.last == "team_task_list":
            task = json.loads(t.latest)["tasks"][0]
            require(task["subject"] == "Inventory" and task["id"] == self.task, t.latest)
            return call(
                "team_task_update", task_id=task["id"], expected_revision=task["revision"], action="claim"
            )
        if t.calls.count("team_task_update") == 1:
            claimed = json.loads(t.latest)
            require(claimed["status"] == "in_progress" and claimed["revision"] == 2, t.latest)
            return call("team_task_update", task_id=self.task, expected_revision=1, action="complete")
        if t.calls.count("team_task_update") == 2:
            require("Error" in t.latest and "revision" in t.latest.lower(), t.latest)
            self.checks["stale_revision_rejected"] = t.latest
            return call("team_task_update", task_id=self.task, expected_revision=2, action="complete")
        require(json.loads(t.latest)["status"] == "completed", t.latest)
        return "TEAM_DONE"


TEAM_PATCH = """- id: agent-team
  config:
    defaultEnabled: true
- id: tool-subagent-control
  config:
    interrupt: true
"""


def run_case(path, launcher, case):
    work = path / "work"
    work.mkdir(parents=True)
    patches = []
    probe = case()
    if case is Capacity:
        probe.prepare(work)
    if case is Team:
        patch = path / "team.yml"
        patch.write_text(TEAM_PATCH, encoding="utf-8")
        patches.append(patch)
    start = time.monotonic()
    result = launch(path, launcher, probe, "ROLE_lead", patches=patches)
    seconds = round(time.monotonic() - start, 2)
    (path / "root.jsonl").write_text(result.stdout, encoding="utf-8")
    (path / "stderr.log").write_text(result.stderr, encoding="utf-8")
    lines = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    final = next((line for line in lines if line.get("type") == "final"), {})
    return {
        "session": final.get("sessionId"),
        "elapsed_seconds": seconds,
        "checks": probe.checks,
        "errors": probe.errors,
        "passed": (
            result.returncode == 0
            and not probe.errors
            and final.get("text") == "PASS"
            and final.get("reason", {}).get("kind") == "completed"
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, required=True, help="Path to trusted DSH CLI")
    parser.add_argument("--lab", type=Path, required=True, help="Parent for fresh isolated runs")
    args = parser.parse_args()
    args.lab.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="native-", dir=args.lab.resolve()))
    print(base, flush=True)
    report = {"host": "DSH headless", "model": "scripted loopback SSE", "cases": {}}
    for case in (Capacity, Messaging, Team):
        result = run_case(base / case.__name__, args.launcher, case)
        report["cases"][case.__name__] = result
        print(case.__name__, json.dumps(result, ensure_ascii=False), flush=True)
        (base / "summary.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0 if all(result["passed"] for result in report["cases"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
