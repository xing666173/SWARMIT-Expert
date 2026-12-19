"""Installed user commands, real loopback server and read-only discovery; all events are fixtures."""

import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

import bootstrap
from swarm_it import hooks

NAMES = ("task_plan.md", "findings.md", "progress.md", "subExcel.md")


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def record_hash(files):
    return fingerprint(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())


@unittest.skipUnless(os.environ.get("SWARM_IT_TEST_HOOK_REPLAY") == "1", "opt in to user shell replay")
class UserReplay(unittest.TestCase):
    """Use no credentials and start no Codex model turn. Never grant hook trust."""

    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        profile = base / "profile"
        self.root = base / "no project new chat"
        self.home = base / "user home & $literal"
        for folder in (profile, self.root, self.home, base / "tmp", profile / "roaming", profile / "local"):
            folder.mkdir()
        self.owner = "SYNTHETIC_USER_REPLAY"
        keep = {"PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "WINDIR"}
        self.env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        self.env.update(
            CODEX_HOME=str(self.home),
            HOME=str(profile),
            USERPROFILE=str(profile),
            LOCALAPPDATA=str(profile / "local"),
            APPDATA=str(profile / "roaming"),
            TMP=str(base / "tmp"),
            TEMP=str(base / "tmp"),
            CODEX_THREAD_ID=self.owner,
            CODEX_SESSION_ID=self.owner,
            PYTHONUTF8="1",
        )
        self.python = [sys.executable, "-I", "-S", "-B", "-X", "utf8"]
        self.invoke([*self.python, bootstrap.ROOT / "install_user.py", "--home", self.home, "--apply"])
        self.skill = self.home / "skills/swarm-it"
        self.groups = json.loads((self.home / "hooks.json").read_bytes())["hooks"]
        self.assertEqual(set(self.groups), set(hooks.EVENTS))
        self.run_name = "shell-fixture"
        self.directory = self.root / ".swarm-it-user/runs" / self.run_name
        self.shell = (
            [shutil.which("pwsh") or "powershell", "-NoProfile", "-NonInteractive", "-Command"]
            if os.name == "nt"
            else ["/bin/sh", "-c"]
        )

    def invoke(self, args, *, data=None, expected=0):
        result = subprocess.run(
            args,
            cwd=self.root,
            env=self.env,
            input=json.dumps(data).encode() if data is not None else b"",
            capture_output=True,
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(result.returncode, expected, result.stderr[:500])
        return result.stdout or result.stderr

    def cli(self, *args, expected=0):
        script = self.skill / "scripts/swarm.py"
        cmd = [*self.python, script, "--root", ".", "--run", self.run_name, *args]
        return json.loads(self.invoke(cmd, expected=expected))

    def event(self, name, **fields):
        payload = dict(cwd=str(self.root), session_id=self.owner, hook_event_name=name, turn_id="fixture")
        payload.update(fields)
        (group,) = self.groups[name]
        (handler,) = group["hooks"]
        self.assertEqual(handler["statusMessage"], hooks.USER_PREFIX + name)
        output = self.invoke([*self.shell, handler["command"]], data=payload)
        self.assertNotIn(b"PRIVATE_", output)
        return json.loads(output)

    def hashes(self):
        return {name: fingerprint((self.directory / name).read_bytes()) for name in NAMES}

    def board_state(self, url):
        parsed = urlsplit(url)
        self.assertEqual((parsed.scheme, parsed.hostname), ("http", "127.0.0.1"))
        self.assertRegex(parsed.path, r"^/[A-Za-z0-9_-]{32}/$")
        client = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5)
        try:
            client.request("GET", parsed.path + "state")
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            state = json.loads(response.read())
        finally:
            client.close()
        self.assertEqual(state["id"], self.run_name)
        return state

    def test_signed_handlers_board_and_untrusted_preflight(self):
        self.assertEqual(self.event("SessionStart", source="startup"), {})
        hint = self.event("UserPromptSubmit", prompt="$swarm-it PRIVATE_TEXT")
        self.assertIn(str(self.skill / "SKILL.md"), hint["hookSpecificOutput"]["additionalContext"])
        self.assertFalse(list(self.root.iterdir()))
        plan = self.skill / "assets/plan.example.json"
        initial = self.cli("init", plan, "--capacity", "1")
        self.assertEqual(Path(initial["directory"]), self.directory)
        self.assertEqual(self.cli("receipts"), [])
        self.assertEqual(self.cli("verify")["verified"], self.hashes())
        try:
            url = self.cli("board", "start")["url"]
            self.assertEqual(self.cli("board", "url")["url"], url)
            cold = self.board_state(url)
            self.replay_all()
            warm = self.board_state(url)
            self.assertGreater(warm["seq"], cold["seq"])
            self.assertEqual(warm["seq"], self.cli("verify")["seq"])
            with self.subTest(scope="codex-user-registration"):
                if not shutil.which("codex"):
                    self.skipTest("Codex binary absent; registration and preflight unverified")
                self.check_untrusted(url)
        finally:
            self.assertTrue(self.cli("board", "stop")["stopped"])
        self.assertFalse((self.directory / "board.url").exists())
        self.assertIn("error", self.cli("board", "url", expected=2))
        self.assertEqual(self.cli("verify")["verified"], self.hashes())
        self.assertNotIn(b"PRIVATE_", (self.root / ".swarm-it-user/control.sqlite3").read_bytes())
        for filename in NAMES:
            self.assertNotIn(b"PRIVATE_", (self.directory / filename).read_bytes())
        for folder in (".git", ".agents", ".codex", ".swarm-it"):
            self.assertFalse((self.root / folder).exists())

    def replay_all(self):
        schedule = [
            ("SessionStart", {"source": "startup"}),
            ("UserPromptSubmit", {"prompt": "PRIVATE_TEXT"}),
            ("PreToolUse", {"tool_name": "spawn_agent", "tool_input": "PRIVATE_ARGS"}),
            ("PreToolUse", {"tool_name": "exec_command"}),
            ("PermissionRequest", {"tool_name": "exec_command"}),
            ("PostToolUse", {"tool_name": "exec_command", "tool_response": "PRIVATE_RESULT"}),
            ("SubagentStart", {"agent_id": "fixture-child", "agent_type": "worker"}),
            ("SubagentStop", {"agent_id": "fixture-child", "last_assistant_message": "PRIVATE_ANSWER"}),
            ("PreCompact", {"trigger": "manual"}),
            ("PostCompact", {"trigger": "manual"}),
            ("SessionStart", {"source": "compact"}),
            ("Interrupt", {}),
            ("Stop", {"stop_hook_active": False}),
            ("SessionEnd", {"reason": "other"}),
        ]
        expected = {}
        counts = {}
        for name, fields in schedule:
            # A receipt reflects the entry read. The context reflects the committed state on return.
            expected[name] = record_hash(self.hashes())
            counts[name] = counts.get(name, 0) + 1
            output = self.event(name, **fields)
            if fields.get("tool_name") == "spawn_agent":
                self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")
            elif name in hooks.CONTEXT_EVENTS:
                context = output["hookSpecificOutput"]["additionalContext"]
                self.assertIn(self.run_name, context)
                files = self.hashes()
                self.assertIn(record_hash(files)[:16], context)
                self.assertIn(files["subExcel.md"][:16], context)
                if fields.get("source") == "compact":
                    self.assertIn("paused", context)
            else:
                self.assertNotIn("decision", output)
                self.assertNotIn("hookSpecificOutput", output)
        receipts = self.cli("receipts")
        self.assertEqual(len(receipts), 12)
        self.assertEqual({r["event"]: r["record_hash"] for r in receipts}, expected)
        self.assertEqual({r["event"]: r["count"] for r in receipts}, counts)

    def check_untrusted(self, url):
        # Discovery uses hooks/list and skills/list only. A synthetic receipt cannot grant trust.
        result = self.cli("preflight", expected=2)
        self.assertFalse(result["ok"])
        self.assertEqual(result["url"], url)
        self.assertFalse(result["not_observed"])
        registration = result["registration"]
        self.assertEqual(registration["scope"], "user")
        self.assertTrue(registration["skill"])
        self.assertFalse(registration["ok"])
        self.assertEqual(set(registration["hooks"]), set(hooks.EVENTS))
        for row in registration["hooks"].values():
            self.assertTrue(row["matches"])
            self.assertEqual(row["count"], 1)
            self.assertEqual(row["source"], "user")
            self.assertEqual(row["trust"], "untrusted")
            self.assertFalse(row["ok"])
        self.assertTrue(any("hooks" in issue for issue in result["issues"]))
        blocked = self.cli("reserve", "--slots", "1", expected=2)
        self.assertIn("hooks", blocked["error"])
        self.assertFalse(any(r.get("agent") for r in self.cli("status")["rows"]))
        audit = [*self.python, bootstrap.ROOT / "tools/verify_host.py", "--root", ".", "--user", "--json"]
        report = json.loads(self.invoke(audit, expected=2))
        self.assertEqual(report["code"], 2)
        self.assertFalse(report["ledger"]["errors"])
        self.assertTrue(all(report["ledger"]["files"].values()))
        events = report["ledger"]["events"]
        self.assertTrue(all(r["seq"] for r in events.values()))
        self.assertEqual(events["SessionStart"]["main"], 2)
        self.assertEqual(events["SubagentStop"]["child"], 1)
        self.assertNotIn(self.owner, repr(report))
