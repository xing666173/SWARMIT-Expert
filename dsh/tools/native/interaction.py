"""Real DSH plugin exercise: direct handoff, controlled correction, and isolation."""

from __future__ import annotations

import hashlib
import json
import re

from probe import call, require, send
from workflow import RUN, Workflow, main, setup, swarm


def prepare(work):
    setup(work)
    plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    plan["goal"] = "Compute the sum, count and maximum of signed inventory movements."
    plan["planner"] = "Exchange the signed sum with the counter. Compete independently on maximum."
    plan["requirements"] = [
        {"id": "R1", "text": "Sum and count", "acceptance": "Sign off a verified sum and row count."},
        {"id": "R2", "text": "Maximum", "acceptance": "Return the largest value in all rows."},
    ]
    plan["tasks"] = [
        {
            "id": task,
            "title": title,
            "requirements": [req],
            "depends": [],
            "acceptance": f"Write the exact {title.lower()} to total.txt.",
            "variants": [
                {
                    "id": label,
                    "tool": method,
                    "reason": "Independent arithmetic check.",
                    "checks": ["Read all signed values", "Verify output"],
                }
                for label, method in methods
            ],
        }
        for task, title, req, methods in [
            ("P01", "Sum", "R1", [("A", "sum")]),
            ("P02", "Count", "R1", [("A", "len")]),
            ("P03", "Maximum", "R2", [("A", "max"), ("B", "sorted")]),
        ]
    ]
    (work / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")


def expect(t, sender, message):
    for _ in range(4):
        if t.received(sender, message):
            return t
        t = yield call("wait_agent", timeout_ms=15000)
    require(t.received(sender, message), f"No {message} from {sender}")
    return t


def read_value(text):
    match = re.search(r"(?m)^1: (-?\d+)$", text)
    require(match is not None, "Expected a signed row")
    return int(match[1])


class Interaction(Workflow):
    expected_messages = 13

    def expected_error(self, turn, block):
        if turn.agent == "c" and turn.last == "send_message" and turn.calls.count("send_message") == 2:
            self.summary["blocked"] = block["content"][0]["text"][:200]
            return "没有有效的协作关系" in self.summary["blocked"]
        return False

    def worker(self, name):
        order = self.orders[name]
        key = order["key"]
        path = self.file(order)
        rows = yield from self.begin(name)
        t = yield swarm("contacts")
        contacts = json.loads(t.latest)["contacts"]
        if name in "ab":
            require(len(contacts) == 1 and "path" in contacts[0], f"Missing contact {contacts}")
            peer = contacts[0]
            self.summary.setdefault("contacts", {})[name] = peer["path"]
        else:
            require(not contacts, "Competitor should not see contacts")
        if name == "a":
            result = sum(rows)
            yield call("write", file_path=str(path), content=str(result))
            yield swarm("read", key, "--delta")
            yield swarm("send", key, peer["key"], "Verify sum", "--kind", "handoff", "--file", "total.txt")
            t = yield send(peer["path"], "CHECK_SUM")
            yield from expect(t, peer["path"], "SUM_CONFIRMED")
            self.summary["peer_ack"] = True
        elif name == "b":
            yield from expect(t, peer["path"], "CHECK_SUM")
            yield swarm("read", key, "--delta")
            t = yield swarm("inbox")
            (msg,) = json.loads(t.latest)["messages"]
            (item,) = msg["files"]
            require(msg["sender"] == peer["key"] and msg["kind"] == "handoff", "Wrong sender")
            directory = self.base / "work" / ".swarm-it" / "runs" / RUN
            incoming = (directory / msg["directory"] / item["path"]).resolve()
            require(incoming.is_relative_to(directory), "Outside handoff area")
            t = yield call("read", file_path=str(incoming))
            value = read_value(t.latest)
            require(value == sum(rows), "Wrong handed-off sum")
            sha = hashlib.sha256(str(value).encode()).hexdigest()
            require(sha == item["sha256"], "Incorrect handoff fingerprint")
            yield swarm("receipt", msg["id"], "--accept", "Matches all rows.", "--sha256", sha)
            self.summary["handoff"] = {"id": msg["id"], "sha256": sha}
            yield send(peer["path"], "SUM_CONFIRMED")
            result = len(rows)
        elif name == "c":
            t = yield send("d", "ISOLATION_TEST")
            require("blocked" in self.summary, "Peer traffic between competitors was not denied")
            # A controlled bug omits the second input row.
            yield call("write", file_path=str(path), content=str(max(rows[:1] + rows[2:])))
            yield swarm(
                "report",
                key,
                "--current",
                "First scan",
                "--next",
                "Review",
                "--done",
                1,
                "--file",
                "total.txt",
            )
            t = yield send("lead", "PLEASE_REVIEW")
            yield from expect(t, "lead", "RECHECK_ALL_ROWS")
            yield swarm("read", key, "--delta")
            t = yield swarm("inbox")
            (correction,) = json.loads(t.latest)["corrections"]
            yield swarm(
                "report",
                key,
                "--current",
                "Reviewing missed row",
                "--next",
                "Rescan",
                "--ack-id",
                correction["id"],
                "--ack",
                "I will include row two.",
            )
            result = max(rows)
        else:
            t = yield from expect(t, "lead", "COMPLETE")
            require(not t.received("c", "ISOLATION_TEST"), "Competitor received probe")
            result = sorted(rows)[-1]
        if name != "a":
            yield call("write", file_path=str(path), content=str(result))
        yield swarm("read", key, "--delta")
        yield swarm(
            "report",
            key,
            "--current",
            "Verified all rows",
            "--next",
            "Submit",
            "--done",
            2,
            "--file",
            "total.txt",
        )
        yield swarm("read", key, "--delta")
        yield swarm("submit", key, "--file", "total.txt", "--evidence", f"Seven rows verified, {result}")
        return f"SUBMITTED {name}"

    def lead(self):
        t = yield from self.dispatch()
        yield from expect(t, "c", "PLEASE_REVIEW")
        t = yield call("read", file_path=str(self.file(self.orders["c"])))
        require(read_value(t.latest) == 25, "Controlled issue not observed")
        self.summary["before_correction"] = 25
        yield swarm(
            "correct",
            self.orders["c"]["key"],
            "--instruction",
            "R2 requires all rows. Include row two, preserve the file name, and retest.",
        )
        yield send("c", "RECHECK_ALL_ROWS")
        t = yield send("d", "COMPLETE")
        expected = {"a": 46, "b": 7, "c": 32, "d": 32}
        while not all(f"SUBMITTED {name}" in t.inbox for name in self.orders):
            require(not self.errors and t.calls.count("wait_agent") < 15, "Submission timeout")
            t = yield call("wait_agent", timeout_ms=20000)
        for name, order in self.orders.items():
            t = yield call("read", file_path=str(self.file(order)))
            result = read_value(t.latest)
            require(result == expected[name], f"{name} failed independent review")
            self.summary["totals"][name] = result
            yield swarm(
                "review",
                order["key"],
                "pass",
                "--evidence",
                f"All rows rechecked against separate inventory oracle. Expected {result}.",
            )
        t = yield swarm("inbox", "--all")
        history = json.loads(t.latest)
        (fix,) = history["corrections"]
        require(fix["ack"] and fix["retest"], "Missing correction acknowledgment or retest")
        self.summary["correction"] = {k: fix[k] for k in ("id", "ack", "retest")}
        for name in "abc":
            yield swarm(
                "select",
                self.orders[name]["key"],
                "--reason",
                "Correct result, linear scan preferred for maximum.",
            )
        t = yield swarm("integrate")
        directory = self.base / "work" / ".swarm-it" / "runs" / RUN
        release = (directory / json.loads(t.latest)["directory"]).resolve()
        require(release.is_relative_to(directory), "Invalid release")
        for task, value in (("P01", 46), ("P02", 7), ("P03", 32)):
            t = yield call("read", file_path=str(release / task / "total.txt"))
            require(read_value(t.latest) == value, f"Incorrect {task} release")
        yield swarm("accept", "R1", "--evidence", "Release totals equal 46 and 7.")
        yield swarm("accept", "R2", "--evidence", "Rechecked maximum is 32 in row two.")
        return (yield from self.finish("All three release files verified."))


if __name__ == "__main__":
    raise SystemExit(main(Interaction, prepare))
