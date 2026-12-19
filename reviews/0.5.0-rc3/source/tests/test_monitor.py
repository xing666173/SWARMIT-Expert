"""Real SQLite transactions in a disposable run. Host identities and board are fixtures."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test_rc3_exchange_review import A, B, plan
import swarm
from swarm_it import board, controller, model, monitor, reading, runtime
from swarm_it.common import SwarmError, now
from swarm_it.records import plan_hash
from swarm_it.store import Store, principal


class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.owner = principal("main")
        self.home = self.store.directory("sample")
        s = model.initial("sample", plan(), 3)
        model.confirm(s, plan_hash(s["plan"]), "fixture")
        for row in model.reserve(s, 3):
            key = row["key"]
            model.start(s, key, "/root/" + key, principal(key))
        s["gates"].update(
            hooks="verified", inspected_at=now(), persistent="host", persistent_at=now(), board=True
        )
        reading.enable(s)
        self.store.create(s, self.owner)
        self.enterContext(patch.object(board, "live_url", return_value="fixture"))
        self.enterContext(patch.dict(os.environ, CODEX_SESSION_ID="main", CODEX_THREAD_ID="main"))
        self.parser = swarm.parser()
        for row in model.current(s):
            if row.get("subject"):
                key = row["key"]
                self.command("read", key, who=key)
        self.state = self.store.read("sample")
        self.hashes = self.store.verify(self.state)
        self.receipts()
        self.before = self.read()
        self.assertFalse(self.before["gate_issues"] or self.before["ready"] or self.before["checks"])
        self.cursor = self.before["cursor"]

    def command(self, *args, who="main"):
        cli = ["--root", str(self.store.root), "--run", "sample", *args]
        with patch.dict(os.environ, CODEX_THREAD_ID=who):
            return controller.execute(self.parser.parse_args(cli))

    def read(self, *args):
        return self.command("pulse", *args)

    def wait(self, seconds=10):
        monitor.wait(self.store, "sample", self.owner, self.cursor, seconds)

    def receipts(self):
        with self.store.connect() as db:
            for event in ("PreToolUse", "PostToolUse"):
                self.store.log_hook(db, self.state, self.hashes, event, self.owner)

    def submit(self):
        folder = self.home / model.lookup(self.state, A)["directory"]
        folder.mkdir(parents=True)
        (folder / "answer.txt").write_bytes(b"verified")
        self.command("submit", A, "--file", "answer.txt", "--evidence", "tested", who=A)

    def test_silent_submit_during_wait_wakes_for_review_and_refill(self):
        # Complete a separate writer in the first sleep. A held read transaction
        # prevents its commit, and a missed notification would cause a second sleep.
        with ThreadPoolExecutor(max_workers=1) as pool:

            def commit(_):
                pool.submit(self.submit).result(timeout=3)

            with patch.object(monitor, "sleep", side_effect=commit) as sleep:
                delta = self.read("--since", self.cursor, "--wait", "10")
                sleep.assert_called_once()
        self.assertEqual(delta["seq"], self.before["seq"] + 1)
        self.assertEqual(delta["rows"][0]["status"], "submitted")
        self.assertEqual(delta["actions"][0]["kind"], "review")
        self.assertTrue(delta["ready"])
        self.cursor = delta["cursor"]
        with patch.object(monitor, "sleep", side_effect=AssertionError("pending work")):
            self.wait()

    def test_routine_receipts_do_not_recheck_large_projections_or_extend_timeout(self):
        clock = [0.0]

        def tick(delay):
            clock[0] += delay
            self.receipts()

        with (
            patch.object(monitor, "monotonic", lambda: clock[0]),
            patch.object(monitor, "sleep", side_effect=tick),
            patch.object(self.store, "verify", wraps=self.store.verify) as verify,
        ):
            self.wait(3.25)
            self.assertEqual(clock[0], 3.25)
            verify.assert_called_once()
        self.assertFalse(self.read("--since", self.cursor)["changed"])

    def test_only_known_worker_note_waits_then_wakes_on_acceptance(self):
        mid = self.command("send", A, B, "Check units", who=A)["message"]["id"]
        self.command("read", B, "--delta", who=B)
        with patch.object(monitor, "sleep", side_effect=AssertionError("new message")):
            notice = self.read("--since", self.cursor, "--wait", "10")
        self.assertEqual(notice["actions"][0]["actor"], B)

        def accept(_):
            self.command("receipt", mid, "--accept", "Checked units", who=B)

        with patch.object(monitor, "sleep", side_effect=accept) as sleep:
            delta = self.read("--since", notice["cursor"], "--wait", "10")
            sleep.assert_called_once()
        self.assertEqual(delta["events"][0]["kind"], "receipt")
        self.assertEqual(delta["messages"], [])

    def test_known_worker_note_never_masks_corrections(self):
        self.command("send", A, B, "Check units", who=A)
        self.command("correct", A, "--instruction", "Fix units")
        self.cursor = self.read()["cursor"]
        with patch.object(monitor, "sleep", side_effect=AssertionError("correction pending")):
            self.wait()

    def test_known_worker_note_never_masks_owner_work(self):
        self.command("send", A, B, "Check units", who=A)
        self.command("send", A, "main", "Please advise", who=A)
        self.cursor = self.read()["cursor"]
        with patch.object(monitor, "sleep", side_effect=AssertionError("owner work pending")):
            self.wait()

    def test_known_worker_note_never_masks_external_file_check(self):
        folder = self.home / model.lookup(self.state, A)["directory"]
        folder.mkdir(parents=True)
        path = folder / "units.txt"
        path.write_bytes(b"cents")
        self.command("report", A, "--file", path.name, "--current", "units", "--next", "check", who=A)
        self.command("send", A, B, "Check units", who=A)
        path.write_bytes(b"dollars")
        notice = self.read()
        self.assertTrue(notice["checks"])
        self.cursor = notice["cursor"]
        with patch.object(monitor, "sleep", side_effect=AssertionError("file check pending")):
            self.wait()

    def test_commit_at_snapshot_boundary_is_not_lost_even_without_an_event(self):
        snapshot = monitor._idle

        def race(*args):
            idle = snapshot(*args)
            with self.store.edit("sample", owner=self.owner) as (s, *_):
                s["stale_after"] += 1
            return idle

        with patch.object(monitor, "_idle", side_effect=race), patch.object(monitor, "sleep") as sleep:
            self.wait()
            sleep.assert_called_once()
        delta = self.read("--since", self.cursor)
        self.assertEqual(delta["seq"], self.before["seq"] + 1)
        self.assertEqual(delta["events"], [])

    def test_new_stale_row_without_a_commit(self):
        stale = set()
        with (
            patch.object(runtime, "is_stale", side_effect=lambda s, r: r["key"] in stale),
            patch.object(monitor, "sleep", side_effect=lambda _: stale.add(A)) as sleep,
        ):
            self.wait()
            sleep.assert_called_once()
            delta = self.read("--since", self.cursor)
            self.assertEqual(delta["seq"], self.before["seq"])
            self.assertEqual(delta["stale"], [A])
            self.cursor = delta["cursor"]
            self.wait()
            sleep.assert_called_once()

    def test_deferred_fault_without_sql_write_wakes_and_stays_visible(self):
        clock = [0.0]

        def tick(delay):
            if not clock[0]:
                self.store.defer_fault("sample", self.owner, boundary=True, compact=False)
            clock[0] += delay

        with (
            patch.object(monitor, "monotonic", lambda: clock[0]),
            patch.object(monitor, "sleep", side_effect=tick),
        ):
            self.wait()
            self.assertLessEqual(clock[0], monitor._PROBE + monitor._POLL)
            self.assertGreater(clock[0], 0)
            delta = self.read("--since", self.cursor)
            self.assertEqual(delta["seq"], self.before["seq"])
            self.assertTrue(delta["gate_issues"])
            self.cursor = delta["cursor"]
            stopped = clock[0]
            self.wait()
            self.assertEqual(clock[0], stopped)

    def test_rebind_during_wait_cannot_return_new_owners_data(self):
        def replace(_):
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self.store.bind(db, "sample", principal("other"))
                db.commit()

        with patch.object(monitor, "sleep", side_effect=replace) as sleep:
            self.wait()
            sleep.assert_called_once()
        with self.assertRaisesRegex(SwarmError, "重新绑定"):
            self.read("--since", self.cursor)

    def test_periodic_check_detects_external_edit_without_overwriting_it(self):
        clock = [0.0]
        path = self.home / "progress.md"

        def tick(delay):
            if not clock[0]:
                path.write_bytes(b"manual change")
            clock[0] += delay

        with (
            patch.object(monitor, "monotonic", lambda: clock[0]),
            patch.object(monitor, "sleep", side_effect=tick),
        ):
            with self.assertRaisesRegex(SwarmError, "progress.md"):
                self.read("--since", self.cursor, "--wait", "20")
            self.assertEqual(clock[0], monitor._RECHECK)
        self.assertEqual(path.read_bytes(), b"manual change")

    def test_dirty_commit_is_recovered_only_by_final_checked_read(self):
        with patch.object(Store, "_flush", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.submit()
        with patch.object(monitor, "sleep", side_effect=AssertionError("dirty generation")):
            self.wait()
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT dirty FROM runs").fetchone(), (1,))
        self.assertEqual(self.read("--since", self.cursor)["rows"][0]["status"], "submitted")
        self.store.observed("sample", verify=True)

    def test_wait_bounds_invalid_cursor_and_already_advanced_sequence(self):
        for seconds in (-1, 121, float("nan"), float("inf"), True):
            with self.subTest(seconds=seconds), self.assertRaisesRegex(SwarmError, "--wait"):
                self.wait(seconds)
        self.cursor = None
        self.wait(0)
        with self.assertRaisesRegex(SwarmError, "--since"):
            self.wait(1)
        with patch.object(monitor, "sleep", side_effect=AssertionError("obsolete cursor")):
            self.cursor = "invalid"
            self.wait(120)
            self.cursor = self.before["cursor"]
            with self.store.edit("sample", owner=self.owner) as (s, *_):
                s["stale_after"] += 1  # A commit with no new event or pending action.
            self.wait()
            self.assertTrue(self.read("--since", self.cursor)["changed"])
