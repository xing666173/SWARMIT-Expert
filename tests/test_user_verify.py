"""Read-only user installation verification using synthetic registration and SQLite fixtures."""

from contextlib import closing, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
from test_review_recovery import verify_host
from swarm_it import model
from swarm_it.store import Store, principal


class UserVerification(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "new chat working directory"
        self.root.mkdir()
        self.home = base / "temp Codex"
        self.home.mkdir()
        self.enterContext(
            patch.dict(os.environ, CODEX_HOME=str(self.home), CODEX_THREAD_ID="fixture-user-owner")
        )
        self.registration = {"skill": True, "ok": True, "errors": [], "hooks": {}, "version": "fixture"}
        self.real_inspect = verify_host.codex.inspect
        self.probe = self.enterContext(
            patch.object(verify_host.codex, "inspect", return_value=self.registration)
        )

    def fixture(self, user=True):
        store = Store(self.root, user=user)
        store.create(model.intake("example", "private fixture goal"), principal())
        return store

    def cli(self, *args):
        argv = ["verify_host.py", "--root", str(self.root), "--user", *args]
        output = StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(output):
            code = verify_host.main()
        return code, output.getvalue()

    def test_lookup_user_binding_and_read_receipts_without_repair(self):
        store = self.fixture()
        with store.edit("example", owner=principal()) as (s, db, hashes, _):
            store.log_hook(db, s, hashes, "PreToolUse", principal())
        before = store.db.read_bytes()
        code, output = self.cli("--json")
        self.probe.assert_called_once_with(self.root, user_home=self.home)
        report = json.loads(output)
        self.assertEqual(code, 3)
        self.assertEqual(report["scope"], "user")
        self.assertEqual(report["ledger"]["events"]["PreToolUse"]["evidence"], "Current readback")
        self.assertEqual(report["ledger"]["events"]["PostToolUse"]["evidence"], "Not observed")
        self.assertNotIn("fixture-user-owner", output)
        self.assertNotIn("private fixture goal", output)
        self.assertEqual(before, store.db.read_bytes())
        self.assertFalse((self.root / ".swarm-it").exists())
        self.assertFalse((self.root / ".codex").exists())

    def test_user_option_never_falls_back_to_existing_project_ledger(self):
        self.fixture(user=False)
        result = verify_host.check(self.root, "example")
        self.probe.assert_called_once_with(self.root)
        self.assertEqual(result["code"], 3)
        code, output = self.cli("--run", "example", "--json")
        self.assertEqual(code, 2)
        self.assertIsNone(json.loads(output)["ledger"])
        self.assertFalse((self.root / ".swarm-it-user").exists())

    def test_user_receipts_are_not_evidence_for_a_different_home(self):
        store = self.fixture()
        other = self.home.parent / "new Codex"
        other.mkdir()
        before = store.db.read_bytes()
        with patch.dict(os.environ, CODEX_HOME=str(other)):
            report = verify_host.check(self.root, "example", user=True)
        self.assertEqual(report["code"], 2)
        self.assertIn("index", str(report["errors"]))
        self.assertFalse(list(other.iterdir()))
        self.assertEqual(before, store.db.read_bytes())
        self.assertEqual(verify_host.check(self.root, "example", user=True)["code"], 3)

    def test_missing_binding_requires_explicit_repair_and_new_receipts(self):
        store = self.fixture()
        with store.edit("example", owner=principal()) as (s, db, hashes, _):
            store.log_hook(db, s, hashes, "PostToolUse", principal())
        (marker,) = (store.base / "bindings").iterdir()
        marker.unlink()
        result = verify_host.check(self.root, "example", user=True)
        self.assertEqual(result["code"], 2)
        self.assertIn("recover --preserve", str(result["errors"]))
        self.assertFalse(marker.exists())
        store.repair("example", principal())
        report = verify_host.check(self.root, "example", user=True)
        self.assertEqual(report["code"], 3)
        self.assertEqual(report["ledger"]["events"]["PostToolUse"]["evidence"], "Not observed")

    def test_nested_workspaces_reject_duplicate_binding_but_allow_released_parent(self):
        self.fixture()
        parent = Store(self.root.parent, user=True)
        parent.create(model.intake("parent", "parent task"), principal())
        original = parent.db.read_bytes()
        with patch.object(Store, "connect", side_effect=AssertionError("unexpected writable connection")):
            conflict = verify_host.check(self.root, "example", user=True)
        self.assertEqual(conflict["code"], 2)
        self.assertIn("conflict", str(conflict["errors"]))
        self.assertEqual(original, parent.db.read_bytes())
        with parent.connect() as db:
            parent.bind(db, "parent", None)
        released = verify_host.check(self.root, "example", user=True)
        self.assertEqual(released["code"], 3)

    def test_damaged_parent_marker_fails_the_same_way_as_live_routing(self):
        self.fixture()
        parent = Store(self.root.parent, user=True)
        parent.create(model.intake("parent", "parent task"), principal())
        (marker,) = (parent.base / "sessions").iterdir()
        marker.unlink()
        report = verify_host.check(self.root, "example", user=True)
        self.assertEqual(report["code"], 2)
        self.assertIn("corrupt", str(report["errors"]))
        self.assertFalse(marker.exists())

    def test_untrusted_user_registration_is_blocking(self):
        self.fixture()
        self.registration.update(
            ok=False,
            hooks={
                "Stop": {"matches": True, "enabled": True, "count": 1, "ok": False, "trust": "untrusted"}
            },
        )
        code, output = self.cli("--run", "example")
        self.assertEqual(code, 2)
        self.assertIn("user", output)
        self.assertIn("Stop | untrusted", output)
        self.assertIn("Blocked", output)

    def test_discovery_checks_user_code_without_executing_it(self):
        self.fixture()
        entry = verify_host.hooks.user_entry(self.home)
        entry.parent.mkdir(parents=True)
        entry.write_text("raise SystemExit('installed code was run')", encoding="utf-8")
        skill = entry.parent.parent / "SKILL.md"
        skill.write_text("fixture", encoding="utf-8")
        row = {"name": "swarm-it", "path": str(skill), "enabled": True, "scope": "user"}
        cwd = str(self.root)
        rpc = (
            {"userAgent": "fixture/1.0.0"},
            {"data": [{"cwd": cwd, "hooks": [], "errors": []}]},
            {"data": [{"cwd": cwd, "skills": [row], "errors": []}]},
        )
        with (
            patch.object(verify_host.codex, "inspect", self.real_inspect),
            patch.object(verify_host.codex, "_query", return_value=rpc) as query,
        ):
            code, output = self.cli("--json")
        query.assert_called_once()
        self.assertEqual(code, 2)
        report = json.loads(output)
        self.assertTrue(report["registration"]["skill"])
        self.assertFalse(report["registration"]["ok"])
        self.assertNotIn(str(skill), output)

    def test_same_run_name_cannot_mask_user_projection_damage(self):
        self.fixture(user=False)
        store = self.fixture()
        target = store.directory("example") / "subExcel.md"
        target.write_bytes(b"external edit")
        original = store.db.read_bytes()
        result = verify_host.check(self.root, "example", user=True)
        self.assertEqual(result["code"], 2)
        self.assertFalse(result["ledger"]["files"]["subExcel.md"])
        self.assertTrue(verify_host.local(self.root, "example")["files"]["subExcel.md"])
        self.assertEqual(store.db.read_bytes(), original)
        self.assertEqual(target.read_bytes(), b"external edit")

    def test_same_session_on_both_ledgers_is_an_independent_error(self):
        self.fixture(user=False)
        self.fixture()
        result = verify_host.check(self.root, "example", user=True)
        self.assertEqual(result["code"], 2)
        self.assertIn("also bound", str(result["errors"]))

    def test_sidecars_checked_only_for_the_selected_ledger(self):
        with patch.dict(os.environ, CODEX_THREAD_ID="other-project-owner"):
            project = self.fixture(user=False)
        user = self.fixture()
        project.db.with_name("control.sqlite3-journal").touch()
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = user.db.with_name(user.db.name + suffix)
                sidecar.write_bytes(b"preserve")
                report = verify_host.check(self.root, "example", user=True)
                self.assertEqual(report["code"], 2)
                self.assertIsNone(report["ledger"])
                self.assertIn("journal", str(report["errors"]))
                self.assertEqual(sidecar.read_bytes(), b"preserve")
                sidecar.unlink()
                self.assertEqual(verify_host.check(self.root, "example", user=True)["code"], 3)

    def test_wal_mode_cannot_create_sidecars_during_read_only_check(self):
        for user in (False, True):
            with self.subTest(user=user):
                store = self.fixture(user=user)
                with closing(sqlite3.connect(store.db)) as db:
                    self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
                before = set(store.base.iterdir())
                report = verify_host.check(self.root, "example", user=user)
                self.assertEqual(before, set(store.base.iterdir()))
                self.assertEqual(report["code"], 2)
                self.assertIsNone(report["ledger"])
                self.assertIn("journal", str(report["errors"]))
