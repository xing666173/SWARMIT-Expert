"""Exercise the local installer only in newly created project directories."""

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

spec = importlib.util.spec_from_file_location("swarm_installer", bootstrap.ROOT / "install.py")
install = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)
probe_spec = importlib.util.spec_from_file_location("swarm_verify", bootstrap.ROOT / "tools/verify_host.py")
verify_host = importlib.util.module_from_spec(probe_spec)
probe_spec.loader.exec_module(verify_host)


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in root.rglob("*")
    }


def link_folder(source, alias):
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(source), str(alias))
    else:
        alias.symlink_to(source, target_is_directory=True)


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "café test & $HOME"
        self.root.mkdir()
        self.skill = self.root / install.PACKAGE
        self.config = self.root / install.CONFIG
        self.meta = self.root / install.CONTROL
        self.source = self.base / "source"
        shutil.copytree(install.SOURCE, self.source, ignore=shutil.ignore_patterns("__pycache__"))
        (self.source / "scripts" / "__pycache__").mkdir()
        source = patch.object(install, "SOURCE", self.source)
        source.start()
        self.addCleanup(source.stop)

    def existing(self):
        self.config.parent.mkdir()
        original = b'\xef\xbb\xbf{\r\n "description": "keep", "hooks": {"Stop":[{"hooks":[{"type":"command","command":"old"}]}]}}\r\n'
        self.config.write_bytes(original)
        (self.config.parent / "config.toml").write_text("# untouched\n")
        return original

    def reject(self, **options):
        before = snapshot(self.root)
        with self.assertRaises((ValueError, OSError)):
            install.run(self.root, apply=True, **options)
        self.assertEqual(snapshot(self.root), before)

    def test_preview_install_repeat_uninstall(self):
        (self.root / "ordinary").write_text("keep")
        initial = snapshot(self.root)
        install.run(self.root)
        self.assertEqual(snapshot(self.root), initial)
        install.run(self.root, apply=True)
        self.assertTrue((self.skill / "SKILL.md").is_file())
        self.assertFalse((self.skill / "scripts/__pycache__").exists())
        self.assertEqual(json.loads(self.config.read_bytes()), install.hooks.config(self.root))
        prior = snapshot(self.root)
        install.run(self.root, apply=True)
        install.run(self.root, uninstall=True)
        self.assertEqual(snapshot(self.root), prior)
        for _ in range(2):
            install.run(self.root, uninstall=True, apply=True)
            self.assertEqual(snapshot(self.root), initial)

    def test_explicit_merge_and_byte_for_byte_rollback(self):
        original = self.existing()
        (self.root / ".swarm-it").mkdir()
        (self.root / ".swarm-it" / "control.sqlite3").write_bytes(b"existing data")
        initial = snapshot(self.root)
        self.reject()
        install.run(self.root, merge_hooks=True)
        self.assertEqual(snapshot(self.root), initial)
        install.run(self.root, merge_hooks=True, apply=True)
        self.assertEqual((self.meta / "hooks.before.json").read_bytes(), original)
        new = json.loads(self.config.read_bytes())
        self.assertEqual(new["hooks"]["Stop"][0], json.loads(original)["hooks"]["Stop"][0])
        self.assertEqual(new["description"], "keep")
        self.assertEqual(len(new["hooks"]["Stop"]), 2)
        install.run(self.root, uninstall=True, apply=True)
        self.assertEqual(snapshot(self.root), initial)

    def test_existing_skill_or_json_ambiguity_never_overwritten(self):
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("someone else's skill")
        self.reject()
        self.reject(uninstall=True)
        self.skill.rename(self.skill.with_name("other"))
        self.config.parent.mkdir()
        for raw in (b'{"hooks":{},"hooks":{}}', b"[]", b'{"hooks":[0]}', b"{", b""):
            self.config.write_bytes(raw)
            self.reject(merge_hooks=True)
        (self.root / ".swarm-it").mkdir()
        (self.root / ".swarm-it/install.lock").write_text("busy")
        self.config.write_text("{}")
        self.reject(merge_hooks=True)

    def test_uninstall_checks_all_files_before_any_write(self):
        self.existing()
        install.run(self.root, merge_hooks=True, apply=True)
        for target in (
            self.config,
            self.skill / "scripts/swarm_it/common.py",
            self.meta / "hooks.before.json",
            self.meta / "manifest.json",
        ):
            before = target.read_bytes()
            target.write_bytes(before + b"changed")
            self.reject(uninstall=True)
            self.reject(merge_hooks=True)
            target.write_bytes(before)
        (self.skill / "user-data").write_text("leave alone")
        self.reject(uninstall=True)
        (self.skill / "user-data").unlink()
        (self.skill / "SKILL.md").unlink()
        self.reject(uninstall=True)

    def test_unexpected_aliases_and_home_rejected(self):
        foreign = self.base / "foreign"
        foreign.mkdir()
        with patch.object(Path, "home", return_value=self.root):
            self.reject()
        with patch.dict(os.environ, {"CODEX_HOME": str(self.root)}):
            self.reject()
        link_folder(foreign, self.root / ".agents")
        with self.assertRaises(ValueError):
            install.run(self.root, apply=True)
        self.assertFalse(any(foreign.iterdir()))
        with self.assertRaises(ValueError):
            install.run(self.root / ".agents", apply=True)

    def test_linked_config_or_package_rejected(self):
        self.config.parent.mkdir()
        target = self.base / "outside"
        target.write_bytes(b"{}")
        os.link(target, self.config)
        self.reject(merge_hooks=True)
        self.config.unlink()
        install.run(self.root, apply=True)
        external = self.base / "outside-folder"
        external.mkdir()
        link_folder(external, self.skill / "external")
        with self.assertRaises(ValueError):
            install.run(self.root, uninstall=True, apply=True)
        self.assertTrue(self.config.is_file())
        self.assertTrue(external.is_dir())

    def test_io_failure_rolls_back_new_files_and_unchanged_config(self):
        self.existing()
        initial = snapshot(self.root)
        atomic = install.atomic

        def fail(path, value, **options):
            if path == self.config:
                raise OSError("controlled failure before configuration commit")
            return atomic(path, value, **options)

        with patch.object(install, "atomic", side_effect=fail):
            with self.assertRaises(OSError):
                install.run(self.root, apply=True, merge_hooks=True)
        self.assertEqual(snapshot(self.root), initial)

    def test_interrupted_update_after_config_write_can_be_recovered(self):
        self.existing()
        initial = snapshot(self.root)
        atomic = install.atomic

        def interrupt(path, value, **options):
            atomic(path, value, **options)
            if path == self.config:
                raise KeyboardInterrupt()

        with patch.object(install, "atomic", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                install.run(self.root, apply=True, merge_hooks=True)
        self.reject()
        install.run(self.root, uninstall=True, apply=True)
        self.assertEqual(snapshot(self.root), initial)

    def test_interrupted_uninstall_continues_from_retained_manifest(self):
        self.existing()
        initial = snapshot(self.root)
        install.run(self.root, apply=True, merge_hooks=True)
        unlink = Path.unlink

        def interrupt(path, *args, **kwargs):
            unlink(path, *args, **kwargs)
            if path == self.skill / "scripts/swarm_it/common.py":
                raise KeyboardInterrupt()

        with patch.object(Path, "unlink", interrupt):
            with self.assertRaises(KeyboardInterrupt):
                install.run(self.root, uninstall=True, apply=True)
        install.run(self.root, uninstall=True, apply=True)
        self.assertEqual(snapshot(self.root), initial)


class InstalledPackageTest(unittest.TestCase):
    def test_real_installed_cli_and_guarded_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "trial project"
            root.mkdir()

            def cli(*args):
                result = subprocess.run(
                    [sys.executable, "-B", *map(str, args)],
                    cwd=root,
                    capture_output=True,
                    timeout=30,
                    env={**os.environ, "PYTHONIOENCODING": "ascii"},
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.decode("utf-8")

            installer = bootstrap.ROOT / "install.py"
            self.assertIn("No changes written", cli(installer, "--root", root))
            self.assertFalse(any(root.iterdir()))
            self.assertIn("installation complete", cli(installer, "--root", root, "--apply"))
            self.assertTrue(cli(install.hooks.entrypoint(root), "--version").strip())
            config = json.loads((root / install.CONFIG).read_bytes())
            command = config["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            shell = (
                [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command"]
                if os.name == "nt"
                else ["/bin/sh", "-c"]
            )
            result = subprocess.run(
                shell + [command],
                cwd=root,
                capture_output=True,
                timeout=10,
                input=json.dumps(
                    {
                        "cwd": str(root),
                        "session_id": "no-bound-run",
                        "hook_event_name": "SessionStart",
                        "source": "resume",
                    }
                ).encode(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {})
            self.assertIn("Uninstalled", cli(installer, "--root", root, "--uninstall", "--apply"))
            self.assertFalse(any(root.iterdir()))

    @unittest.skipUnless(os.environ.get("SWARM_IT_TEST_HOOK_REPLAY") == "1", "opt in to 12-event replay")
    def test_12_configured_commands_with_synthetic_events(self):
        """Real package/shell/ledger. All event inputs are synthetic, outside Codex."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "hook replay"
            root.mkdir()
            home = base / "empty-cli-home"
            home.mkdir()
            env = {
                k: v
                for k, v in os.environ.items()
                if k.upper() in {"PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "WINDIR"}
            }
            owner = "SYNTHETIC_REPLAY_ONLY"
            env.update(
                CODEX_HOME=str(home),
                HOME=str(base),
                USERPROFILE=str(base),
                CODEX_THREAD_ID=owner,
                CODEX_SESSION_ID=owner,
                PYTHONUTF8="1",
            )

            def run(args, data=None, expect=0):
                p = subprocess.run(
                    args,
                    cwd=root,
                    env=env,
                    input=json.dumps(data).encode() if data else None,
                    capture_output=True,
                    timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.assertEqual(p.returncode, expect, p.stderr)
                return json.loads(p.stdout)

            install.run(root, apply=True)
            tool = install.hooks.entrypoint(root)
            cli = [sys.executable, "-B", str(tool), "--root", str(root), "--run", "case-1"]
            plan = tool.parent.parent / "assets" / "plan.example.json"
            initial = run(cli + ["init", str(plan), "--capacity", "1"])
            groups = json.loads((root / install.CONFIG).read_bytes())["hooks"]
            shell = (
                [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command"]
                if os.name == "nt"
                else ["/bin/sh", "-c"]
            )
            cold = verify_host.local(root, "case-1")
            self.assertTrue(all(r["evidence"] == "Not observed" for r in cold["events"].values()))
            schedule = [
                ("SessionStart", {"source": "startup"}),
                ("UserPromptSubmit", {"prompt": "PRIVATE_PROMPT"}),
                ("PreToolUse", {"tool_name": "spawn_agent", "tool_input": {"value": "PRIVATE_ARGS"}}),
                ("PermissionRequest", {"tool_name": "Bash"}),
                ("PostToolUse", {"tool_name": "Bash", "tool_response": "PRIVATE_OUTPUT"}),
                ("SubagentStart", {"agent_id": "worker-1", "agent_type": "worker"}),
                (
                    "SubagentStop",
                    {
                        "agent_id": "worker-1",
                        "agent_type": "worker",
                        "stop_hook_active": False,
                        "last_assistant_message": "PRIVATE_REPLY",
                    },
                ),
                ("PreCompact", {"trigger": "manual"}),
                ("PostCompact", {"trigger": "manual"}),
                ("SessionStart", {"source": "compact"}),
                ("Interrupt", {}),
                ("Stop", {"stop_hook_active": False}),
                ("SessionEnd", {"reason": "other"}),
            ]
            for event, extra in schedule:
                payload = {
                    "cwd": str(root),
                    "session_id": owner,
                    "hook_event_name": event,
                    "turn_id": "test-turn",
                    **extra,
                }
                output = run(shell + [groups[event][0]["hooks"][0]["command"]], payload)
                self.assertNotIn("PRIVATE_", repr(output))
                if event == "PreToolUse":
                    self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")
                elif event in install.hooks.CONTEXT_EVENTS:
                    context = output["hookSpecificOutput"]["additionalContext"]
                    self.assertIn(initial["version"], context)
                    if extra.get("source") == "compact":
                        self.assertIn("paused", context)
                else:
                    self.assertNotIn("decision", output)
                    self.assertNotIn("hookSpecificOutput", output)
            receipts = run(cli + ["receipts"])
            self.assertEqual(
                {r["event"]: r["count"] for r in receipts},
                {e: 2 if e == "SessionStart" else 1 for e in install.hooks.EVENTS},
            )
            self.assertEqual(len(run(cli + ["verify"])["verified"]), 4)
            self.assertNotIn(b"PRIVATE_", (root / ".swarm-it/control.sqlite3").read_bytes())
            before = snapshot(root)
            result = verify_host.local(root, "case-1")
            self.assertFalse(result["errors"])
            self.assertTrue(all(r["seq"] for r in result["events"].values()))
            self.assertEqual(result["events"]["SubagentStop"]["child"], 1)
            self.assertEqual(result["events"]["SessionStart"]["main"], 2)
            if os.environ.get("SWARM_IT_TEST_CODEX") == "1":
                # The real server must still reject an untrusted installation,
                # even when the local fixture contains receipts for all events.
                check = run(
                    [
                        sys.executable,
                        "-B",
                        str(bootstrap.ROOT / "tools/verify_host.py"),
                        "--root",
                        str(root),
                        "--run",
                        "case-1",
                        "--json",
                    ],
                    expect=2,
                )
                self.assertTrue(check["registration"]["skill"])
                self.assertFalse(check["registration"]["ok"])
                self.assertEqual(check["code"], 2)
                self.assertNotIn(owner, repr(check))
            self.assertEqual(snapshot(root), before)
            # A takeover clears start receipts, preserving only historical
            # stops. A fresh worker's start must not pair with another's stop.
            new_owner = "SYNTHETIC_REBOUND_ONLY"
            env.update(CODEX_THREAD_ID=new_owner, CODEX_SESSION_ID=new_owner)
            run(cli + ["bind", "--takeover", "--evidence", "synthetic takeover"])
            old = verify_host.local(root, "case-1")
            self.assertEqual(old["events"]["SubagentStop"]["child"], 1)
            self.assertEqual(old["events"]["SubagentStart"]["evidence"], "Not observed")
            start = groups["SubagentStart"][0]["hooks"][0]["command"]
            run(
                shell + [start],
                {
                    "cwd": str(root),
                    "session_id": new_owner,
                    "hook_event_name": "SubagentStart",
                    "agent_id": "worker-2",
                },
            )
            before = snapshot(root)
            fresh = verify_host.local(root, "case-1")
            self.assertTrue(any("missing matching stop receipts" in note for note in fresh["pending"]))
            self.assertFalse(fresh["errors"])
            self.assertEqual(snapshot(root), before)
            text = root / ".swarm-it/runs/case-1/subExcel.md"
            text.write_bytes(b"changed")
            broken = verify_host.local(root, "case-1")
            self.assertFalse(broken["files"]["subExcel.md"])
            self.assertTrue(broken["errors"])
            self.assertEqual(text.read_bytes(), b"changed")
            install.run(root, uninstall=True, apply=True)
