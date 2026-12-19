"""Real temporary stores and loopback HTTP with a simulated Codex host and clock."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_controls
import test_runtime
from swarm_it import common, runtime


class Clock(datetime):
    seconds = 0

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 17, tzinfo=timezone.utc) + timedelta(seconds=cls.seconds)


class RuntimeReview(unittest.TestCase):
    def setUp(self):
        Clock.seconds = 0
        self.enterContext(patch.object(common, "datetime", Clock))
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire

    def rows(self):
        return {r["key"]: r for r in self.cmd("status")["rows"]}

    def pre(self, tool="spawn_agent"):
        out = self.fire("PreToolUse", tool_name="collaboration" + tool)
        return out["hookSpecificOutput"].get("permissionDecision")

    def start(self, key, worker):
        subject = self.cmd("identify", as_child=worker)["subject"]
        self.cmd("start", key, "/root/" + worker, "--subject", subject)

    def assert_stop(self, key):
        self.assertEqual(self.rows()[key]["status"], "running")
        self.assertTrue(self.rows()[key].get("host_stopped"))
        checks = self.cmd("watch")["checks"]
        self.assertTrue(any(c["key"] == key and "stopped" in c["action"] for c in checks))

    def test_reused_worker_stops_on_latest_assignment_even_when_earlier_in_plan(self):
        _, old = self.flow.dispatch(2)
        self.flow.finish(old)
        worker = old["key"]
        original_stop = self.rows()[worker]["host_stopped"]
        (new,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        key = new["key"]
        self.assertLess(list(self.rows()).index(key), list(self.rows()).index(worker))
        self.assertIsNone(self.pre("followup_task"))
        self.start(key, worker)
        # The earlier stop has the same wall time, but predates the new grant.
        self.assertFalse(self.rows()[key].get("host_stopped"))
        Clock.seconds += 1
        self.fire("SubagentStop", child=worker)
        self.assertEqual(self.cmd("status")["events"][-1]["key"], key)
        self.assertEqual(self.rows()[worker]["host_stopped"], original_stop)
        self.assert_stop(key)

    def test_stop_before_registration_is_reconciled_without_inventing_a_receipt(self):
        (order,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        key = order["key"]
        self.assertIsNone(self.pre())
        self.fire("SubagentStart", child=key)
        self.fire("SubagentStop", child=key)
        before = self.cmd("receipts")
        Clock.seconds += 1
        self.start(key, key)
        self.assertEqual(self.cmd("receipts"), before)
        self.assert_stop(key)
        self.assertEqual(
            self.rows()[key]["host_stopped"], next(r["at"] for r in before if r["event"] == "SubagentStop")
        )

    def test_reused_worker_stops_before_registration_without_changing_old_stop(self):
        (first,) = self.flow.dispatch()
        worker = first["key"]
        self.flow.finish(first)
        old_stamp = self.rows()[worker]["host_stopped"]
        (new,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.assertIsNone(self.pre("followup_task"))
        Clock.seconds += 1
        self.fire("SubagentStop", child=worker)
        self.assertEqual(self.rows()[worker]["host_stopped"], old_stamp)
        self.assertNotEqual(self.cmd("status")["events"][-1]["key"], worker)
        self.start(new["key"], worker)
        self.assert_stop(new["key"])
        self.assertNotEqual(self.rows()[new["key"]]["host_stopped"], old_stamp)

    def test_capacity_releases_excess_in_reverse_reservation_order(self):
        first, second, third = self.cmd("reserve", "--slots", 3)["dispatch"]
        self.cmd("capacity", 1, "--evidence", "one host slot")
        self.assertEqual(self.rows()[first["key"]]["status"], "reserved")
        for order in (second, third):
            row = self.rows()[order["key"]]
            self.assertEqual(row["status"], "pending")
            self.assertNotIn("reserved_at", row)
            self.assertEqual(row["inputs"], {})
        self.assertIsNone(self.pre())
        self.assertEqual(self.pre(), "deny")
        self.cmd("capacity", 3, "--evidence", "host slots recovered")
        self.assertEqual(len(self.cmd("reserve", "--slots", 3)["dispatch"]), 2)

    def test_capacity_preserves_inflight_grants_and_running_work(self):
        (running,) = self.flow.dispatch()
        self.cmd("reserve", "--slots", 2)
        self.assertIsNone(self.pre())
        # The unbound grant is provisional. The worker can be for another key.
        key = next(
            r["key"] for r in self.rows().values() if r["status"] == "reserved" and not r.get("permitted")
        )
        self.fire("SubagentStart", child=key)
        directory = self.flow.home / self.rows()[key]["directory"]
        (directory / "partial.txt").write_bytes(b"worker has started")
        self.cmd("capacity", 1, "--evidence", "drain outstanding workers")
        self.assertEqual(self.rows()[running["key"]]["status"], "running")
        self.assertEqual(self.rows()[key]["status"], "reserved")
        self.assertEqual(self.pre(), "deny")
        self.start(key, key)
        self.cmd("report", key, "--current", "checking", "--next", "verify", as_child=key)
        self.assertEqual(self.rows()[key]["status"], "running")
        self.assertEqual(self.cmd("reserve", "--slots", 1)["dispatch"], [])
        self.assertFalse(any(r["status"] == "reserved" for r in self.rows().values()))

    def test_capacity_preserves_uncertain_work_directories(self):
        a, b, empty = self.cmd("reserve", "--slots", 3)["dispatch"]
        note = Path(a["directory"]) / "in-progress.txt"
        note.write_bytes(b"keep")
        Path(b["directory"]).rmdir()
        self.cmd("capacity", 1, "--evidence", "one slot")
        self.assertEqual(self.rows()[a["key"]]["status"], "reserved")
        self.assertEqual(self.rows()[b["key"]]["status"], "reserved")
        self.assertEqual(note.read_bytes(), b"keep")
        self.assertEqual(self.rows()[empty["key"]]["status"], "pending")
        self.assertEqual(self.pre(), "deny")

    def test_only_retained_nonempty_reservation_must_not_get_a_new_grant(self):
        busy, _ = self.cmd("reserve", "--slots", 2)["dispatch"]
        note = Path(busy["directory"]) / "in-progress.txt"
        note.write_bytes(b"keep")
        self.cmd("capacity", 1, "--evidence", "one slot")
        self.assertEqual(self.pre(), "deny")
        self.assertIsNone(self.pre("send_message"))
        self.assertFalse(any(r.get("permitted") for r in self.rows().values()))
        self.assertIn("Directory", str(self.cmd("watch")["checks"]))
        self.assertEqual(note.read_bytes(), b"keep")

    def test_local_start_requires_empty_directory_but_can_report_after_start(self):
        controls = test_controls.Controls()
        controls.flow = self.flow
        controls.run_cmd = self.cmd
        controls.launch_local_chain(reverse=True)
        (job,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        key = job["key"]
        note = Path(job["directory"]) / "partial.txt"
        note.write_bytes(b"unconfirmed")
        with self.assertRaisesRegex(common.SwarmError, "Directory"):
            self.cmd("start", key, "main", "--local")
        self.assertEqual(note.read_bytes(), b"unconfirmed")
        self.cmd("stop", key, "--reason", "confirmed no launch, protected old files")
        self.cmd("retry", key, "--reason", "fresh directory")
        (new,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.cmd("start", new["key"], "main", "--local")
        (Path(new["directory"]) / "draft.txt").write_bytes(b"our draft")
        self.cmd("report", new["key"], "--current", "working", "--next", "review")
        self.assertEqual(self.rows()[new["key"]]["status"], "running")

    def test_preflight_does_not_extend_an_old_owner_post_receipt(self):
        Clock.seconds = runtime.HOOK_FRESH - 1
        self.fire("PreToolUse", tool_name="Bash")
        self.cmd("reserve", "--slots", 1)
        Clock.seconds += 2
        self.fire("PostToolUse", tool_name="Bash", child="different-worker")
        self.assertFalse(self.cmd("watch")["ready"])
        self.assertNotEqual(self.cmd("status")["gates"]["hooks"], "verified")
        self.assertEqual(self.pre(), "deny")
        self.assertFalse(any(r.get("permitted") for r in self.rows().values()))
        # A genuine owner receipt, with the registration check still fresh, is sufficient.
        self.fire("PostToolUse", tool_name="Bash")
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "verified")
        self.assertTrue(self.cmd("watch")["ready"])
        self.assertIsNone(self.pre())

    def test_resume_needs_new_owner_readbacks_even_in_the_same_millisecond(self):
        self.fire("SessionStart", source="resume")
        self.cmd("persistent", "host", "--evidence", "checked after resume")
        self.fire("PreToolUse", tool_name="Bash")
        self.fire("PostToolUse", tool_name="Bash", child="different-worker")
        result = self.cmd("preflight")
        self.assertFalse(result["ok"])
        self.assertIn("PostToolUse", str(result["issues"]))
        self.assertNotIn("PreToolUse", str(result["issues"]))
        self.fire("PostToolUse", tool_name="Bash")
        self.assertTrue(self.cmd("preflight")["ok"])

    def test_resume_context_is_committed_while_receipt_describes_initial_read(self):
        self.flow.dispatch()
        before = self.cmd("verify")
        response = self.fire("SessionStart", source="resume")
        extra = response["hookSpecificOutput"]["additionalContext"]
        context = json.loads(extra[extra.index("{") :])
        after = self.cmd("verify")
        receipt = next(r for r in self.cmd("receipts") if r["event"] == "SessionStart")
        self.assertEqual(receipt["seq"], before["seq"])
        self.assertEqual(receipt["record_hash"], common.digest(common.dumps(before["verified"])))
        self.assertGreater(after["seq"], before["seq"])
        self.assertEqual(context["phase"], "paused")
        self.assertEqual(context["rev"], after["seq"])
        self.assertEqual(context["subExcel"], after["verified"]["subExcel.md"][:16])
        self.assertEqual(context["records"], common.digest(common.dumps(after["verified"]))[:16])
