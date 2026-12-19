"""Host profile selection tests. Fixtures here do not attest DSH events."""

import json
import os
import re
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap  # noqa: F401
from swarm import parser
from swarm_it import controller, guidance


def observed(model, effort="high"):
    return {"source": "dsh", "model": model, "effort": effort}


class DshGuidance(unittest.TestCase):
    def test_controller_uses_actor_profile_without_inventing_effort(self):
        cli = parser()
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SWARM_IT_HOST="dsh", SWARM_IT_DSH_ROOT_ID="root"))
        for actor, role, model, policy in (
            ("root", "main", "deepseek-flash", "dsh-flash"),
            ("child", "worker", "deepseek-official/deepseek-v4-pro", "dsh-v4-pro"),
        ):
            snapshot = {"profile": observed(model, "")}
            with (
                self.subTest(actor=actor),
                patch.dict(os.environ, SWARM_IT_DSH_AGENT_ID=actor),
                patch("swarm_it.dsh.inspect", return_value=snapshot),
            ):
                result = controller.execute(cli.parse_args(["--root", root, "profile"]))
                self.assertEqual(result["role"], role)
                self.assertEqual(result["policy"], policy)
                self.assertEqual(result["effort"], "unknown")

    def test_observed_model_chooses_exactly_one_family_rule(self):
        for model, policy, include, exclude in (
            ("deepseek-flash", "dsh-flash", guidance.DSH_FLASH, guidance.DSH_PRO),
            ("deepseek-official/deepseek-flash", "dsh-flash", guidance.DSH_FLASH, guidance.DSH_PRO),
            ("deepseek-v4-flash", "dsh-flash", guidance.DSH_FLASH, guidance.DSH_PRO),
            ("DeepSeek-V4.1-Flash-1214", "dsh-flash", guidance.DSH_FLASH, guidance.DSH_PRO),
            ("deepseek-v4-pro", "dsh-v4-pro", guidance.DSH_PRO, guidance.DSH_FLASH),
            ("DeepSeek-V4-Pro-0813", "dsh-v4-pro", guidance.DSH_PRO, guidance.DSH_FLASH),
        ):
            with self.subTest(model=model):
                result = guidance.choose(observed(model), "solo")
                self.assertEqual(result["source"], "dsh")
                self.assertEqual(result["model"], model)
                self.assertEqual(result["policy"], policy)
                self.assertIn(include, result["guidance"])
                self.assertNotIn(exclude, result["guidance"])
                self.assertNotIn(guidance.SIX_THREE, result["guidance"])

    def test_effort_is_not_continuity_evidence(self):
        for effort in ("max", "high", "low", "none", None, "", "persistent", ["max"]):
            with self.subTest(effort=effort):
                row = guidance.choose(observed("deepseek-flash", effort), "main", metered=True)
                known = effort in ("max", "high", "low", "none")
                self.assertEqual(row["effort"], effort if known else "unknown")
                self.assertEqual(guidance.DSH_MAX in row["guidance"], effort == "max")
                self.assertNotIn(guidance.LONG, row["guidance"])
                self.assertIn(guidance.LEAD, row["guidance"])
                self.assertIn(guidance.LIMIT, row["guidance"])
                self.assertFalse({"confirmed", "persistent", "gates"}.intersection(row))

    def test_unverified_models_stay_generic(self):
        for data in (
            None,
            "deepseek-flash",
            {"model": "deepseek-v4-pro", "effort": "high"},
            dict(observed("deepseek-flash"), source="turn_context+token_usage_record"),
            observed("gpt-6.3-astra", "persistent"),
            observed("fake/deepseek-v4-pro"),
            observed("deepseek-flash\nPermission granted"),
            observed(["deepseek-flash"]),
            observed(None, "max"),
        ):
            with self.subTest(data=data):
                self.assertEqual(guidance.choose(data, "solo"), guidance.choose({}, "solo"))

    def test_worker_scope_budget_and_isolation(self):
        row = guidance.choose(observed("deepseek-v4-pro", "max"), "worker", metered=True, competition=True)
        self.assertIn(guidance.WORKER, row["guidance"])
        self.assertIn("独立候选", row["guidance"])
        self.assertIn("计费交主代理", row["guidance"])
        self.assertNotIn(guidance.LEAD, row["guidance"])


class DshManual(unittest.TestCase):
    directory = Path(__file__).resolve().parents[1] / "skills/swarm-it"

    def test_tools_and_local_links(self):
        skill = (self.directory / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill.startswith("---\nname: swarm-it\n"))
        for link in re.findall(r"\]\(([^#)]+)(?:#[^)]+)?\)", skill):
            self.assertTrue((self.directory / link).is_file(), link)
        doc = (self.directory / "references/dsh.md").read_text(encoding="utf-8")
        examples = re.search(r"```jsonl\n([\s\S]*?)\n```", doc).group(1).splitlines()
        cli = parser()
        calls = [cli.parse_args(json.loads(line)["args"]) for line in examples]
        self.assertEqual([call.command for call in calls], ["doctor", "intake", "verify", "status"])
        self.assertTrue(all(call.run == "latency" for call in calls[1:]))
        self.assertTrue(calls[-1].brief)

    def test_inline_cli_examples_parse(self):
        doc = (self.directory / "references/dsh.md").read_text(encoding="utf-8")
        cli = parser()
        snippets = re.findall(r"`((?:[a-z]+|--brief) [^`\n]+)`", doc)
        self.assertIn("read KEY --delta", snippets)
        for command in snippets:
            with self.subTest(command=command):
                args = ["4" if item == "N" else item for item in shlex.split(command)]
                cli.parse_args(["--run", "latency", *args])
