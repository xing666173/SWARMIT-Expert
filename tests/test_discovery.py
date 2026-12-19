import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401 - add the local skill package to sys.path
from swarm_it.discovery import discover


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.skills = self.base / "skills"

    def put(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def skill(self, name, desc="A test", *, folder=None, extra=""):
        directory = (folder or self.skills) / name
        self.put(
            directory / "SKILL.md", f"---\nname: {name}\ndescription: {desc}\n{extra}---\nPRIVATE_BODY"
        )
        return directory

    def find(self, query, **kwargs):
        return discover(self.base, query, roots=[self.skills], **kwargs)

    def test_plan_has_planners_but_task_is_specific(self):
        self.skill("brainstorming")
        self.skill("ristretto", ">\n  Support arabica extraction")
        self.assertIn("brainstorming", [r["name"] for r in self.find("arabica", phase="plan")])
        task = self.find("arabica")
        self.assertEqual([r["name"] for r in task], ["ristretto"])
        self.assertFalse(task[0]["available"])
        self.assertEqual(task[0]["status"], "discovered")
        self.assertTrue(task[0]["verify"] and task[0]["fallback"])
        self.assertEqual(len(self.find("interview", phase="plan", limit=1)), 1)

    def test_interview_tools_are_optional_and_not_default_planners(self):
        self.skill("grill-me")
        self.skill("grilling")
        self.assertEqual(
            [r["name"] for r in self.find("requirements statistics", phase="plan")],
            ["swarm-plan"],
        )
        for query in ("interview", "grillme", "grill-me"):
            found = {r["name"]: r for r in self.find(query, phase="plan")}
            for name in ("grill-me", "grilling"):
                self.assertIn("optional", found[name]["reason"])
                self.assertFalse(found[name]["available"])

    def test_plugin_and_duplicate_name_with_secrets(self):
        self.skill("brainstorming")
        plugin = self.skills / "market" / "test-plugin" / "1.2"
        self.put(
            plugin / ".codex-plugin" / "plugin.json",
            json.dumps(
                {
                    "name": "test-plugin",
                    "version": "1.2",
                    "skills": "./skills/",
                    "description": "brainstorming PRIVATE_DESC",
                    "mcpServers": {"env": {"key": "PRIVATE_KEY"}},
                }
            ),
        )
        self.skill("brainstorming", folder=plugin / "skills")
        rows = self.find("brainstorming")
        found = {r["name"]: r for r in rows}
        self.assertIn("brainstorming", found)
        self.assertEqual(found["test-plugin:brainstorming"]["version"], "1.2")
        self.assertEqual(
            found["test-plugin"]["dependencies"], [{"name": "mcpServers", "status": "unknown"}]
        )
        self.assertNotIn("PRIVATE", json.dumps(rows))
        self.assertNotIn(self.base.name, json.dumps(rows))

    def test_policy_and_mcp(self):
        directory = self.skill("grill-me", extra="metadata:\n  version: 2.0.0\n")
        self.put(
            directory / "agents" / "openai.yaml",
            "policy:\n  allow_implicit_invocation: false\n"
            "dependencies:\n  tools:\n    - type: mcp\n      value: devDocs\n      url: https://private",
        )
        hit = self.find("grill-me")[0]
        self.assertEqual(hit["status"], "manual")
        self.assertFalse(hit["available"])
        self.assertEqual(hit["version"], "2.0.0")
        self.assertEqual(hit["dependencies"], [{"name": "devDocs", "status": "unknown"}])

    def test_command_and_required_binary_are_probed_without_execution(self):
        self.skill("film-maker", extra="compatibility: Requires ffmpeg and Node\n")
        with patch.dict(os.environ, {"PATH": str(self.base)}):
            with patch("subprocess.Popen", side_effect=AssertionError("must not execute")):
                self.assertEqual(self.find("film-maker")[0]["status"], "missing")
                binary = self.base / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
                self.put(binary, "Deliberately not executable code")
                binary.chmod(0o700)
                with_binary = self.find("video animation")
                self.assertTrue(next(r for r in with_binary if r["name"] == "ffmpeg")["available"])
                self.assertEqual(
                    next(r for r in with_binary if r["name"] == "ffprobe")["status"], "missing"
                )
                deps = self.find("film-maker")[0]["dependencies"]
                self.assertEqual(dict((d["name"], d["status"]) for d in deps)["ffmpeg"], "available")

    def test_default_project_search_and_bounded_manifest(self):
        self.skill("localtool", folder=self.base / ".agents" / "skills")
        extra = self.skill("unbounded", folder=self.base / ".agents" / "skills")
        self.put(extra / "SKILL.md", "---\nname: unbounded\ndescription: " + "x" * 20000 + "\n---")
        with (
            patch.dict(os.environ, {"CODEX_HOME": str(self.base / "empty")}),
            patch("pathlib.Path.home", return_value=self.base / "home"),
        ):
            self.assertEqual(discover(self.base, "localtool")[0]["source"], "project/.agents/skills")
            self.assertEqual(discover(self.base, "unbounded")[0]["name"], "manual-review")

    def test_denies_traversal_and_bad_manifests(self):
        self.skill("outside", folder=self.base / "elsewhere")
        for idx, data in enumerate(
            ['{"name":"attempt","skills":"../../elsewhere"}', "{", '["not an object"]']
        ):
            self.put(self.skills / str(idx) / ".codex-plugin" / "plugin.json", data)
        self.assertEqual(self.find("outside")[0]["name"], "manual-review")
        self.assertFalse(
            discover(self.base, "outside", roots=[self.skills / ".." / "elsewhere"])[0]["available"]
        )
        self.assertEqual(
            discover(self.base, "outside", roots=[self.base.anchor])[0]["name"], "manual-review"
        )

    def test_link_cannot_escape_search(self):
        dest = self.skill("outside", folder=self.base / "elsewhere")
        self.skills.mkdir()
        hard = self.skills / "hard"
        hard.mkdir()
        (hard / "SKILL.md").hardlink_to(dest / "SKILL.md")
        self.assertEqual(self.find("outside")[0]["name"], "manual-review")
        link = self.skills / "link"
        if os.name == "nt":
            import _winapi  # Junctions require no administrative symlink privilege.

            _winapi.CreateJunction(str(dest), str(link))
        else:
            link.symlink_to(dest, target_is_directory=True)
        self.assertEqual(self.find("outside")[0]["name"], "manual-review")
        self.assertEqual(discover(self.base, "outside", roots=[link])[0]["name"], "manual-review")

    def test_diagram_fallback_and_bad_inputs(self):
        self.assertEqual(self.find("archify")[0]["name"], "swarm-diagram")
        for query, options in [("", {}), ("a" * 1025, {}), ("x", {"phase": "test"}), ("x", {"limit": 0})]:
            with self.assertRaises(ValueError):
                self.find(query, **options)

    def test_exact_names_are_distinct_from_alternatives(self):
        self.skill("experimental-design")
        self.skill("pptx-posters")
        self.skill("statistical-analysis")
        self.skill("other-analysis")
        self.skill("stats-summary", "Can check statistical results.")
        hits = self.find("canvas-design")
        self.assertIn("pptx-posters", {h["name"] for h in hits})
        self.assertNotIn("experimental-design", {h["name"] for h in hits})
        self.assertFalse(any(h["exact_name"] for h in hits))
        self.assertTrue(self.find("pptx-posters")[0]["exact_name"])
        stats = {h["name"] for h in self.find("statistics")}
        self.assertIn("statistical-analysis", stats)
        self.assertIn("stats-summary", stats)
        self.assertNotIn("other-analysis", stats)

    def test_web_and_modeling_alternatives_keep_host_dependencies_unknown(self):
        self.skill("shape-cad")
        self.skill("parallel-web")
        plugin = self.skills / "site-tools"
        self.put(
            plugin / ".codex-plugin" / "plugin.json",
            json.dumps({"name": "site-tools", "apps": {"token": "PRIVATE_APP"}}),
        )
        self.skill("sites", "Build a website", folder=plugin / "skills")
        self.assertIn("shape-cad", {r["name"] for r in self.find("3D modeling")})
        first = self.find("website visuals")[0]
        self.assertEqual(first["name"], "site-tools:sites")
        self.assertEqual(first["dependencies"], [{"name": "apps", "status": "unknown"}])
        self.assertFalse(first["available"])
        self.assertNotIn("PRIVATE_APP", json.dumps(first))
        self.assertTrue(self.find("site-tools:sites")[0]["exact_name"])

    def test_folded_compatibility_comments_and_private_values(self):
        folder = self.skill("clip-test", extra="compatibility: >-\n  Requires\n  ffprobe\n")
        self.put(
            folder / "agents" / "openai.yaml",
            "policy:\n  allow_implicit_invocation: false # explicit only\n"
            "dependencies:\n  tools:\n    - type: mcp\n      value: docs\n"
            "other:\n  value: PRIVATE_NON_DEPENDENCY\n",
        )
        with patch.dict(os.environ, {"PATH": str(self.base)}):
            hit = self.find("clip-test")[0]
        self.assertEqual(hit["status"], "missing")
        self.assertIn("explicit", hit["reason"])
        self.assertIn({"name": "ffprobe", "status": "missing"}, hit["dependencies"])
        self.assertIn({"name": "docs", "status": "unknown"}, hit["dependencies"])
        self.assertNotIn("PRIVATE_NON_DEPENDENCY", json.dumps(hit))
