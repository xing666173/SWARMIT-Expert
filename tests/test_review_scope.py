"""Check the installer with only the files available in a standalone Skill distribution."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import bootstrap


class InstallerScopeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        self.skill = self.base / "skills/swarm-it"
        shutil.copyfile(bootstrap.ROOT / "install.py", self.base / "install.py")
        shutil.copytree(
            bootstrap.ROOT / "skills/swarm-it", self.skill, ignore=shutil.ignore_patterns("__pycache__")
        )

    def install(self, *args):
        return subprocess.run(
            [sys.executable, "-I", "-B", "-S", "install.py", "--root", str(self.project), *args],
            cwd=self.base,
            capture_output=True,
            timeout=20,
        )

    def assert_refused(self, name):
        for options in ((), ("--apply",)):
            with self.subTest(name=name, options=options):
                self.project = Path(tempfile.mkdtemp(dir=self.base))
                result = self.install(*options)
                self.assertEqual(result.returncode, 1, result.stdout.decode("utf-8"))
                self.assertIn(name, result.stderr.decode("utf-8"))
                self.assertFalse(any(self.project.iterdir()))

    def test_unlisted_files_are_refused_before_any_project_changes(self):
        for name in ("notes.md", "scripts/member-notes.txt"):
            path = self.skill / name
            path.write_bytes(b"local notes")
            self.assert_refused(name)
            path.unlink()

    def test_missing_skill_asset_is_refused_even_when_cli_is_present(self):
        name = "assets/plan.example.json"
        (self.skill / name).unlink()
        self.assert_refused(name)

    def test_standalone_uninstall_does_not_require_a_clean_release_tree(self):
        result = self.install("--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.skill / "notes.md").write_bytes(b"local notes")
        result = self.install("--uninstall", "--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(self.project.iterdir()))
