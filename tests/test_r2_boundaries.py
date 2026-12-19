"""Coupled gates, projection fidelity, and interrupted dispatch in a temporary project."""

import copy
import json
from pathlib import Path
import unittest

import bootstrap  # noqa: F401
import test_runtime
import test_store
from swarm_it import model, records, runtime
from swarm_it.common import SwarmError


class GateBoundaries(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd

    def test_final_gate_keeps_all_stop_details_even_when_summary_is_large(self):
        # Create a valid in-memory, high fan-out plan without starting native agents.
        plan = test_store.state()["plan"]
        variant = plan["tasks"][0]["variants"][0]
        plan["tasks"][0]["variants"] = [
            dict(variant, id=f"candidate-{i:03d}-with-a-descriptive-route-name") for i in range(80)
        ]
        s = model.initial("alpha", plan, 80)
        model.confirm(s, records.plan_hash(plan), "fixture")
        runtime.persistent(s, "host", "fixture")
        orders = model.reserve(s, 80)
        for row in orders:
            model.start(s, row["key"], row["key"], row["key"])
        store = self.flow.store
        with store.connect() as conn:
            result = runtime.preflight(
                store, s, conn, store.owner("alpha"), self.flow.registration, "fixture", final=True
            )
        self.assertFalse(result["ok"])
        self.assertEqual(s["phase"], "paused")
        self.assertGreater(len(" · ".join(result["issues"])), 4000)
        self.assertLessEqual(len(s["pause_reason"]), 4000)
        self.assertEqual(len(result["issues"]), 80)
        self.assertEqual(s["gates"]["issues"], result["issues"])
        self.assertIn(orders[-1]["key"], result["issues"][-1])

    def test_stop_after_late_output_on_a_released_slot_preserves_old_folder(self):
        first, late = self.cmd("reserve", "--slots", 2)["dispatch"]
        self.flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        self.flow.fire("SubagentStart", child="in-flight")
        self.cmd("pause", "--reason", "identify wave")
        self.flow.fire("SubagentStop", child="in-flight")
        self.cmd("stop", first["key"], "--reason", "host confirmed first not active")
        # An interrupted worker flushed to a different provisional directory.
        saved = Path(late["directory"]) / "checkpoint.txt"
        saved.write_bytes(b"original work")
        checks = self.cmd("watch")["checks"]
        self.assertTrue(any(c.get("key") == late["key"] and "stop" in c["action"] for c in checks))
        self.cmd("stop", late["key"], "--reason", "host stopped, checkpoint verified")
        self.cmd("resume", "--evidence", "wave accounted for")
        new = self.cmd("retry", late["key"], "--reason", "restart in isolation")
        self.assertNotEqual(new["key"], late["key"])
        self.assertEqual(saved.read_bytes(), b"original work")
        self.assertIn(new["key"], self.cmd("watch")["ready"])

    def test_stop_cannot_retire_a_pristine_pending_or_empty_released_slot(self):
        first = self.cmd("watch")["ready"][0]
        with self.assertRaises(SwarmError):
            self.cmd("stop", first, "--reason", "no assignment")
        self.cmd("reserve", "--slots", 1)
        self.cmd("pause", "--reason", "nothing launched")
        with self.assertRaises(SwarmError):
            self.cmd("stop", first, "--reason", "no assignment")
        self.cmd("resume", "--evidence", "no worker")
        self.assertIn(first, self.cmd("watch")["ready"])

    def test_correcting_worker_still_exposes_unresolved_blocker(self):
        (job,) = self.flow.dispatch()
        key = job["key"]
        self.cmd("report", key, "--current", "waiting", "--next", "check", "--blocker", "missing note")
        self.cmd("correct", key, "--instruction", "request details")
        checks = [i for i in self.cmd("watch")["checks"] if i.get("key") == key]
        self.assertIn("missing note", {i.get("detail") for i in checks})
        self.assertTrue(any("correction" in i["action"] for i in checks))

    def test_invalidated_worker_has_stop_only_until_reconciled(self):
        (job,) = self.flow.dispatch()
        key = job["key"]
        self.cmd("correct", key, "--instruction", "request details")
        state = copy.deepcopy(self.flow.store.read("alpha"))
        row = model.lookup(state, key)
        row.update(invalid_source="retired", blocker="old blocker")
        checks = [i for i in runtime.advise(state, self.flow.home)["checks"] if i.get("key") == key]
        self.assertTrue(any("stop" in i["action"] for i in checks))
        self.assertFalse(any("correction" in i["action"] or "blocker" in i["action"] for i in checks))
        context = runtime.context(state, "main", "main", {"subExcel.md": "0" * 64}, True)
        body = json.loads(context[context.index("{") :])
        self.assertNotIn(key, body["pending_ack"])
        self.assertIn(key, body.get("stop_required", []))
        row["host_stopped"] = "recorded"
        checks = [i for i in runtime.advise(state, self.flow.home)["checks"] if i.get("key") == key]
        self.assertFalse(any("submit" in i["action"] for i in checks))
        self.assertTrue(any("stop" in i["action"] for i in checks))

    def test_line_breaks_in_pasted_notes_do_not_join_words(self):
        expected = records.text("a\nb")
        self.assertIn(" / ", expected)
        for sep in ("\r\n", "\r"):
            with self.subTest(sep=repr(sep)):
                value = f"a{sep}b"
                self.assertEqual(records.text(value), expected)


if __name__ == "__main__":
    unittest.main()
