"""User installation tests. Every write targets a new temporary directory."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import bootstrap
from test_install import link_folder, snapshot

spec = importlib.util.spec_from_file_location("user_install", bootstrap.ROOT / "install_user.py")
user = importlib.util.module_from_spec(spec)
spec.loader.exec_module(user)
install = user.installer


class UserInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "test environment & $title"
        self.home.mkdir()
        self.config = self.home / "hooks.json"
        self.skill = self.home / "skills" / "swarm-it"
        self.meta = self.home / ".swarm-it" / "install-user"
        self.manifest = self.meta / "manifest.json"
        self.backup = self.meta / "hooks.before.json"

    def existing(self):
        (self.home / "config.toml").write_bytes(b"# untouched\n")
        other = self.home / "skills/other/SKILL.md"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"original")
        raw = b'\xef\xbb\xbf{ "private": 42, "hooks": {"Stop":[{"hooks":[{"type":"command","command":"old"}]}]}}\r\n'
        self.config.write_bytes(raw)
        return raw

    def reject(self, **options):
        before = snapshot(self.home)
        for apply in (False, True):
            with self.subTest(apply=apply), self.assertRaises((OSError, ValueError)):
                user.run(self.home, apply=apply, **options)
            self.assertEqual(snapshot(self.home), before)

    def install(self):
        user.run(self.home, apply=True, merge_hooks=True)

    def uninstall(self):
        user.run(self.home, apply=True, uninstall=True)

    def test_preview_install_repeat_uninstall_empty_home(self):
        self.assertIn("No changes written", user.run(self.home))
        self.assertEqual(snapshot(self.home), {})
        user.run(self.home, apply=True)
        self.assertEqual(json.loads(self.config.read_bytes()), install.hooks.user_config(self.home))
        self.assertEqual(
            install.package_files(self.skill), install.package_files(install.SOURCE, source=True)
        )
        self.assertFalse((self.home / "config.toml").exists())
        after = snapshot(self.home)
        user.run(self.home, apply=True)
        user.run(self.home, uninstall=True)
        self.assertEqual(snapshot(self.home), after)
        for _ in range(2):
            self.uninstall()
            self.assertFalse(snapshot(self.home))

    def test_merge_is_explicit_and_uninstall_restores_original_bytes(self):
        original = self.existing()
        self.reject()
        before = snapshot(self.home)
        user.run(self.home, merge_hooks=True)
        self.assertEqual(snapshot(self.home), before)
        self.install()
        self.assertEqual(self.backup.read_bytes(), original)
        self.assertEqual((self.home / "config.toml").read_bytes(), b"# untouched\n")
        self.assertEqual((self.home / "skills/other/SKILL.md").read_bytes(), b"original")
        data = json.loads(self.config.read_bytes())
        self.assertEqual(data["private"], 42)
        self.assertEqual(data["hooks"]["Stop"][0], json.loads(original)["hooks"]["Stop"][0])
        expected = install.hooks.user_config(self.home)["hooks"]
        self.assertEqual(set(expected), set(install.hooks.EVENTS))
        for event in expected:
            self.assertEqual(
                data["hooks"][event], json.loads(original)["hooks"].get(event, []) + expected[event]
            )
        self.install()
        self.uninstall()
        self.assertEqual(snapshot(self.home), before)

    def test_default_profile_requires_separate_consent_even_with_apply(self):
        # Mock both HOME and Path.home(); never pass the real profile to a write path.
        profile = self.base / ".codex"
        profile.mkdir()
        with (
            patch.dict(os.environ, HOME=str(self.base), USERPROFILE=str(self.base)),
            patch.object(Path, "home", return_value=self.base),
        ):
            user.run(profile)
            with self.assertRaisesRegex(ValueError, "allow-profile"):
                user.run(profile, apply=True)
            self.assertEqual(snapshot(profile), {})
            user.run(profile, allow_profile=True, apply=True)
            before = snapshot(profile)
            with self.assertRaisesRegex(ValueError, "allow-profile"):
                user.run(profile, uninstall=True, apply=True)
            self.assertEqual(snapshot(profile), before)
            user.run(profile, allow_profile=True, uninstall=True, apply=True)
            self.assertEqual(snapshot(profile), {})
        self.reject(allow_profile=True)

    def test_bad_targets_and_nested_profiles_are_refused(self):
        profile = self.base / ".codex"
        nested = profile / "child"
        nested.mkdir(parents=True)
        agents = self.base / ".agents"
        agents.mkdir()
        with patch.object(Path, "home", return_value=self.base):
            for target in (Path("relative"), self.base, nested, agents, self.home / ".." / ".codex"):
                with self.subTest(target=target), self.assertRaises(ValueError):
                    user.run(target)

    def test_existing_skill_never_replaced_or_adopted(self):
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_bytes(b"unmanaged")
        self.reject()
        self.reject(uninstall=True)

    def test_duplicate_keys_changed_and_unmanaged_hooks_refused(self):
        table = install.hooks.user_config(self.home, source=install.SOURCE / "scripts/swarm.py")
        raw = json.dumps(table).encode()
        for value in (
            b'{"hooks":{},"hooks":{}}',
            b'{"hooks":[1]}',
            raw,
            raw.replace(b"command", b"modified"),
        ):
            self.config.write_bytes(value)
            self.reject(merge_hooks=True)

    def test_hard_linked_hooks_and_redirected_skills_rejected(self):
        external = self.base / "keep"
        external.write_bytes(b'{"hooks":{}}')
        self.config.hardlink_to(external)
        self.reject(merge_hooks=True)
        self.config.unlink()
        outside = self.base / "outside"
        outside.mkdir()
        link_folder(outside, self.home / "skills")
        self.reject()
        self.assertFalse(snapshot(outside))

    def test_manifest_package_and_hook_drift_stop_uninstall(self):
        self.existing()
        self.install()
        for path in (self.config, self.backup, self.skill / "SKILL.md", self.skill / "scripts/swarm.py"):
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            self.reject(uninstall=True)
            self.reject()
            path.write_bytes(original)
        record = json.loads(self.manifest.read_bytes())
        record["format"] = install.INSTALL_FORMAT
        self.manifest.write_text(json.dumps(record), encoding="utf-8")
        self.reject(uninstall=True)

    def test_manifest_cannot_mark_user_edits_as_installed_contents(self):
        self.install()
        path = self.skill / "SKILL.md"
        path.write_bytes(b"local notes")
        record = json.loads(self.manifest.read_bytes())
        record["files"]["SKILL.md"] = install.digest(path.read_bytes())
        self.manifest.write_text(json.dumps(record), encoding="utf-8")
        self.reject(uninstall=True)

    def test_interruption_after_publishing_hooks_can_be_recovered(self):
        self.existing()
        before = snapshot(self.home)
        atomic = install.atomic

        def interrupt(path, data, **kwargs):
            atomic(path, data, **kwargs)
            if path == self.config:
                raise KeyboardInterrupt

        with patch.object(install, "atomic", interrupt), self.assertRaises(KeyboardInterrupt):
            self.install()
        self.assertTrue(self.manifest.is_file())
        self.assertTrue(self.backup.is_file())
        self.reject()
        self.uninstall()
        self.assertEqual(snapshot(self.home), before)

    def test_concurrent_save_cannot_be_overwritten(self):
        original = self.existing()
        update = b'{"hooks":{},"keep":"edited"}'
        atomic = install.atomic

        def edit(path, data, **kwargs):
            if path == self.config:
                path.write_bytes(update)
            return atomic(path, data, **kwargs)

        with patch.object(install, "atomic", edit), self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.config.read_bytes(), update)
        self.assertEqual(self.backup.read_bytes(), original)
        self.reject(uninstall=True)
        self.config.write_bytes(original)
        self.uninstall()
        self.assertEqual(self.config.read_bytes(), original)

    def test_cli_ignores_imports_in_cwd_and_never_defaults_to_a_home(self):
        (self.base / "install.py").write_bytes(b"raise RuntimeError('wrong import')")
        env = dict(os.environ, CODEX_HOME=str(self.home))

        def cli(*args):
            return subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    "-X",
                    "utf8",
                    str(bootstrap.ROOT / "install_user.py"),
                    *args,
                ],
                cwd=self.base,
                env=env,
                capture_output=True,
                timeout=20,
            )

        self.assertEqual(cli("--apply").returncode, 2)
        self.assertEqual(cli("--home", self.home, "--app").returncode, 2)
        self.assertIn("No changes written", cli("--home", self.home).stdout.decode("utf-8"))
        self.assertFalse(snapshot(self.home))
        self.assertEqual(cli("--home", self.home, "--apply").returncode, 0)
        self.assertEqual(cli("--home", self.home, "--uninstall", "--apply").returncode, 0)
        self.assertFalse(snapshot(self.home))

    def test_real_installed_command_checks_its_scripts_before_loading(self):
        # Synthetic, unbound event. Run only the exact handler just installed into a blank profile.
        self.install()
        workspace = self.base / "workspace"
        workspace.mkdir()
        (workspace / "swarm_it.py").write_bytes(b"raise RuntimeError('wrong import')")
        before = snapshot(workspace)
        command = json.loads(self.config.read_bytes())["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        shell = (
            [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command"]
            if os.name == "nt"
            else ["/bin/sh", "-c"]
        )
        event = {
            "cwd": str(workspace),
            "session_id": "synthetic-unbound",
            "hook_event_name": "SessionStart",
        }

        def replay():
            return subprocess.run(
                [*shell, command],
                cwd=workspace,
                env=dict(os.environ, CODEX_HOME=str(self.home)),
                input=json.dumps(event).encode(),
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

        clean = replay()
        self.assertEqual(clean.returncode, 0, clean.stderr)
        self.assertEqual(json.loads(clean.stdout), {})
        script = self.skill / "scripts/swarm.py"
        script.write_bytes(b"raise SystemExit('unexpected import')")
        changed = replay()
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn(b"SWARM_IT script integrity failed", changed.stderr)
        self.assertNotIn(b"unexpected import", changed.stderr)
        self.assertEqual(snapshot(workspace), before)
