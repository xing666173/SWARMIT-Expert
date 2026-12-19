"""Isolated CLI/SQLite tests. Host callbacks are fixtures, the evaluator is a real subprocess."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_runtime
from test_rc3_floor import competing
from swarm_it import budget, model
from swarm_it.common import SwarmError

RULE = dict(limit=2, evaluator="judge.py")
SCRIPT = """import sys
from pathlib import Path
with open("counter", "a") as f:
    f.write(sys.argv[2]+"\\n")
print(Path(sys.argv[1]).read_text("utf8"))
sys.exit(3 if sys.argv[2]=="fail" else 0)
"""


class BudgetTest(unittest.TestCase):
    def trial(self, index=0, tag="one"):
        return self.call(
            "trial",
            self.keys[index],
            "--tag",
            tag,
            "--file",
            "out",
            "--execute",
            "judge.py",
            "--arg",
            "{file}",
            "--arg",
            "{tag}",
        )

    def test_limits(self):
        for bad in [False, -1, 1.2, 0, "2"]:
            with self.subTest(bad=bad), self.assertRaises(SwarmError):
                model.intake("b", "forecast", budget=dict(RULE, limit=bad))
        for path in ["../judge.py", "C:/judge.py", "foo.sh", "/judge.py", "trial.py "]:
            with self.subTest(path=path), self.assertRaises(SwarmError):
                model.validate(dict(self.p, budget=dict(RULE, evaluator=path)))

    def test_gate_replay_and_cap(self):
        self.ready()
        hit = self.trial()
        self.assertEqual(hit["stdout"], self.keys[0])
        self.assertEqual(hit["budget"]["left"], 1)
        with self.assertRaisesRegex(SwarmError, "相同文件"):
            self.trial(tag="another")
        with self.assertRaisesRegex(SwarmError, "编号"):
            self.trial(1, "ONE")
        fail = self.trial(1, "fail")
        self.assertFalse(fail["ok"])
        self.assertEqual(fail["budget"]["left"], 0)
        with self.assertRaisesRegex(SwarmError, "剩余实验"):
            self.trial(2, "third")
        self.assertEqual(self.counter.read_text().splitlines(), ["one", "fail"])
        self.assertEqual(len(self.call("status")["trials"]), 2)

    def test_unsettled_survives_restart(self):
        self.ready()
        with patch.object(budget.subprocess, "run", side_effect=OSError("fixture crash")):
            with self.assertRaises(OSError):
                self.trial()
        self.assertEqual(self.call("pulse")["budget"]["pending"], "one")
        with self.assertRaisesRegex(SwarmError, "未结"):
            self.trial(1, "after")
        with self.assertRaises(SwarmError):
            self.call("settle", "other", "--evidence", "checked")
        self.call("settle", "one", "--evidence", "indeterminate")
        hit = self.trial(1, "after")
        self.assertEqual(hit["budget"]["left"], 0)
        self.assertEqual(self.counter.read_text().splitlines(), ["after"])

    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.floor_fixture.stop()
        self.call = self.flow.run_cmd
        self.root = self.flow.project
        self.counter = self.root / "counter"
        self.script = self.root / "judge.py"
        self.script.write_text(SCRIPT, encoding="utf8")
        self.p = dict(competing(4), version="vbudget", budget=RULE)
        self.keys = [self.p["tasks"][0]["id"] + "-" + k + "-1" for k in "ABCD"]
        self.plan = self.root / "plan.json"
        self.plan.write_text(json.dumps(self.p), encoding="utf8")
        self.flow.init = self.call("revise", self.plan, "--reason", "fixture budget")
        self.call("capacity", 4, "--evidence", "fixture")

    def ready(self, n=4):
        self.flow.ready()
        self.orders = self.flow.dispatch(4)
        self.keys = [o["key"] for o in self.orders]
        for order in self.orders[:n]:
            k = order["key"]
            (Path(order["directory"]) / "out").write_text(k, encoding="utf8")
            self.call(
                "report",
                k,
                "--done",
                len(order["checks"]),
                "--current",
                "forecast",
                "--next",
                "submit",
                as_child=k,
            )
            self.call("submit", k, "--file", "out", "--evidence", "forecast generated", as_child=k)
            self.flow.fire("SubagentStop", child=k)
            self.call("review", k, "pass", "--evidence", "reproduced")

    def test_before_release(self):
        for child in (None, "child"):
            result = self.flow.fire(
                "PreToolUse",
                child=child,
                tool_name="Bash",
                tool_input={"command": "python judge.py public data.csv"},
            )
            self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
        with self.assertRaises(SwarmError):
            self.trial()
        self.ready(3)
        with self.assertRaisesRegex(SwarmError, "4 名"):
            self.trial()
        self.assertFalse(self.counter.exists())
        self.assertNotIn("trials", self.call("status"))

    def test_pulse_main_only(self):
        self.ready(0)
        data = self.call("pulse")
        self.assertTrue(data["reset"])
        delta = self.call("pulse", "--since", data["cursor"])
        self.assertFalse(delta["changed"])
        self.assertEqual(delta["budget"]["left"], 2)
        with self.assertRaises(SwarmError):
            self.call("pulse", as_child=self.keys[0])

    def test_entry_and_candidate_changes(self):
        self.ready()
        self.script.write_text("raise SystemExit()", encoding="utf8")
        with self.assertRaisesRegex(SwarmError, "入口"):
            self.trial()
        self.script.write_text(SCRIPT, encoding="utf8")
        (Path(self.orders[0]["directory"]) / "out").write_text("altered", encoding="utf8")
        with self.assertRaises(SwarmError):
            self.trial()
        self.assertFalse(self.counter.exists())

    def test_revision_pause_and_trust(self):
        self.ready()
        self.trial()
        self.flow.registration["ok"] = False
        with self.assertRaises(SwarmError):
            self.trial(1, "two")
        self.assertEqual(self.call("status")["phase"], "paused")
        self.flow.registration["ok"] = True
        with self.assertRaises(SwarmError):
            self.trial(1, "two")
        self.plan.write_text(json.dumps(dict(self.p, version="v3", budget=dict(RULE, limit=99))))
        with self.assertRaisesRegex(SwarmError, "沿用"):
            self.call("revise", self.plan, "--reason", "increase")
        self.plan.write_text(json.dumps(dict(self.p, version="v3")))
        revised = self.call("revise", self.plan, "--reason", "new plan")
        self.assertEqual(revised["budget"]["left"], 1)
        self.assertEqual(self.counter.read_text().splitlines(), ["one"])

    def test_reject_direct_when_projection_is_broken(self):
        (self.flow.home / "progress.md").write_text("unexpected", encoding="utf8")
        response = self.flow.fire(
            "PreToolUse", tool_name="Bash", tool_input={"command": "uv run --project . python judge.py"}
        )
        self.assertEqual(response["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse(self.counter.exists())

    def test_settle_cannot_race_live_evaluator(self):
        import subprocess
        import sys

        self.ready()
        original = budget.launch

        def launch(*args):
            script = self.flow.plan.parents[1] / "scripts/swarm.py"
            import os

            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    str(script),
                    "--root",
                    str(self.root),
                    "--run",
                    "alpha",
                    "settle",
                    "one",
                    "--evidence",
                    "too soon",
                ],
                capture_output=True,
                env=dict(os.environ, CODEX_THREAD_ID=self.flow.actor, CODEX_SESSION_ID=self.flow.actor),
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("实验运行中", result.stderr.decode("utf8"))
            return original(*args)

        with patch.object(budget, "launch", launch):
            self.assertTrue(self.trial()["ok"])

    def test_compaction_between_debit_and_launch_keeps_unsettled(self):
        self.ready()
        original = budget.launch

        def launch(*args):
            self.flow.fire("PreCompact", trigger="manual")
            return original(*args)

        with patch.object(budget, "launch", launch), self.assertRaises(SwarmError):
            self.trial()
        self.assertFalse(self.counter.exists())
        self.assertEqual(self.call("pulse")["budget"]["pending"], "one")
