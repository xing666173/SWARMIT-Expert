"""Protocol tests, real command replay and a separately labeled Codex probe."""

import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401 - add the local skill package to sys.path
from swarm_it import codex, hooks


class HookFixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.root = self.base / "café path $(1+1) & 'quoted'"
        self.script = hooks.entrypoint(self.root)
        self.script.parent.mkdir(parents=True)
        self.script.write_text(
            "import json,sys\nprint(json.dumps({'argv':sys.argv,'event':json.load(sys.stdin)}))\n",
            encoding="utf-8",
        )
        self.skill = self.script.parent.parent / "SKILL.md"
        self.skill.write_text(
            "---\nname: swarm-it\ndescription: SWARM_IT discovery test fixture.\n---\nTest only.",
            encoding="utf-8",
        )
        self.generated = hooks.config(self.root)

    def event(self, name, **extra):
        return {
            "hook_event_name": name,
            "cwd": str(self.root),
            "session_id": "parent",
            "agent_id": "child",
            "turn_id": "turn",
            **extra,
        }


class HookTests(HookFixture):
    def test_merge_preserves_other_hooks_and_trust_indices(self):
        prior = {
            "description": "existing",
            "hooks": {
                "SessionStart": [
                    {"matcher": "resume", "hooks": [{"type": "command", "command": "existing"}]},
                ]
            },
        }
        before = copy.deepcopy(prior)
        merged = hooks.merge(prior, self.generated)
        self.assertEqual(prior, before)
        self.assertEqual(merged, hooks.merge(merged, self.generated))
        self.assertEqual(merged["description"], "existing")
        self.assertEqual(merged["hooks"]["SessionStart"][0], prior["hooks"]["SessionStart"][0])
        self.assertEqual(set(merged["hooks"]), set(hooks.EVENTS))
        for event, groups in self.generated["hooks"].items():
            handler = groups[0]["hooks"][0]
            self.assertFalse(handler.get("async"))
            if event in {"Interrupt", "SessionEnd"}:
                self.assertLessEqual(handler["timeout"], 3)

    def test_rejects_conflicts_without_mutating(self):
        changed = copy.deepcopy(self.generated)
        changed["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "replaced"
        duplicate = copy.deepcopy(self.generated)
        duplicate["hooks"]["SessionStart"] *= 2
        for data in (changed, duplicate, [], {"hooks": []}, {"hooks": {"Stop": {}}}):
            original = copy.deepcopy(data)
            with self.assertRaises(ValueError):
                hooks.merge(data, self.generated)
            self.assertEqual(original, data)

    def test_shell_replay_rejects_changed_package_before_entrypoint(self):
        # Real PowerShell or POSIX shell. No Codex lifecycle event is implied.
        shell = (
            [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command"]
            if os.name == "nt"
            else ["/bin/sh", "-c"]
        )
        helper = self.script.parent / "swarm_it" / "daemon" / "helper.py"
        helper.parent.mkdir(parents=True)
        helper.write_text("x = 1\n")
        original = hooks.config(self.root)
        command = original["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        event = self.event("SessionStart", source="compact")

        def execute():
            return subprocess.run(
                shell + [command],
                input=json.dumps(event).encode(),
                capture_output=True,
                timeout=10,
                cwd=self.base,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

        result = execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "argv": [str(self.script), "--root", str(self.root), "hook"],
                "event": event,
            },
        )
        helper.write_text("x = 2\n")
        self.assertNotEqual(original, hooks.config(self.root))
        result = execute()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b"argv", result.stdout)
        self.assertIn(b"integrity", result.stderr)

    def test_refuses_directory_links_inside_script_tree(self):
        target = self.base / "unrelated"
        target.mkdir()
        link = self.script.parent / "alias"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
        with self.assertRaises(ValueError):
            hooks.config(self.root)

    def test_event_allowlist_and_context_wire_shape(self):
        seen = []

        def record(root, event):
            self.assertEqual(root, self.root)
            seen.append(event)
            return {"context": "verified V2", "extra": "secret"}

        for name in hooks.EVENTS:
            event = self.event(
                name,
                prompt="secret",
                last_assistant_message="secret",
                transcript_path="secret",
                agent_transcript_path="secret",
                tool_input={"command": "secret"},
                tool_response="secret",
                parent_tool_use_id="nested",
                stop_hook_active=False,
            )
            output = hooks.handle(self.root, event, record)
            self.assertNotIn("secret", repr(seen[-1]) + repr(output))
            self.assertEqual(seen[-1]["agent_id"], "child")
            self.assertEqual(seen[-1]["parent_tool_use_id"], "nested")
            self.assertIs(seen[-1]["stop_hook_active"], False)
            if name in hooks.CONTEXT_EVENTS:
                self.assertEqual(
                    output,
                    {
                        "hookSpecificOutput": {
                            "hookEventName": name,
                            "additionalContext": "verified V2",
                        }
                    },
                )
            else:
                self.assertEqual(output, {})
        self.assertEqual(len(seen), len(hooks.EVENTS))

    def test_dispatch_failure_denies_without_disclosing_secrets(self):
        def broken(*_):
            raise RuntimeError("private path and prompt")

        for name in (
            "spawn_agent",
            "Agent",
            "collaboration.followup_task",
            "resume_agent",
            "collaborationspawn_agent",
            "collaborationfollowup_task",
            "multi_agent_v1resume_agent",
        ):
            result = hooks.handle(self.root, self.event("PreToolUse", tool_name=name), broken)
            self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertNotIn("continue", result)
            self.assertNotIn("private", repr(result))
        for tool in ("collaborationsend_message", "collaborationlist_agents", "mcp__other__spawn_agent"):
            self.assertFalse(hooks.is_dispatch(tool))
        for name in ("PermissionRequest", "SubagentStop", "Stop", "Interrupt", "PostToolUse"):
            result = hooks.handle(self.root, self.event(name), broken)
            self.assertEqual(set(result), {"systemMessage"})
        result = hooks.handle(self.root, self.event("PreCompact"), broken)
        self.assertIs(result["continue"], False)
        result = hooks.handle(self.root, self.event("PreToolUse", tool_name="Bash"), broken)
        self.assertEqual(set(result), {"systemMessage"})

    def test_ignores_foreign_or_unbound_run_and_rejects_corrupt_metadata(self):
        writes = []

        def inactive(_, event):
            writes.append(event)
            return None

        self.assertEqual(hooks.handle(self.root, self.event("Stop", cwd=str(self.base)), inactive), {})
        for payload in (
            self.event("Stop", session_id=""),
            self.event("SubagentStart", agent_id=None),
            self.event("UserPromptSubmit", turn_id={"bad": True}),
        ):
            self.assertIn("systemMessage", hooks.handle(self.root, payload, inactive))
        self.assertEqual(writes, [])
        self.assertEqual(hooks.handle(self.root, self.event("SessionStart"), inactive), {})
        self.assertEqual(len(writes), 1)
        with self.assertRaises(ValueError):
            hooks.handle(self.root, self.event("AfterAgent"), inactive)


class CodexProtocolTests(HookFixture):
    def metadata(self):
        rows = []
        for name, groups in self.generated["hooks"].items():
            spec = groups[0]["hooks"][0]
            rows.append(
                {
                    "eventName": name[0].lower() + name[1:],
                    "sourcePath": str(self.root / ".codex" / "hooks.json"),
                    "source": "project",
                    "handlerType": "command",
                    "async": False,
                    "command": spec["command"],
                    "statusMessage": spec["statusMessage"],
                    "timeoutSec": spec["timeout"],
                    "matcher": None,
                    "currentHash": "sha256:" + "a" * 64,
                    "enabled": True,
                    "isManaged": False,
                    "trustStatus": "trusted",
                }
            )
        common = {"cwd": str(self.root), "errors": []}
        return (
            {"userAgent": "swarm_it_check/0.178.0-alpha.5 (Windows)"},
            {"data": [{**common, "hooks": rows}]},
            {
                "data": [
                    {
                        **common,
                        "skills": [
                            {
                                "enabled": True,
                                "name": "swarm-it",
                                "scope": "repo",
                                "path": str(self.skill),
                            }
                        ],
                    }
                ]
            },
        )

    def inspect(self, *responses):
        with patch.object(codex, "_query", return_value=responses):
            return codex.inspect(self.root)

    def test_synthetic_catalog_and_exact_match(self):
        report = self.inspect(*self.metadata())
        self.assertTrue(report["ok"])
        self.assertEqual(report["version"], "0.178.0-alpha.5")
        self.assertTrue(all(h["ok"] for h in report["hooks"].values()))
        self.assertNotIn(str(self.root), str(report))

    def test_reports_host_version_not_probe_version(self):
        for agent, version in [
            ("Codex Desktop/0.178.0-alpha.5 (Windows x86_64) (swarm_it_check; 0.1.0)", "0.178.0-alpha.5"),
            ("codex_cli_rs/0.177.2 (Linux)", "0.177.2"),
            ("Codex Desktop (swarm_it_check; 0.1.0)", None),
            (None, None),
        ]:
            with self.subTest(agent=agent):
                _, configured, skills = self.metadata()
                report = self.inspect({"userAgent": agent}, configured, skills)
                self.assertTrue(report["ok"])
                self.assertEqual(report["version"], version)

    def test_drift_and_wrong_source_fail_closed(self):
        for key, wrong in [
            ("enabled", False),
            ("trustStatus", "modified"),
            ("trustStatus", "untrusted"),
            ("trustStatus", "managed"),
            ("currentHash", ""),
            ("sourcePath", "other"),
            ("source", "user"),
            ("isManaged", True),
            ("handlerType", "agent"),
            ("eventName", "stop"),
            ("async", True),
            ("matcher", "startup"),
            ("timeoutSec", 1),
            ("command", "private"),
            ("statusMessage", "private"),
        ]:
            with self.subTest(key=key, wrong=wrong):
                hello, configured, skills = self.metadata()
                configured["data"][0]["hooks"][0][key] = wrong
                report = self.inspect(hello, configured, skills)
                self.assertFalse(report["ok"])
                self.assertFalse(report["hooks"]["SessionStart"]["ok"])
                self.assertNotIn("private", str(report))
        hello, configured, skills = self.metadata()
        configured["data"][0]["hooks"] *= 2
        self.assertFalse(self.inspect(hello, configured, skills)["ok"])

    def test_skill_missing_disabled_shadowed_or_wrong_scope(self):
        for key, wrong in [("enabled", False), ("path", "other"), ("scope", "user")]:
            hello, configured, skills = self.metadata()
            skills["data"][0]["skills"][0][key] = wrong
            self.assertFalse(self.inspect(hello, configured, skills)["skill"])
        for copies in (0, 2):
            hello, configured, skills = self.metadata()
            skills["data"][0]["skills"] *= copies
            self.assertFalse(self.inspect(hello, configured, skills)["ok"])
        with patch.object(codex, "_query", side_effect=RuntimeError("do not leak")):
            report = codex.inspect(self.root)
            self.assertFalse(report["ok"])
            self.assertNotIn("do not leak", str(report))

    def test_handshake_has_no_write_or_approval_rpc(self):
        messages = [{"method": "configWarning"}]
        messages.extend({"id": i, "result": data} for i, data in enumerate(self.metadata(), 1))
        proc = SimpleNamespace(
            stdin=io.BytesIO(),
            stdout=io.BytesIO(b"".join(json.dumps(msg).encode() + b"\n" for msg in messages)),
        )
        self.assertEqual(codex._exchange(proc, self.root), self.metadata())
        sent = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        self.assertEqual(
            [req["method"] for req in sent],
            [
                "initialize",
                "initialized",
                "hooks/list",
                "skills/list",
            ],
        )
        self.assertTrue(sent[-1]["params"]["forceReload"])
        self.assertEqual(sent[-2]["params"]["cwds"], [str(self.root)])
        for message in ({"id": 1, "method": "prompt"}, {"id": 1, "error": "private"}, {"id": 5}):
            proc = SimpleNamespace(
                stdin=io.BytesIO(), stdout=io.BytesIO(json.dumps(message).encode() + b"\n")
            )
            with self.assertRaises(codex.ProtocolError):
                codex._exchange(proc, self.root)


@unittest.skipUnless(os.environ.get("SWARM_IT_TEST_CODEX") == "1", "opt in to local Codex probe")
class CodexDiscoveryIntegration(HookFixture):
    def test_real_codex_untrusted_profile(self):
        """No credentials, no trust edits, no model. Test the installed CLI parser."""
        home = self.base / "isolated"
        home.mkdir()
        (self.root / ".codex").mkdir()
        raw = json.dumps(self.generated)
        (home / "hooks.json").write_text(raw, encoding="utf-8")
        (self.root / ".codex" / "hooks.json").write_text(raw, encoding="utf-8")
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "WINDIR"}
        }
        env.update(CODEX_HOME=str(home), HOME=str(self.base), USERPROFILE=str(self.base))
        with patch.dict(os.environ, env, clear=True):
            report = codex.inspect(self.root)
            self.assertTrue(report["skill"], report["errors"])
            self.assertFalse(report["ok"])
            self.assertEqual(set(report["hooks"]), set(hooks.EVENTS))
            for row in report["hooks"].values():
                self.assertEqual(row["count"], 1)
                self.assertTrue(row["enabled"])
                self.assertEqual(row["source"], "user")
                self.assertEqual(row["trust"], "untrusted")
                self.assertIsNotNone(row["hash"])
            (home / "config.toml").write_text("[features]\nhooks = false\n", encoding="utf-8")
            disabled = codex.inspect(self.root)
            self.assertTrue(disabled["skill"])
            self.assertFalse(disabled["ok"])
            self.assertTrue(all(h["count"] == 0 for h in disabled["hooks"].values()))
