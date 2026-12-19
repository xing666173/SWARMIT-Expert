"""Real SQLite transactions and evaluator processes, with simulated Codex callbacks."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_runtime
from test_rc3_floor import competing
from swarm_it import budget, model
from swarm_it.common import SwarmError
from swarm_it.store import Store, principal


RULE = dict(limit=3, final_reserve=1, evaluator="judge.py")
JUDGE = """import sys
from pathlib import Path
path, tag, stage = sys.argv[1:]
with open("counter", "a") as f:
    f.write(f"{tag} {stage}\\n")
print(Path(path).read_text("utf8"))
sys.exit(3 if tag == "fail" else 0)
"""


class SplitBudget(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.floor_fixture.stop()
        self.root = self.flow.project
        self.call = self.flow.run_cmd
        self.counter = self.root / "counter"
        (self.root / "judge.py").write_text(JUDGE, encoding="utf8")

    def prepare(self, rule=RULE):
        self.plan = dict(competing(8), version="vsplit", budget=rule)
        self.flow.init = self.revise(self.plan)
        self.call("capacity", 8, "--evidence", "fixture")
        self.flow.ready()
        self.orders = self.flow.dispatch(8)
        self.assertEqual(len(self.orders), 8)
        self.keys = [order["key"] for order in self.orders]
        for order in self.orders:
            self.flow.finish(order)

    def revise(self, plan):
        path = self.root / "plan.json"
        path.write_text(json.dumps(plan), encoding="utf8")
        return self.call("revise", path, "--reason", "fixture")

    def run_trial(self, tag, stage, index=0):
        return self.call(
            "trial",
            self.keys[index],
            "--file",
            "a.txt",
            "--tag",
            tag,
            "--execute",
            "judge.py",
            "--arg",
            "{file}",
            "--arg",
            "{tag}",
            "--arg",
            "{stage}",
            *(["--stage", stage] if stage else []),
        )

    def test_reserve_contract_and_legacy_plan(self):
        for invalid in (0, -1, True, 1.0, "1", None, 3, 4):
            with self.subTest(reserve=invalid), self.assertRaisesRegex(SwarmError, "final_reserve"):
                model.intake("x", "goal", budget=dict(RULE, final_reserve=invalid))
        self.prepare(dict(limit=2, evaluator="judge.py"))
        with self.assertRaisesRegex(SwarmError, "未登记"):
            self.run_trial("invalid", "final")
        legacy = self.run_trial("first", None)["budget"]
        self.assertEqual(legacy, dict(limit=2, used=1, left=1, pending=None))
        with self.assertRaisesRegex(SwarmError, "相同文件"):
            self.run_trial("repeat", "explore")

    def test_final_requires_selection_and_can_retest_the_same_content(self):
        self.prepare()
        with self.assertRaisesRegex(SwarmError, "--stage"):
            self.run_trial("missing", None)
        with self.assertRaisesRegex(SwarmError, "选定"):
            self.run_trial("early", "final")
        self.assertFalse(self.counter.exists())
        for args in (["final"], ["{stage}", "final"], ["{tag}"]):
            with self.assertRaisesRegex(SwarmError, "禁止手填"):
                self.call(
                    "trial",
                    self.keys[0],
                    "--file",
                    "a.txt",
                    "--tag",
                    "swap",
                    "--execute",
                    "judge.py",
                    "--stage",
                    "explore",
                    "--arg",
                    "{file}",
                    *[x for arg in args for x in ("--arg", arg)],
                )
        self.assertFalse(self.counter.exists())
        start = self.run_trial("one", "explore")["budget"]
        self.assertEqual(start["explore"], dict(limit=2, used=1, left=1))
        self.assertEqual(start["final"], dict(limit=1, used=0, left=1))
        with self.assertRaisesRegex(SwarmError, "相同文件"):
            self.run_trial("repeat", "explore")
        self.call("select", self.keys[0], "--reason", "compared all eight")
        with self.assertRaisesRegex(SwarmError, "编号"):
            self.run_trial("ONE", "final")
        with self.assertRaisesRegex(SwarmError, "过期"):
            self.run_trial("rejected", "final", 1)
        end = self.run_trial("two", "final")["budget"]
        self.assertEqual(end["final"], dict(limit=1, used=1, left=0))
        self.assertEqual(end["explore"], start["explore"])
        with self.assertRaisesRegex(SwarmError, "final.*为零"):
            self.run_trial("over", "final")
        tickets = self.call("status")["trials"]
        self.assertEqual([t["stage"] for t in tickets], ["explore", "final"])
        self.assertEqual(tickets[0]["sha256"], tickets[1]["sha256"])
        self.assertEqual(self.counter.read_text().splitlines(), ["one explore", "two final"])

    def test_failed_and_interrupted_trials_remain_charged_across_revisions(self):
        self.prepare()
        self.assertFalse(self.run_trial("fail", "explore")["ok"])
        with self.assertRaisesRegex(SwarmError, "相同文件"):
            self.run_trial("retry", "explore")
        self.call("select", self.keys[1], "--reason", "best reviewed candidate")
        with (
            patch.object(budget.subprocess, "run", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            self.run_trial("paused", "final", 1)
        view = self.call("pulse")["budget"]
        self.assertEqual((view["pending"], view["final"]["left"]), ("paused", 0))
        with self.assertRaisesRegex(SwarmError, "未结"):
            self.run_trial("retry", "final", 1)
        revised = dict(self.plan, version="vnext")
        with self.assertRaisesRegex(SwarmError, "未结"):
            self.revise(revised)
        self.call("settle", "paused", "--evidence", "checked external log")
        with self.assertRaisesRegex(SwarmError, "未结"):
            self.call("settle", "paused", "--evidence", "second time")
        with self.assertRaisesRegex(SwarmError, "沿用"):
            self.revise(dict(revised, budget=dict(RULE, final_reserve=2)))
        carry = self.revise(revised)["budget"]
        self.assertEqual(carry["used"], 2)
        self.assertEqual(carry["final"], view["final"])
        self.assertEqual(carry["explore"], view["explore"])
        self.assertEqual(self.counter.read_text().splitlines(), ["fail explore"])

    def test_stale_selected_output_or_rework_cannot_consume_reserve(self):
        self.prepare()
        self.call("select", self.keys[0], "--reason", "passed")
        (Path(self.orders[0]["directory"]) / "a.txt").write_text("changed", encoding="utf8")
        with self.assertRaisesRegex(SwarmError, "产物已变化"):
            self.run_trial("changed", "final")
        self.call("rework", self.plan["tasks"][0]["id"], "--reason", "changed output")
        with self.assertRaisesRegex(SwarmError, "过期"):
            self.run_trial("invalidated", "final")
        self.assertEqual(self.call("pulse")["budget"]["used"], 0)
        self.assertFalse(self.counter.exists())

    def test_independent_sqlite_writers_cannot_charge_the_final_reserve(self):
        self.prepare()
        barrier = Barrier(len(self.keys))

        def charge(key):
            store = Store(self.root)
            args = SimpleNamespace(
                key=key,
                file="a.txt",
                tag=key,
                stage="explore",
                execute="judge.py",
                arg=["{file}", "{stage}"],
            )
            barrier.wait(timeout=10)
            try:
                # Exercise the SQLite limit directly, without relying on the CLI's process lock.
                with store.edit("alpha", owner=principal(self.flow.actor)) as (s, *_):
                    budget.claim(s, self.root, self.flow.home, args)
                    budget.settle(s, key, "concurrent accounting fixture")
                return True
            except SwarmError as exc:
                self.assertIn("explore 阶段剩余额度为零", str(exc))
                return False

        with ThreadPoolExecutor(max_workers=len(self.keys)) as pool:
            self.assertEqual(sum(pool.map(charge, self.keys)), 2)
        view = self.call("pulse")["budget"]
        self.assertEqual(view["explore"], dict(limit=2, used=2, left=0))
        self.assertEqual(view["final"], dict(limit=1, used=0, left=1))
        self.assertEqual(len(self.call("status")["trials"]), 2)
        self.call("select", self.keys[0], "--reason", "independent review")
        self.assertEqual(self.run_trial("last", "final")["budget"]["left"], 0)
        self.assertEqual(self.counter.read_text().splitlines(), ["last final"])
