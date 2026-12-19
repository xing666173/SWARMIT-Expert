"""Version selection cannot certify runtime gates."""

import os
import json
import subprocess
import sys
import unittest
from pathlib import Path

import test_runtime  # noqa: F401
from swarm_it import guidance as g


def observed(model, effort="xhigh"):
    return dict(model=model, effort=effort, source="turn_context+token_usage_record")


class Guidance(unittest.TestCase):
    def test_version_and_mode(self):
        for m in ("gpt-6.2-astra", "gpt-6.2-sol"):
            text = g.choose(observed(m), "main")["guidance"]
            self.assertIn(g.SIX_TWO, text)
            self.assertNotIn(g.SIX_THREE, text)
        for effort in ("ultra", "persistent"):
            row = g.choose(observed("gpt-6.3-astra", effort), "worker", metered=True, competition=True)
            self.assertEqual(g.LONG in row["guidance"], effort == "persistent")
            self.assertIn(g.SIX_THREE, row["guidance"])
            self.assertNotIn(g.SIX_TWO, row["guidance"])
            self.assertIn("计费", row["guidance"])
            self.assertIn("独立候选", row["guidance"])
            self.assertNotIn("confirmed", row)
            self.assertNotIn("gates", row)

    def test_fallback(self):
        for p in (
            None,
            {},
            observed("future"),
            observed("gpt-6.2-astra", "persistent"),
            observed("gpt-6.3-astra", "unknown"),
            dict(model="gpt-6.3-astra", effort="persistent"),
        ):
            row = g.choose(p, "solo")
            self.assertEqual(row["policy"], "generic")
            self.assertEqual(row["guidance"], g.COMMON + g.CHECK + g.DEFAULT)

    def test_roles(self):
        for role, extra in (("main", g.LEAD), ("worker", g.WORKER), ("solo", "")):
            text = g.choose(None, role)["guidance"]
            self.assertEqual(text, g.COMMON + g.CHECK + g.DEFAULT + extra)

    def test_standalone_cli_without_host(self):
        script = Path(__file__).resolve().parents[1] / "skills/swarm-it/scripts/swarm.py"
        data = subprocess.check_output(
            [sys.executable, "-I", "-B", "-X", "utf8", script, "profile", "--solo"],
            env={k: v for k, v in os.environ.items() if not k.startswith("CODEX_")},
        )
        self.assertEqual(json.loads(data)["policy"], "generic")
