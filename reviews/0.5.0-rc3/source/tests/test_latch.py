"""Interleave real SQLite writes with synthetic callbacks before a dispatch returns."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_r2_userflow
import test_review_recovery
import test_store
from swarm_it import board, hooks, model, runtime, store


class DispatchReadback(unittest.TestCase):
    def setUp(self):
        self.session = test_r2_userflow.SessionRecovery()
        self.addCleanup(self.session.doCleanups)
        self.session.setUp()
        self.cmd = self.session.cmd
        self.db = self.session.flow.db
        self.root = self.session.flow.fixture.root
        (order,) = self.cmd("reserve", "--slots", "1")["dispatch"]
        self.key = order["key"]

    def fire(self, kind, **fields):
        event = dict(hook_event_name=kind, session_id="synthetic-owner", cwd=str(self.root), **fields)
        return hooks.handle(self.root, event, runtime.callback)

    def dispatch(self, tool="spawn_agent"):
        return self.fire("PreToolUse", tool_name="collaboration." + tool)["hookSpecificOutput"]

    def before_readback(self, action, tool="spawn_agent"):
        checked = store.Store.checked
        actions = [action]

        def interleave(ledger, *args, **kwargs):
            if actions:
                actions.pop()()
            return checked(ledger, *args, **kwargs)

        with patch.object(store.Store, "checked", interleave):
            result = self.dispatch(tool)
        self.assertFalse(actions)
        return result

    def test_busy_interrupt_during_grant_projection_vetoes_spawn_and_keeps_uncertain_slot(self):
        publish = store.Store._publish
        interrupts = []

        def interleave(ledger, *args, **kwargs):
            if not interrupts:
                # The grant is committed. The projection still holds BEGIN IMMEDIATE.
                interrupts.append(self.fire("Interrupt"))
            return publish(ledger, *args, **kwargs)

        with patch.object(store.Store, "_publish", interleave):
            result = self.dispatch()
        self.assertIn("systemMessage", interrupts[0])
        self.assertEqual(list(self.db._pending(test_store.RUN, test_store.OWNER).values()), ["boundary"])
        self.assertEqual(result.get("permissionDecision"), "deny")
        self.assertFalse(self.cmd("preflight")["ok"])
        state = self.cmd("status")
        self.assertEqual(state["phase"], "paused")
        self.assertEqual(state["rows"][0]["status"], "reserved")
        self.assertTrue(state["rows"][0]["permitted"])
        self.assertEqual(sum(e["kind"] == "hook_failure" for e in state["events"]), 1)
        self.cmd("stop", self.key, "--reason", "verified the denied tool did not launch")
        self.session.credentials()
        self.cmd("resume", "--evidence", "checked interrupted dispatch")
        self.cmd("retry", self.key, "--reason", "reconciled the first round")
        self.assertEqual(self.cmd("watch")["ready"], ["T-A-2"])

    def test_sqlite_fault_without_sequence_change_vetoes_followup(self):
        def fail_readback():
            self.db.log_fault(test_store.RUN, test_store.OWNER, "Interrupt", boundary=True)

        result = self.before_readback(fail_readback, "followup_task")
        state = self.cmd("status")
        self.assertEqual(state["rows"][0]["dispatch_seq"], state["seq"])
        self.assertEqual(state["gates"]["hooks"], "blocked")
        self.assertFalse(self.db._pending(test_store.RUN, test_store.OWNER))
        self.assertEqual(result.get("permissionDecision"), "deny")

    def test_a_new_permit_cannot_replace_the_original_one(self):
        replacements = []

        def replace_grant():
            self.cmd("stop", self.key, "--reason", "first launch retired")
            self.cmd("retry", self.key, "--reason", "new worker")
            self.cmd("reserve", "--slots", "1")
            replacements.append(self.dispatch())

        result = self.before_readback(replace_grant)
        self.assertIn("additionalContext", replacements[0])
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "verified")
        self.assertEqual(result.get("permissionDecision"), "deny")

    def test_later_progress_preserves_the_last_granted_slot(self):
        result = self.before_readback(
            lambda: self.cmd("finding", "check", "independent observation"), "followup_task"
        )
        state = self.cmd("status")
        self.assertGreater(state["seq"], state["rows"][0]["dispatch_seq"])
        self.assertNotIn("permissionDecision", result)
        self.assertIn(f'"rev":{state["seq"]}', result["additionalContext"])

    def test_parallel_grant_consuming_the_last_slot_does_not_veto_the_first(self):
        self.cmd("pause", "--reason", "add another variant")
        plan = self.cmd("status")["plan"]
        variants = plan["tasks"][0]["variants"]
        variants.append(dict(variants[0], id="B"))
        plan["version"] = "V2"
        path = self.root / "plan.json"
        path.write_text(json.dumps(plan), "utf-8")
        revised = self.cmd("revise", str(path), "--reason", "parallel options")
        self.cmd("confirm", revised["fingerprint"], "--evidence", "fixture approval")
        self.cmd("reserve", "--slots", "2")
        peers = []
        result = self.before_readback(lambda: peers.append(self.dispatch("followup_task")))
        self.assertIn("additionalContext", peers[0])
        self.assertIn("additionalContext", result)
        slots = [r for r in self.cmd("status")["rows"] if r["status"] == "reserved"]
        self.assertEqual({r["dispatch_kind"] for r in slots}, {"spawn", "followup"})
        self.assertEqual(len({r["dispatch_seq"] for r in slots}), 2)

    def test_expired_tool_readback_vetoes_an_otherwise_valid_grant(self):
        def expire():
            with self.db.connect() as db:
                db.execute("UPDATE receipts SET at='2020-01-01T00:00:00+00:00' WHERE event='PostToolUse'")

        result = self.before_readback(expire)
        self.assertEqual(result.get("permissionDecision"), "deny")

    def test_replaced_viewer_vetoes_the_grant(self):
        def switch():
            self.enterContext(patch.object(board, "_marker", return_value=None))

        result = self.before_readback(switch)
        self.assertEqual(result.get("permissionDecision"), "deny")

    def startup_with_io_error(self, root):
        actual = Path.lstat
        failures = []

        def interrupt(path):
            if not failures and path == root / ".swarm-it" / "control.sqlite3":
                failures.append(path)
                raise PermissionError("transient database path failure")
            return actual(path)

        event = dict(
            hook_event_name="SessionStart", session_id="synthetic-owner", cwd=str(root), source="resume"
        )
        with patch.object(Path, "lstat", interrupt):
            self.assertIn("systemMessage", hooks.handle(root, event, runtime.callback))
        self.assertEqual(len(failures), 1)

    def test_initial_path_failure_still_blocks_a_bound_session(self):
        self.startup_with_io_error(self.root)
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "blocked")
        self.assertEqual(self.dispatch().get("permissionDecision"), "deny")
        self.assertEqual(self.cmd("status")["phase"], "paused")

    def test_initial_path_failure_creates_nothing_in_an_uninitialized_project(self):
        root = self.root / "empty"
        root.mkdir()
        self.startup_with_io_error(root)
        self.assertEqual(list(root.iterdir()), [])


class MarkerOwnership(unittest.TestCase):
    def setUp(self):
        self.flow = test_review_recovery.RecoveryTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.cmd
        self.db = self.flow.db

    def unbound_compact(self):
        root = self.flow.fixture.root
        event = dict(
            hook_event_name="SessionStart", session_id="different-owner", cwd=str(root), source="compact"
        )
        with self.db.connect() as writer:
            writer.execute("BEGIN EXCLUSIVE")
            with patch.object(runtime, "Store", return_value=store.Store(root, timeout=0)):
                self.assertIn("systemMessage", hooks.handle(root, event, runtime.callback))
        self.assertIsNone(self.db.lookup(test_store.OTHER))
        (marker,) = self.db._pending(test_store.RUN, test_store.OTHER)
        self.assertTrue(marker.name.startswith("unknown.compact."))
        return marker

    def test_unbound_compaction_cannot_pause_a_future_project_run(self):
        marker = self.unbound_compact()
        state = dict(test_store.state(), id="new-run")
        with self.assertRaises(KeyError):
            self.db.create(dict(state, plan={}), test_store.OTHER)
        self.assertTrue(marker.exists())
        self.assertIsNone(self.db.lookup(test_store.OTHER))
        self.db.create(state, test_store.OTHER)
        with self.db.edit("new-run", owner=test_store.OTHER) as (current, *_):
            self.assertEqual(current["phase"], "draft")
            self.assertNotIn("compact_error", current)
        self.assertFalse(marker.exists())

    def test_failed_takeover_preserves_marker_and_retry_discards_only_prebinding_failure(self):
        marker = self.unbound_compact()
        with (
            patch.object(model, "pause", side_effect=OSError("aborted takeover")),
            self.assertRaises(OSError),
        ):
            self.flow.takeover()
        self.assertTrue(marker.exists())
        self.assertEqual(self.db.owner(test_store.RUN), test_store.OWNER)
        pause = model.pause

        def new_fault(*args):
            self.db.defer_fault(None, test_store.OTHER, boundary=False, compact=False)
            return pause(*args)

        with patch.object(model, "pause", new_fault):
            self.flow.takeover()
        self.assertFalse(marker.exists())
        state = self.cmd("status", actor="different-owner")
        self.assertEqual(state["gates"]["hooks"], "blocked")
        result = self.cmd("finding", "check", "verify the new binding", actor="different-owner")
        self.assertEqual(result["phase"], "paused")
        self.assertNotIn("compact_error", self.cmd("status", actor="different-owner"))

    def test_second_writer_before_marker_removal_records_one_failure(self):
        self.db.defer_fault(test_store.RUN, test_store.OWNER, boundary=True, compact=False)
        retire = store.Store._retire
        writes = []

        def delay(pending):
            if not writes:
                writes.append(True)
                self.cmd("finding", "check", "second writer")
            retire(pending)

        with patch.object(store.Store, "_retire", staticmethod(delay)):
            self.cmd("finding", "check", "first writer")
        state = self.cmd("status")
        self.assertEqual(len(state["findings"]), 2)
        self.assertEqual(sum(e["kind"] == "hook_failure" for e in state["events"]), 1)

    def test_retained_marker_cannot_hide_new_failures_or_prevent_recovery(self):
        with patch.object(store.Store, "_retire", return_value=None):
            for count in (1, 2):
                self.db.defer_fault(test_store.RUN, test_store.OWNER, boundary=False, compact=False)
                with self.assertRaisesRegex(RuntimeError, "rollback"):
                    with self.db.edit(test_store.RUN, owner=test_store.OWNER):
                        raise RuntimeError("rollback")
                self.assertEqual(self.cmd("status")["gates"]["hooks"], "blocked")
                self.cmd("finding", "check", "consume")
                self.cmd("finding", "check", "new progress")
                events = self.cmd("status")["events"]
                self.assertEqual(sum(e["kind"] == "hook_failure" for e in events), count)
        self.cmd("finding", "check", "cleanup")
        self.assertFalse(self.db._pending(test_store.RUN, test_store.OWNER))

    def test_listed_marker_cannot_be_retired_unhandled_after_a_transient_stat_failure(self):
        self.db.defer_fault(test_store.RUN, test_store.OWNER, boundary=True, compact=False)
        (marker,) = self.db._pending(test_store.RUN, test_store.OWNER)
        actual = Path.lstat
        lookups = []

        def transient(path):
            if path == marker:
                lookups.append(path)
                if len(lookups) == 2:
                    raise FileNotFoundError("transient failure after directory listing")
            return actual(path)

        with patch.object(Path, "lstat", transient):
            self.cmd("finding", "check", "consume")
        self.assertGreaterEqual(len(lookups), 2)
        self.assertEqual(self.cmd("status")["phase"], "paused")
