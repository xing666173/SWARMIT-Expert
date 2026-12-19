"""Synthetic Codex catalogs and local plugin versions. No live host queries."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_hooks
from swarm_it.discovery import discover


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.host = test_hooks.CodexProtocolTests()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()
        self.other = self.host.base / "previous" / ".agents/skills/swarm-it/SKILL.md"

    def test_conflicting_skill_requires_explicit_disabled_state(self):
        responses = self.host.metadata()
        skills = responses[-1]["data"][0]["skills"]
        old = {"name": "swarm-it", "scope": "repo", "path": str(self.other)}
        skills.append(old)
        for values in ({}, {"enabled": None}, {"enabled": True}):
            with self.subTest(values=values):
                old.update(values)
                report = self.host.inspect(*responses)
                self.assertFalse(report["skill"])
                self.assertFalse(report["ok"])
        old["enabled"] = False
        self.assertTrue(self.host.inspect(*responses)["ok"])
        skills[0].pop("enabled")
        self.assertFalse(self.host.inspect(*responses)["skill"])

    def test_skill_load_error_is_scoped_to_the_current_installation(self):
        responses = self.host.metadata()
        errors = [
            {"path": str(self.other), "message": "old-install-error-canary"},
            {"path": str(self.host.skill), "message": "active-install-error-canary"},
        ]
        responses[-1]["data"][0]["errors"] = errors
        report = self.host.inspect(*responses)
        self.assertFalse(report["skill"])
        self.assertFalse(report["ok"])
        self.assertNotIn("install-error-canary", str(report))
        self.assertNotIn(str(self.host.base), str(report))
        errors.pop()
        recovered = self.host.inspect(*responses)
        self.assertTrue(recovered["ok"])
        self.assertEqual(recovered["warnings"], 1)

    def test_shared_skill_version_preserves_each_plugin_release(self):
        cache = self.host.base / "cache"
        roots = [cache]
        for version in ("1.0", "2.0"):
            plugin = cache / "market/writer" / version
            roots.append(plugin / "skills")
            manifest = plugin / ".codex-plugin/plugin.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                json.dumps({"name": "writer", "version": version, "apps": ["reader"]}), "utf-8"
            )
            skill = plugin / "skills/outline/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text(
                "---\nname: outline\ndescription: Summarize\nmetadata:\n  version: 0.9\n---\n",
                "utf-8",
            )
        with patch.object(Path, "home", return_value=self.host.base / "home"):
            rows = discover(self.host.root, "writer:outline", roots=roots, limit=2)
        self.assertCountEqual(
            [(row["version"], row.get("plugin_version")) for row in rows], [("0.9", "1.0"), ("0.9", "2.0")]
        )
        for row in rows:
            self.assertEqual(row["name"], "writer:outline")
            self.assertEqual(row["dependencies"], [{"name": "apps", "status": "unknown"}])
            self.assertFalse(row["available"])
