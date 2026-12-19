"""Disposable workspaces. The command runs for real, stdin events and trusted catalog are fixtures."""

import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_hooks
from swarm_it import codex, hooks, records, user_routes
from swarm_it.store import Store, principal
from test_user_install import user


class UserScope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "user Home"
        self.home.mkdir()
        self.root = self.base / "no project working folder"
        self.root.mkdir()
        user.run(self.home, apply=True)
        self.script = hooks.user_entry(self.home)
        self.env = dict(os.environ, CODEX_HOME=str(self.home))
        self.env.pop("CODEX_SESSION_ID", None)
        self.env.pop("CODEX_THREAD_ID", None)
        self.commands = json.loads((self.home / "hooks.json").read_bytes())["hooks"]
        self.store = Store(self.root, user=True)

    def call(self, *args, cwd=None, session="A", expect=0, root=None, script=None):
        cwd = cwd or self.root
        env = self.env.copy()
        if session:
            env["CODEX_THREAD_ID"] = session
        cmd = [
            sys.executable,
            "-I",
            "-B",
            "-S",
            "-X",
            "utf8",
            str(script or self.script),
            "--root",
            str(root or cwd),
            "--run",
            "same",
            *args,
        ]
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=35)
        self.assertEqual(r.returncode, expect, (r.stdout, r.stderr))
        return json.loads(r.stdout or r.stderr)

    def event(self, name="PreToolUse", *, session="A", cwd=None, actual=False, raw_cwd=None, **extras):
        cwd = cwd or self.root
        value = dict(
            session_id=session, cwd=raw_cwd or str(cwd), hook_event_name=name, tool_name="exec_command"
        )
        value.update(extras)
        if actual:
            command = self.commands[name][0]["hooks"][0]["command"]
            cmd = (
                [shutil.which("pwsh") or "powershell", "-NoProfile", "-NonInteractive", "-Command", command]
                if os.name == "nt"
                else ["/bin/sh", "-c", command]
            )
        else:
            cmd = [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                str(self.script),
                "--root",
                str(self.home),
                "user-hook",
            ]
        p = subprocess.run(
            cmd, input=json.dumps(value).encode(), capture_output=True, cwd=cwd, env=self.env, timeout=15
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def begin(self, **kwargs):
        return self.call("intake", "--goal", "isolated test", **kwargs)

    def test_user_hook_does_nothing_until_explicit_request_or_binding(self):
        self.assertEqual(self.event("PreCompact", actual=True), {})
        for prompt in ("plain", "ask $swarm-it", "$swarm-it-more", "[$swarm-it](project/SKILL.md)"):
            self.assertEqual(self.event("UserPromptSubmit", prompt=prompt), {})
        out = self.event("UserPromptSubmit", prompt="$swarm-it secret sample", actual=True)
        message = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn(
            "Keep the current entry point if the run is bound, a path was selected, or the skill instructions are loaded",
            message,
        )
        self.assertIn("Otherwise, read the entire user skill", message)
        self.assertIn(str(self.script.parent.parent / "SKILL.md"), message)
        self.assertNotIn("secret sample", message)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_broken_unrelated_ledger_never_blocks_foreign_session(self):
        self.store.base.mkdir()
        self.store.db.write_bytes(b"not a database")
        for name in hooks.EVENTS:
            self.assertEqual(self.event(name, session="unrelated", tool_name="spawn_agent"), {})
        self.assertEqual(list(self.store.base.iterdir()), [self.store.db])
        self.assertEqual(self.store.db.read_bytes(), b"not a database")

    def test_real_command_with_synthetic_input_and_private_ledger(self):
        report = self.begin()
        run = Path(report["directory"])
        self.assertEqual(run, self.root / ".swarm-it-user/runs/same")
        self.assertTrue(all((run / filename).is_file() for filename in records.NAMES))
        for folder in (".agents", ".codex", ".swarm-it"):
            self.assertFalse((self.root / folder).exists())
        self.assertEqual(self.event(session="unknown"), {})
        r = self.event(actual=True, tool_input={"text": "secret-marker"})
        self.assertIn("same", r["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn(b"secret-marker", self.store.db.read_bytes())
        self.event("PostToolUse", actual=True)
        self.assertEqual({r["event"] for r in self.call("receipts")}, {"PreToolUse", "PostToolUse"})
        self.assertEqual(len(self.call("verify")["verified"]), 4)
        self.assertIn("error", self.call("init", "none", "--capacity", "2", session=None, expect=2))

    def test_subfolder_child_receipt_and_sibling_isolation(self):
        self.begin()
        child = self.root / "child"
        child.mkdir()
        self.event("SubagentStart", cwd=child, agent_id="child")
        self.assertEqual(self.event(cwd=self.base), {})
        self.assertEqual(self.event(cwd=child, session="child"), {})
        self.assertEqual(self.event(cwd=child, **{"session_id": "B"}), {})
        recs = self.call("receipts")
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["subject"], principal("child")[:16])
        self.assertIn("parent", self.begin(cwd=child, expect=2)["error"])

    def test_two_workspaces_same_run_id_and_concurrent_writers(self):
        other = self.base / "Git project"
        other.mkdir()
        (other / ".git").mkdir()
        self.begin()
        self.begin(cwd=other, session="B")
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [
                pool.submit(self.event, cwd=d, session=ident)
                for d in (self.root, other)
                for ident in ("A", "B")
                for _ in range(2)
            ]
            for job in jobs:
                job.result()
        for root, actor in ((self.root, "A"), (other, "B")):
            (rec,) = self.call("receipts", cwd=root, session=actor)
            self.assertEqual((rec["count"], rec["subject"]), (2, principal(actor)[:16]))
            self.assertEqual(len(self.call("verify", cwd=root, session=actor)["verified"]), 4)

    def test_loss_and_repair_of_index_requires_new_receipts(self):
        self.begin()
        self.event()
        self.event("PostToolUse")
        (index,) = (self.store.base / "bindings").iterdir()
        index.unlink()
        self.assertEqual(
            self.event(tool_name="spawn_agent")["hookSpecificOutput"]["permissionDecision"], "deny"
        )
        self.call("recover", "--preserve")
        self.assertTrue(index.exists())
        self.assertEqual(self.call("receipts"), [])
        self.event()
        self.assertEqual(len(self.call("receipts")), 1)

    def test_binding_takeover_no_old_or_unbound_callbacks(self):
        self.begin()
        self.event()
        self.call("bind", "--takeover", "--evidence", "synthetic", session="B")
        self.assertEqual(len(list((self.store.base / "bindings").iterdir())), 1)
        self.assertIn("hookSpecificOutput", self.event("UserPromptSubmit", prompt="$swarm-it redo"))
        self.assertEqual(self.event(), {})
        self.event(session="B")
        (rec,) = self.call("receipts", session="B")
        self.assertEqual(rec["subject"], principal("B")[:16])
        self.call("unbind", session="B")
        self.assertEqual(list((self.store.base / "bindings").iterdir()), [])
        self.assertEqual(self.event(session="B"), {})
        self.assertEqual(self.call("receipts"), [])

    def test_same_session_cannot_own_both_scopes(self):
        user.installer.run(self.root, apply=True)
        local = hooks.entrypoint(self.root)
        self.begin(session="A")
        self.assertIn("another", self.begin(session="A", script=local, expect=2)["error"])
        self.call("unbind")
        self.begin(session="A", script=local)
        self.assertIn("another", self.call("bind", "--evidence", "fixture", expect=2)["error"])
        self.assertEqual(self.event(), {})

    def test_old_version_binds_after_user_version(self):
        self.begin()
        from swarm_it import model

        # Simulate a pre-user-scope release whose binder doesn't know about this installation.
        Store(self.root).create(model.intake("old", "fixture"), principal("A"))
        with patch.dict(os.environ, self.env):
            self.assertFalse(self.store.routed(principal("A")))
        answer = self.event(tool_name="spawn_agent")
        self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.call("receipts"), [])

    def test_compaction_and_child_role_isolation(self):
        self.begin()
        self.event("PreCompact", trigger="manual")
        self.event("PostCompact", trigger="manual")
        reply = self.event("SessionStart", source="compact")
        self.assertIn("same", reply["hookSpecificOutput"]["additionalContext"])
        self.assertFalse(self.call("status").get("awaiting_readback"))
        self.assertEqual(len(self.call("verify")["verified"]), 4)
        self.assertEqual(self.event("PreToolUse", session="other", tool_name="spawn_agent"), {})

    def test_project_hook_and_user_hook_have_independent_owners(self):
        user.installer.run(self.root, apply=True)
        local = hooks.entrypoint(self.root)
        self.begin(session="A")
        self.begin(session="B", script=local)
        for session in ("A", "B"):
            self.event(session=session)
            msg = json.dumps(
                dict(
                    session_id=session,
                    hook_event_name="PreToolUse",
                    tool_name="exec_command",
                    cwd=str(self.root),
                )
            ).encode()
            r = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(local), "--root", ".", "hook"],
                input=msg,
                capture_output=True,
                cwd=self.root,
                env=self.env,
                timeout=10,
            )
            self.assertEqual(r.returncode, 0)
        for store, actor in [(Store(self.root), "B"), (self.store, "A")]:
            (rec,) = store.receipts("same")
            self.assertEqual((rec["subject"], rec["count"]), (principal(actor), 1))

    @unittest.skipUnless(os.name == "nt", "Windows extended drive paths")
    def test_windows_cwd_prefix_keeps_only_local_receipts(self):
        self.begin()
        self.event("PreToolUse", raw_cwd="\\\\?\\" + str(self.root))
        self.event("PreToolUse", raw_cwd="\\\\?\\" + str(self.home))
        self.event("PreToolUse", raw_cwd="\\\\?\\UNC\\server\\share")
        (rec,) = self.call("receipts")
        self.assertEqual(rec["count"], 1)

    def test_foreign_payload_cannot_select_workspace(self):
        self.begin()
        with patch.object(hooks, "installed_user", return_value=True), patch.dict(os.environ, self.env):
            msg = dict(session_id="A", hook_event_name="PreToolUse", cwd=str(self.root))
            self.assertEqual(user_routes.handle(self.home, msg, lambda *_: self.fail()), {})
        self.assertEqual(self.call("receipts"), [])

    def test_mismatched_home_never_uses_project_ledger(self):
        self.env["CODEX_HOME"] = str(self.root)
        self.assertIn("CODEX_HOME", self.begin(expect=2)["error"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_marker_refuses_dispatch(self):
        self.begin()
        (index,) = (self.store.base / "bindings").iterdir()
        index.write_bytes(b"damaged")
        self.assertFalse(self.store.routed(principal("A")))
        self.assertEqual(
            self.event(tool_name="spawn_agent")["hookSpecificOutput"]["permissionDecision"], "deny"
        )
        self.assertEqual(self.event(session="other", tool_name="spawn_agent"), {})

    def test_unreadable_index_still_detected_by_other_sentinel(self):
        self.begin()
        original = user_routes.safe
        for folder in ("bindings", "sessions"):

            def inaccessible(root, relative, folder=folder):
                if root == self.root and relative.startswith(f".swarm-it-user/{folder}/"):
                    raise PermissionError("unavailable")
                return original(root, relative)

            with patch.dict(os.environ, self.env), patch.object(user_routes, "safe", inaccessible):
                with self.assertRaisesRegex(ValueError, "index is corrupt"):
                    user_routes.route(self.root, principal("A"))
                self.assertIsNone(user_routes.route(self.root, principal("unrelated")))

    def test_two_nested_bindings_latch_both(self):
        nested = self.root / "nested"
        nested.mkdir()
        self.begin(cwd=nested)
        self.event(cwd=nested)
        self.begin()
        self.event()
        blocked = self.event(cwd=nested, tool_name="spawn_agent")
        self.assertEqual(blocked["hookSpecificOutput"]["permissionDecision"], "deny")
        for folder in (self.root, nested):
            self.assertEqual(self.call("receipts", cwd=folder), [])
            self.assertEqual(self.call("status", cwd=folder)["gates"]["hooks"], "blocked")

    def test_scoped_discovery_with_same_name(self):
        fixture = test_hooks.CodexProtocolTests()
        fixture.root, fixture.skill = self.root, self.script.parent.parent / "SKILL.md"
        fixture.generated = hooks.user_config(self.home)
        hello, catalog, skills = fixture.metadata()
        for row in catalog["data"][0]["hooks"]:
            row.update(source="user", sourcePath=str(self.home / "hooks.json"))
        entries = skills["data"][0]["skills"]
        entries[0].update(scope="user", path=str(fixture.skill))
        entries.append(
            dict(
                name="swarm-it",
                scope="repo",
                enabled=True,
                path=str(self.root / ".agents/skills/swarm-it/SKILL.md"),
            )
        )
        with (
            patch.dict(os.environ, self.env),
            patch.object(codex, "_query", return_value=(hello, catalog, skills)),
        ):

            def inspect():
                return codex.inspect(self.root, user_home=self.home)

            self.assertTrue(inspect()["ok"])
            self.assertEqual(inspect()["other_scope"], 1)
            entries.append(entries[0])
            self.assertFalse(inspect()["skill"])
            entries.pop()
            hook = catalog["data"][0]["hooks"][0]
            for key, bad in (
                ("trustStatus", "untrusted"),
                ("source", "project"),
                ("sourcePath", str(self.root / ".codex/hooks.json")),
                ("enabled", False),
            ):
                before = hook[key]
                hook[key] = bad
                self.assertFalse(inspect()["ok"])
                hook[key] = before
