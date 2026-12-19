"""Optional clarification records with real local CLI transactions, no host actions."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bootstrap
import swarm
from swarm_it import controller, model
from swarm_it.common import SwarmError
from swarm_it.records import plan_hash


class OptionalGrill(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "input.json"
        self.plan = json.loads(
            (bootstrap.SCRIPTS.parent / "assets/plan.eight.json").read_text(encoding="utf8")
        )
        del self.plan["clarifications"]
        self.parser = swarm.parser()

    def invoke(self, *args):
        parsed = self.parser.parse_args(["--root", str(self.root), "--run", "demo", *map(str, args)])
        with patch.dict(
            os.environ,
            CODEX_HOME=str(self.root / "isolated"),
            CODEX_THREAD_ID="test-main",
            CODEX_SESSION_ID="test-main",
        ):
            return controller.execute(parsed)

    def save(self):
        self.source.write_text(json.dumps(self.plan), encoding="utf8")

    def test_no_interview_or_interview_skill_required_before_draft(self):
        self.save()
        fp = plan_hash(self.plan)
        self.assertEqual(self.invoke("validate", self.source)["fingerprint"], fp)
        self.assertEqual(
            [
                r["name"]
                for r in self.invoke("discover", "schedule", "--phase", "plan", "--search-root", self.root)
            ],
            ["swarm-plan"],
        )
        self.invoke("intake", "--goal", self.plan["goal"])
        draft = self.invoke(
            "revise", self.source, "--reason", "Draw from requirements and acceptance criteria"
        )
        self.assertFalse(draft["confirmed"])
        self.assertEqual(draft["phase"], "draft")
        page = Path(draft["diagram"])
        self.assertNotIn("<h2>Clarifications</h2>", page.read_text(encoding="utf8"))
        self.assertIn("explicit user confirmation", page.read_text(encoding="utf8"))
        self.assertEqual(self.invoke("plans")[-1], self.plan)
        self.assertEqual(len(self.invoke("verify")["verified"]), 4)
        page.unlink()
        self.invoke("recover", "--preserve")
        self.assertIn(fp, page.read_text(encoding="utf8"))
        with self.assertRaises(SwarmError):
            self.invoke("confirm", fp, "--evidence", " ")
        result = self.invoke("confirm", fp, "--evidence", "synthetic approval for test")
        self.assertTrue(result["confirmed"])
        self.assertIn("persistent mode", page.read_text(encoding="utf8"))
        self.assertEqual(self.invoke("status")["gates"]["persistent"], "unknown")

    def test_empty_list_stays_empty_and_new_information_needs_a_new_confirmation(self):
        self.plan["clarifications"] = []
        self.save()
        draft = self.invoke("init", self.source, "--capacity", "3")
        page = Path(draft["diagram"])
        self.assertEqual(draft["fingerprint"], plan_hash(self.plan))
        self.assertEqual(self.invoke("plans")[-1], self.plan)
        self.assertNotIn("<h2>Clarifications</h2>", page.read_text(encoding="utf8"))
        self.invoke("confirm", draft["fingerprint"], "--evidence", "fixture v1")
        self.plan.update(version="V2", clarifications=["switch to UTC milliseconds <ms>"])
        self.save()
        revised = self.invoke("revise", self.source, "--reason", "User specified the unit")
        self.assertFalse(revised["confirmed"])
        self.assertIn("switch to UTC milliseconds &lt;ms&gt;", page.read_text(encoding="utf8"))
        self.assertIn(
            "switch to UTC milliseconds &lt;ms&gt;",
            (page.parent / "task_plan.md").read_text(encoding="utf8"),
        )
        with self.assertRaisesRegex(SwarmError, "SHA-256"):
            self.invoke("confirm", draft["fingerprint"], "--evidence", "stale")

    def test_if_present_still_requires_a_list_of_nonempty_strings(self):
        for invalid in (None, "", {}, True, [""], ["  "], [0], ["x" * 4001]):
            with self.subTest(value=invalid), self.assertRaisesRegex(SwarmError, "clarifications"):
                model.validate(dict(self.plan, clarifications=invalid))

    def test_minimum_and_user_approval_remain_mandatory_without_interviews(self):
        self.plan["tasks"][2]["variants"].pop()
        self.save()
        with self.assertRaisesRegex(SwarmError, "At least 8 distinct native subagents"):
            self.invoke("validate", self.source)
        draft = self.invoke("init", self.source, "--capacity", "3")
        with self.assertRaisesRegex(SwarmError, "At least 8 distinct native subagents"):
            self.invoke("confirm", draft["fingerprint"], "--evidence", "intentional shortfall")
