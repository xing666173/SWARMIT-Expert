"""Read-only candidate discovery in isolated project and user directories."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap  # noqa: F401 - import the packaged code
from swarm_it.discovery import discover


class CandidateDiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.skills = self.project / ".agents/skills"
        self.enterContext(patch.object(Path, "home", return_value=self.project / "home"))
        self.enterContext(
            patch.dict(
                os.environ, {"PATH": str(self.project / "bin"), "CODEX_HOME": str(self.project / "codex")}
            )
        )

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.replace("\n", "\r\n").encode("utf-8-sig"))

    def skill(self, folder, extra="", name="outline"):
        self.write(folder / "SKILL.md", f"---\nname: {name}\ndescription: Outline a report\n{extra}---\n")

    def plugin(self, root, skills="./skills/"):
        path = root / ".codex-plugin/plugin.json"
        self.write(path, json.dumps({"name": "writer", "skills": skills, "apps": ["sample"]}))
        self.skill(root / "skills/outline")
        return path

    @staticmethod
    def denied(target, method="open"):
        original = getattr(Path, method)

        def read(path, *args, **kwargs):
            if path == target:
                raise PermissionError
            return original(path, *args, **kwargs)

        return patch.object(Path, method, read)

    def test_project_group_and_plugin_root_retain_origin_and_dependencies(self):
        self.skill(self.skills / "reports/outline")
        self.plugin(self.project)
        rows = discover(self.project, "outline")
        self.assertEqual(
            {(r["name"], r["source"]) for r in rows},
            {("outline", "project/.agents/skills"), ("writer:outline", "project")},
        )
        plugin = next(r for r in rows if r["name"] == "writer:outline")
        self.assertEqual(plugin["dependencies"], [{"name": "apps", "status": "unknown"}])
        self.assertFalse(any(r["available"] for r in rows))

    def test_repeated_root_does_not_displace_an_independent_same_name_skill(self):
        other = self.project / "other"
        for root, version in ((self.skills, "1.0"), (other, "2.0")):
            self.skill(root / "outline", f"metadata:\n  version: {version}\n")
        for repeated in (self.skills, self.skills / "outline"):
            with self.subTest(repeated=repeated):
                rows = discover(self.project, "outline", roots=[self.skills, repeated, other], limit=2)
                self.assertEqual([r["version"] for r in rows], ["1.0", "2.0"])

    def test_windows_plugin_subdirectory_and_bom_crlf(self):
        self.plugin(self.project / "plugins/writer", ".\\skills\\")
        row = discover(self.project, "writer:outline")[0]
        self.assertEqual(row["name"], "writer:outline")
        self.assertTrue(row["exact_name"])
        self.assertEqual(row["status"], "discovered")

    def test_local_collection_without_its_own_plugin_manifest(self):
        root = self.project / "collection"
        self.write(root / ".codex-plugin/marketplace.json", "{}")
        self.plugin(root / "plugins/writer")
        rows = discover(self.project, "outline", roots=[root])
        self.assertEqual([r["name"] for r in rows], ["writer:outline"])

    def test_plugin_keeps_namespace_when_the_skill_folder_is_another_search_root(self):
        root = self.project / "plugins/writer"
        manifest = self.plugin(root)
        for roots in ([root / "skills", root], [root, root / "skills"]):
            with self.subTest(roots=roots):
                rows = discover(self.project, "outline", roots=roots)
                self.assertEqual([r["name"] for r in rows], ["writer:outline"])
        self.write(manifest, "")
        rows = discover(self.project, "outline", roots=[root, root / "skills/outline"])
        self.assertEqual([r["name"] for r in rows], ["manual-review"])

    def test_custom_plugin_subdirectory_does_not_hide_independent_project_skills(self):
        self.plugin(self.project, "./extras/")
        self.skill(self.project / "extras/outline")
        rows = discover(self.project, "outline")
        self.assertEqual([r["name"] for r in rows], ["outline", "writer:outline"])

    def test_empty_or_unreadable_manifest_does_not_create_a_standalone_skill(self):
        root = self.project / "plugins/writer"
        manifest = self.plugin(root)
        for path, method in ((manifest, "open"), (manifest.parent, "lstat")):
            with self.subTest(path=path), self.denied(path, method):
                self.assertEqual(
                    discover(self.project, "outline", roots=[root])[0]["name"], "manual-review"
                )
        self.write(manifest, "")
        with self.subTest("empty"):
            self.assertEqual(discover(self.project, "outline", roots=[root])[0]["name"], "manual-review")
        self.plugin(root)
        self.assertEqual(discover(self.project, "outline", roots=[root])[0]["name"], "writer:outline")

    def test_unreadable_directory_does_not_block_other_roots_or_later_discovery(self):
        self.skill(self.skills / "outline")
        self.skill(self.project / "skills/outline")
        original = os.scandir

        def scan(path):
            if path == self.skills:
                raise PermissionError
            return original(path)

        with patch("os.scandir", scan):
            rows = discover(self.project, "outline")
        self.assertEqual([r["source"] for r in rows], ["project/skills"])
        self.assertEqual(len(discover(self.project, "outline")), 2)

    def test_policy_and_compatibility_ignore_examples_and_unrelated_metadata(self):
        folder = self.skills / "outline"
        self.skill(folder, "metadata:\n  compatibility: Requires ffmpeg\n")
        self.write(
            folder / "agents/openai.yaml",
            "interface:\n  default_prompt: |\n    allow_implicit_invocation: true\n"
            "policy:\n  allow_implicit_invocation: false\n",
        )
        row = discover(self.project, "outline")[0]
        self.assertEqual(row["status"], "manual")
        self.assertIn("explicit", row["reason"])
        self.assertEqual(row["dependencies"], [])

    def test_unreadable_policy_requires_review_and_can_recover(self):
        folder = self.skills / "outline"
        self.skill(folder)
        policy = folder / "agents/openai.yaml"
        self.write(policy, "policy:\n  allow_implicit_invocation: true\n")
        for path, method in ((policy, "open"), (policy, "lstat"), (policy.parent, "lstat")):
            with self.subTest(path=path, method=method), self.denied(path, method):
                row = discover(self.project, "outline")[0]
                self.assertEqual(row["status"], "manual")
                self.assertIn("policy", row["reason"])
                self.assertNotIn("explicit", row["reason"])
                self.assertFalse(row["available"])
        self.assertEqual(discover(self.project, "outline")[0]["status"], "discovered")

    def test_description_examples_do_not_enable_or_disable_invocation(self):
        folder = self.skills / "outline"
        for example, actual, expected in (("false", "true", "manual"), ("true", "false", "discovered")):
            with self.subTest(example=example):
                self.write(
                    folder / "SKILL.md",
                    "---\nname: outline\ndescription: |\n  Example setting\n"
                    f"  disable-model-invocation: {example}\ndisable-model-invocation: {actual}\n---\n",
                )
                self.assertEqual(discover(self.project, "outline")[0]["status"], expected)

    def test_common_mcp_list_layouts_and_missing_binary_keep_explicit_restriction(self):
        folder = self.skills / "outline"
        self.skill(folder, "disable-model-invocation: true\ncompatibility: Requires ffmpeg\n")
        for items in (
            "  tools:\n  - type: mcp\n    value: docs\n",
            "    tools:\n        - value: docs\n          type: mcp\n",
            "  tools:\n    -\n      value: docs\n      type: mcp\n",
            "  tools:\n    - type: mcp\n      extra:\n        value: OTHER\n      value: docs\n",
        ):
            with self.subTest(items=items):
                self.write(folder / "agents/openai.yaml", "dependencies:\n" + items)
                row = discover(self.project, "outline")[0]
                self.assertEqual(row["status"], "missing")
                self.assertIn("explicit", row["reason"])
                self.assertIn({"name": "docs", "status": "unknown"}, row["dependencies"])
                self.assertIn({"name": "ffmpeg", "status": "missing"}, row["dependencies"])
                self.assertNotIn("OTHER", json.dumps(row))

    def test_builtin_and_no_match_are_distinct(self):
        missing = discover(self.project, "manual-review")[0]
        self.assertEqual(missing["status"], "manual")
        with self.subTest("fallback"):
            self.assertFalse(missing["exact_name"])
        diagram = discover(self.project, "swarm-diagram")[0]
        self.assertTrue(diagram["exact_name"] and diagram["available"])
