"""Isolated regression tests for the project-local DSH install and packaging commands."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = load(ROOT / "install_dsh.py")


class DshInstallation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.project = self.folder / "独立 项目#1"
        self.home = self.folder / "临时 home#1"
        self.project.mkdir()
        self.args = ["--home", str(self.home), "--root", str(self.project)]
        self.source = self.folder / "package"
        for f in [
            "plugin/index.mjs",
            *(f"skills/swarm-it/{name}" for name in installer.RUNTIME_FILES),
            "skills/swarm-it/scripts/swarm_it/local_dev.py",
            "skills/swarm-it/references/hooks.md",
            "skills/swarm-it/references/codex.md",
            "skills/swarm-it/agents/openai.yaml",
            "skills/swarm-it/.env",
            "skills/swarm-it/scripts/__pycache__/data.pyc",
            "plugin/.lab/private.json",
        ]:
            path = self.source / f
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("test", encoding="utf-8")
        self.enterContext(patch.object(installer, "ROOT", self.source))

    def invoke(self, *args, code=0):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(installer.main(self.args + list(args)), code, out.getvalue())
        return json.loads(out.getvalue())

    def test_preview_apply_verify_remove(self):
        plan = self.invoke()
        self.assertEqual(plan["action"], "install")
        self.assertFalse(self.home.exists())
        sentinel = self.home / "profiles/headless/cordis.patch.yml"
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b"# existing profile")
        self.assertTrue(self.invoke("--apply")["applied"])
        cfg = json.loads((self.home / installer.PATCH).read_bytes())[0]["insert"][0]
        self.assertEqual(cfg["name"], (self.home / installer.ENTRY).as_uri())
        self.assertEqual(cfg["config"]["python"], str(Path(sys.executable).resolve()))
        self.assertEqual(cfg["config"]["cwd"], str(self.project))
        self.assertEqual(cfg["config"]["bridge"], str(self.home / installer.BRIDGE))
        self.assertEqual(cfg["config"]["capacity"], 8)
        self.assertFalse((self.home / installer.SKILL / ".env").exists())
        self.assertFalse((self.home / installer.SKILL / "scripts/swarm_it/local_dev.py").exists())
        self.assertFalse((self.home / installer.SKILL / "references/hooks.md").exists())
        self.assertFalse((self.home / installer.SKILL / "references/codex.md").exists())
        self.assertFalse((self.home / installer.SKILL / "agents/openai.yaml").exists())
        self.assertTrue((self.home / installer.SKILL / "references/dsh.md").is_file())
        self.assertFalse((self.home / installer.EXTENSION / "plugin/.lab").exists())
        self.assertEqual(self.invoke("--check")["action"], "checked")
        self.assertEqual(self.invoke("--apply")["action"], "unchanged")
        self.assertFalse(self.invoke("--uninstall")["applied"])
        self.assertTrue((self.home / installer.MANIFEST).exists())
        self.assertTrue(self.invoke("--uninstall", "--apply")["applied"])
        self.assertEqual(self.invoke("--uninstall", "--apply")["action"], "absent")
        self.assertFalse((self.home / installer.SKILL).exists())
        self.assertFalse((self.home / installer.EXTENSION).exists())
        self.assertEqual(sentinel.read_bytes(), b"# existing profile")

    def test_explicit_upgrade(self):
        self.invoke("--apply")
        (self.source / "plugin/index.mjs").write_text("revision", encoding="utf-8")
        self.invoke("--apply", code=1)
        self.assertEqual((self.home / installer.ENTRY).read_bytes(), b"test")
        self.assertEqual(self.invoke("--upgrade", "--capacity", "4", "--apply")["action"], "upgrade")
        self.assertEqual((self.home / installer.ENTRY).read_bytes(), b"revision")
        self.assertEqual(self.invoke("--check")["config"]["capacity"], 4)

    def test_incomplete_payload_never_installs(self):
        (self.source / installer.SKILL / "scripts/swarm_it/dsh.py").unlink()
        self.invoke("--apply", code=1)
        self.assertFalse(self.home.exists())

    def test_trials_require_explicit_install_or_upgrade(self):
        self.assertFalse(self.invoke("--apply")["config"]["allowTrials"])
        self.invoke("--allow-trials", "--apply", code=1)
        self.assertTrue(self.invoke("--allow-trials", "--upgrade")["config"]["allowTrials"])
        self.assertFalse(self.invoke("--check")["config"]["allowTrials"])
        self.invoke("--allow-trials", "--upgrade", "--apply")
        self.assertTrue(self.invoke("--check")["config"]["allowTrials"])
        self.invoke("--upgrade", "--apply")
        self.assertFalse(self.invoke("--check")["config"]["allowTrials"])

    def test_refuse_unmanaged_and_changed_files(self):
        (self.home / installer.SKILL).mkdir(parents=True)
        self.invoke("--apply", code=1)
        (self.home / installer.SKILL).rmdir()
        self.invoke("--apply")
        (self.home / installer.ENTRY).write_bytes(b"local edits")
        self.invoke("--uninstall", "--apply", code=1)
        self.invoke("--upgrade", "--apply", code=1)
        self.invoke("--check", code=1)
        self.assertEqual((self.home / installer.ENTRY).read_bytes(), b"local edits")

    def test_reject_default_homes_and_relative_paths(self):
        for home in [".", "..", str(Path.home()), str(Path.home() / ".dsh"), str(Path.home() / ".codex")]:
            with self.subTest(home=home):
                self.invoke("--home", home, code=1)
        self.invoke("--capacity", "0", code=1)
        self.invoke("--root", "relative", code=1)

    def test_rollback_partial_upgrade(self):
        self.invoke("--apply")
        saved = installer.installed(self.home)
        original = installer.move

        def fail(source, dest):
            if source.parent.name == "after" and dest == self.home / installer.EXTENSION:
                raise OSError("simulated I/O interruption")
            original(source, dest)

        with patch.object(installer, "move", side_effect=fail):
            self.invoke("--upgrade", "--capacity", "3", "--apply", code=1)
        self.assertEqual(saved, installer.installed(self.home))
        self.assertTrue(self.invoke("--upgrade", "--capacity", "3", "--apply")["applied"])

    def test_lock_after_crash_preserves_backup(self):
        lock = self.home / ".swarm-it-installing"
        lock.mkdir(parents=True)
        (lock / "backup").write_bytes(b"do not delete")
        self.invoke("--apply", code=1)
        self.assertEqual((lock / "backup").read_bytes(), b"do not delete")

    def test_existing_link_is_not_followed(self):
        self.home.mkdir()
        target = self.home / "skills"
        try:
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(self.project), str(target))
            else:
                target.symlink_to(self.project, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Directory links unavailable: {exc}")
        self.invoke("--apply", code=1)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_extra_directory_or_file_is_retained(self):
        self.invoke("--apply")
        extra = self.home / installer.EXTENSION / "extra"
        extra.mkdir()
        self.invoke("--uninstall", "--apply", code=1)
        self.assertTrue(extra.is_dir())
        (extra / "local.txt").write_bytes(b"mine")
        self.invoke("--upgrade", "--apply", code=1)
        self.assertEqual((extra / "local.txt").read_bytes(), b"mine")
        self.assertEqual((self.home / installer.ENTRY).read_bytes(), b"test")

    def test_package_reproducibility_managed_install_and_staleness(self):
        for rel in ["install_dsh.py", "tools/package_dsh.py"]:
            (self.source / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, self.source / rel)
        (self.source / "README.md").write_text("Read this", encoding="utf-8")

        def invoke(path, *args, code=0):
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(path), *args],
                cwd=self.folder,
                capture_output=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
            return json.loads(result.stderr if code else result.stdout)

        script = self.source / "tools/package_dsh.py"
        first = invoke(script)
        archive = Path(first["zip"])
        self.assertEqual(first, invoke(script))
        self.assertEqual(first, invoke(script, "--verify"))
        with zipfile.ZipFile(archive) as bundle:
            self.assertIsNone(bundle.testzip())
            self.assertEqual(first["files"], len(bundle.namelist()))
            for name in bundle.namelist():
                self.assertFalse(
                    any(part in name for part in [".lab", ".env", "__pycache__", "installation.json"])
                )
            bundle.extractall(self.folder / "extract")
        install = self.folder / "extract" / archive.stem / "install_dsh.py"
        self.assertTrue(invoke(install, *self.args, "--apply")["applied"])
        self.assertTrue(invoke(install, "--home", str(self.home), "--uninstall", "--apply")["applied"])
        (self.source / "plugin/index.mjs").write_bytes(b"new")
        invoke(script, "--verify", code=1)
        self.assertNotEqual(first["sha256"], invoke(script)["sha256"])
        archive.with_suffix(".zip.sha256").write_bytes(b"stale")
        invoke(script, "--verify", code=1)


if __name__ == "__main__":
    unittest.main()
