"""Install and exercise SWARMIT on real DSH, using a local scripted model only."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from loopback import launch
from probe import Turn, call, require, send, spawn

ROOT = Path(__file__).resolve().parents[2]
RUN = "lab"
FIXTURE = "Synthetic controller fixture only. No real user approval or host persistence inferred."


def swarm(*args):
    return call("swarm_it", args=[str(arg) for arg in args])


def install(base):
    work = base / "work"
    work.mkdir()
    command = [
        sys.executable,
        "-I",
        "-S",
        "-B",
        str(ROOT / "install_dsh.py"),
        "--home",
        str(base / "home" / ".dsh"),
        "--root",
        str(work),
    ]
    result = subprocess.run([*command, "--apply"], text=True, capture_output=True)
    require(result.returncode == 0, result.stderr)
    metadata = json.loads(result.stdout)
    require(metadata["applied"], "Installation failed")
    return Path(metadata["patch"])


def setup(work):
    plan = {
        "version": "V1",
        "goal": "Compare inventory totals for a synthetic local fixture.",
        "planner": "Four independent candidate sums checked against a separate oracle.",
        "requirements": [
            {
                "id": "R1",
                "text": "Compute the total in units.txt",
                "acceptance": "Write one decimal integer to total.txt, retaining negative entries.",
            }
        ],
        "tasks": [
            {
                "id": "P01",
                "title": "Total units",
                "requirements": ["R1"],
                "depends": [],
                "acceptance": "Match the oracle sum of all seven signed rows.",
                "variants": [
                    {
                        "id": label,
                        "tool": method,
                        "reason": "Independent arithmetic check.",
                        "checks": ["Read signed rows", "Write total"],
                    }
                    for label, method in zip("ABCD", ("sum", "reverse", "grouped", "running"), strict=True)
                ],
            }
        ],
    }
    (work / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    (work / "units.txt").write_text("25\n32\n-18\n7\n4\n-10\n6\n", encoding="utf-8")


class Workflow:
    expected_messages = 8

    def __init__(self, base):
        self.base = base
        self.actors = {}
        self.orders = {}
        self.errors = []
        self.summary = {
            "model": "scripted loopback SSE",
            "approval": FIXTURE,
            "host": "real DSH headless",
            "reads": {},
            "totals": {},
        }
        self.log = threading.Lock()

    def __call__(self, obj):
        name = "unknown"
        try:
            turn = Turn(obj)
            name = turn.agent
            if hasattr(self, "cleanup"):
                return "FAILED"
            if name not in self.actors:
                self.actors[name] = self.lead() if name == "lead" else self.worker(name)
                response = next(self.actors[name])
            else:
                for block in obj["messages"][-1]["content"]:
                    if (
                        block["type"] == "tool_result"
                        and block.get("is_error")
                        and not self.expected_error(turn, block)
                    ):
                        raise ValueError(f"{name} {turn.last} {block['content'][0]['text'][:240]}")
                response = self.actors[name].send(turn)
            if isinstance(response, list):
                require(all(k in turn.tools for k, _ in response), "Required tool missing")
                commands = [params["args"][0] if key == "swarm_it" else key for key, params in response]
                with self.log:
                    with (self.base / "run.log").open("a", encoding="utf8") as stream:
                        print(name, *commands, file=stream, flush=True)
            return response
        except StopIteration as end:
            return end.value
        except Exception as exc:
            self.errors.append(repr(exc))
            print("ABORT", repr(exc), flush=True)
            if name == "lead" and not hasattr(self, "cleanup"):
                self.cleanup = True
                return swarm("board", "stop")
            return "FAILED"

    def expected_error(self, turn, block):
        return False

    def begin(self, name):
        order = self.orders[name]
        key = order["key"]
        t = yield swarm("identify")
        identity = json.loads(t.latest)["subject"]
        t = yield send("lead", f"ID {name} {identity}")
        while not t.received("lead", "START"):
            require(t.calls.count("wait_agent") < 10, "missing lead registration")
            t = yield call("wait_agent", timeout_ms=60000)
        t = yield swarm("read", key, "--host-profile")
        docs = json.loads(t.latest)["documents"]
        require(len(docs) == 4, "missing documents")
        self.summary["reads"][name] = len(docs)
        t = yield call("read", file_path="units.txt")
        rows = [int(x) for x in re.findall(r"(?m)^\d+: (-?\d+)$", t.latest)]
        require(len(rows) == 7, "missing data")
        return rows

    def worker(self, name):
        order = self.orders[name]
        key = order["key"]
        rows = yield from self.begin(name)
        if name == "a":
            total = sum(rows)
        elif name == "b":
            total = sum(reversed(rows))
        elif name == "c":
            total = sum(rows[::2]) + sum(rows[1::2])
        else:
            total = 0
            for value in rows:
                total += value
        path = self.file(order)
        yield call("write", file_path=str(path), content=f"{total}\n")
        yield swarm("read", key, "--delta")
        yield swarm(
            "report",
            key,
            "--current",
            "Checked seven rows",
            "--next",
            "Submit",
            "--done",
            len(order["checks"]),
            "--file",
            "total.txt",
        )
        yield swarm("read", key, "--delta")
        yield swarm("submit", key, "--file", "total.txt", "--evidence", f"Seven rows, total {total}")
        return f"SUBMITTED {name}"

    def file(self, order):
        path = Path(order["directory"]).resolve() / "total.txt"
        require(path.is_relative_to(self.base / "work"), "Invalid output directory")
        return path

    def dispatch(self):
        t = yield swarm("--run", RUN, "init", "plan.json", "--capacity", 4)
        initial = json.loads(t.latest)
        self.directory = Path(initial["directory"])
        yield swarm("verify")
        t = yield swarm("status")
        if json.loads(t.latest)["phase"] == "paused":
            yield swarm("resume", "--evidence", "Verified fixture plan and ledger.")
        yield swarm("confirm", initial["fingerprint"], "--evidence", FIXTURE)
        yield swarm("persistent", "user", "--evidence", FIXTURE)
        yield swarm("board", "start")
        t = yield swarm("preflight")
        require(json.loads(t.latest)["ok"], "Preflight failed")
        t = yield swarm("reserve", "--slots", 4)
        orders = json.loads(t.latest)["dispatch"]
        require(len(orders) == 4, "Four reservations required")
        self.orders = dict(zip("abcd", sorted(orders, key=lambda o: o["key"]), strict=True))
        yield spawn(*self.orders)
        t = yield call("list_agents")
        self.summary["capacity"] = t.latest.splitlines()[0]
        require("running=4" in t.latest, "No four-agent overlap")
        ids = {}
        while len(ids) < 4:
            for text in t.inbox:
                if match := re.fullmatch(r"ID ([a-d]) ([a-f0-9]{16})", text):
                    if t.received(match[1], text):
                        ids[match[1]] = match[2]
            if len(ids) < 4:
                require(not self.errors and t.calls.count("wait_agent") < 12, "ID timeout")
                t = yield call("wait_agent", timeout_ms=30000)
        require(len(set(ids.values())) == 4, "Duplicate worker identity")
        self.summary["subjects"] = ids
        registration = ["start", self.orders["a"]["key"], "a", "--subject", ids["a"]]
        for name in "bcd":
            registration.extend(["--also", self.orders[name]["key"], name, ids[name]])
        yield swarm(*registration)
        t = yield [("send_message", {"agent": name, "message": "START"}) for name in self.orders]
        return t

    def lead(self):
        t = yield from self.dispatch()
        while not all(f"SUBMITTED {name}" in t.inbox for name in self.orders):
            require(not self.errors and t.calls.count("wait_agent") < 24, "Submission timeout")
            t = yield call("wait_agent", timeout_ms=30000)
        for name, order in self.orders.items():
            path = self.file(order)
            t = yield call("read", file_path=str(path))
            require(re.search(r"(?m)^1: 46$", t.latest), "Incorrect result")
            self.summary["totals"][name] = 46
            yield swarm(
                "review",
                order["key"],
                "pass",
                "--evidence",
                "Read submitted file. Oracle 25 + 32 - 18 + 7 + 4 - 10 + 6 = 46",
            )
        yield swarm(
            "select",
            self.orders["a"]["key"],
            "--reason",
            "All four outputs match. A uses the simplest summation.",
        )
        t = yield swarm("integrate")
        directory = json.loads(t.latest)["directory"]
        release = (self.directory / directory / "P01" / "total.txt").resolve()
        require(release.is_relative_to(self.base / "work"), "Invalid integration path")
        t = yield call("read", file_path=str(release))
        require(re.search(r"(?m)^1: 46$", t.latest), "Incorrect integration")
        self.summary["release_total"] = 46
        yield swarm("accept", "R1", "--evidence", "Four originals and integrated file checked against 46.")
        return (yield from self.finish("Verified one signed total for all seven rows."))

    def finish(self, evidence):
        yield swarm("deliver", "--evidence", evidence)
        t = yield swarm("status")
        status = json.loads(t.latest)
        self.summary["phase"] = status["phase"]
        self.summary["participation"] = status["participation"]
        require(
            status["phase"] == "delivered" and status["participation"]["reviewed"] == 4,
            "Incomplete delivery",
        )
        yield swarm("verify")
        yield swarm("board", "stop")
        return "PASS"


def main(driver=Workflow, prepare=setup):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, required=True)
    parser.add_argument("--lab", type=Path, required=True)
    args = parser.parse_args()
    args.lab.mkdir(exist_ok=True, parents=True)
    base = Path(tempfile.mkdtemp(prefix="workflow-", dir=args.lab.resolve()))
    print(base, flush=True)
    patch = install(base)
    prepare(base / "work")
    workflow = driver(base)
    start = time.monotonic()
    result = launch(base, args.launcher, workflow, "ROLE_lead\n" + FIXTURE, patches=[patch], timeout=960)
    (base / "root.jsonl").write_text(result.stdout, encoding="utf-8")
    (base / "stderr.log").write_text(result.stderr, encoding="utf-8")
    lines = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    final = next((line for line in lines if line.get("type") == "final"), {})
    events = base / "work" / ".swarm-it" / "dsh.sqlite3"
    counts = []
    if events.is_file():
        with sqlite3.connect(events.as_uri() + "?mode=ro", uri=True) as db:
            counts = db.execute(
                """SELECT kind, status, count(*) FROM native WHERE kind in ('message','start','stop')
                   GROUP BY kind, status ORDER BY kind, status"""
            ).fetchall()
        workflow.summary["events"] = [
            {"kind": kind, "status": status, "count": count} for kind, status, count in counts
        ]
    observed = {(kind, status): count for kind, status, count in counts}
    expected = [
        ("message", "sent", workflow.expected_messages),
        ("message", "received", workflow.expected_messages),
        ("start", None, 5),
        ("stop", "completed", 5),
    ]
    for kind, status, count in expected:
        if observed.get((kind, status)) != count:
            workflow.errors.append(f"Expected {count} {kind}/{status} events")
    report = {
        **workflow.summary,
        "session": final.get("sessionId"),
        "elapsed_seconds": round(time.monotonic() - start, 1),
        "errors": workflow.errors,
        "passed": (result.returncode == 0 and not workflow.errors and final.get("text") == "PASS"),
    }
    print(json.dumps(report, ensure_ascii=False), flush=True)
    (base / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
