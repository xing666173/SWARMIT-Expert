"""Batch registration against a real temporary ledger with synthetic host callbacks."""

import json
from pathlib import Path
import unittest

import bootstrap  # noqa: F401
import test_runtime
import test_store
from swarm_it import runtime
from swarm_it.common import SwarmError


class BatchRegistration(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire
        self.db = self.flow.store
        self.flow.ready()

    def reserve(self, count):
        return [entry["key"] for entry in self.cmd("reserve", "--slots", count)["dispatch"]]

    def grant(self, kind="spawn_agent"):
        result = self.fire("PreToolUse", tool_name="collaboration." + kind)
        self.assertNotIn("permissionDecision", result["hookSpecificOutput"])
        return self.db.read("alpha")["seq"]

    def batch(self, *entries, flags=()):
        args = []
        for index, (key, worker) in enumerate(entries):
            token = self.cmd("identify", as_child=worker)["subject"]
            if index:
                args += ["--also", key, "/root/" + worker, token]
            else:
                args += [key, "/root/" + worker, "--subject", token]
        return self.cmd("start", *args, *flags)

    def view(self):
        return {r["key"]: r for r in self.db.read("alpha")["rows"]}

    def assert_unchanged(self, before):
        self.assertEqual(before, self.db.read("alpha"))
        self.assertEqual(self.cmd("verify")["seq"], before["seq"])

    def test_complete_four_way_wave_resolves_an_ambiguous_first_callback(self):
        plan = test_store.state()["plan"]
        plan["version"] = "four"
        task = plan["tasks"][0]
        task["variants"] = [dict(task["variants"][0], id=key) for key in "ABCD"]
        new_plan = self.flow.project / "four.json"
        new_plan.write_text(json.dumps(plan), encoding="utf8")
        self.cmd("capacity", 4, "--evidence", "fixture")
        draft = self.cmd("revise", new_plan, "--reason", "fixture")
        self.cmd("confirm", draft["fingerprint"], "--evidence", "fixture")
        (a,) = self.reserve(1)
        grants = [self.grant()]
        b, c = self.reserve(2)
        grants.append(self.grant())
        self.fire("SubagentStart", child="b")
        (d,) = self.reserve(1)
        grants.append(self.grant())
        self.fire("SubagentStart", child="a")
        self.fire("SubagentStart", child="c")
        grants.append(self.grant())
        self.fire("SubagentStart", child="d")
        before = self.db.read("alpha")
        result = self.batch((c, "c"), (a, "a"), (b, "b"), (d, "d"))
        self.assertEqual(result["seq"], before["seq"] + 1)
        rows = self.view()
        self.assertEqual([rows[k]["dispatch_seq"] for k in (a, b, c, d)], grants)
        for key in (a, b, c, d):
            row = rows[key]
            self.assertEqual(row["status"], "running")
            self.assertEqual(row["subject"][:16], row["launch_seen"])
            self.assertLess(row["reserved_seq"], row["dispatch_seq"])
            self.assertLessEqual(row["dispatch_seq"], row["launch_seq"])

    def test_followup_stops_bound_each_permit_without_changing_previous_turn(self):
        x, y, z = [o["key"] for o in self.flow.dispatch(3)]
        for worker in (x, y):
            self.fire("SubagentStop", child=worker)
        for worker in (x, y, z):
            self.cmd("stop", worker, "--reason", "verified interruption")
            self.cmd("retry", worker, "--reason", "new folder")
        a, b, c = self.reserve(3)
        first = self.grant("followup_task")
        second = self.grant("followup_task")
        self.fire("SubagentStop", child=x)
        self.fire("SubagentStop", child=z)
        last = self.grant("followup_task")
        for worker in (y, z):
            self.fire("SubagentStop", child=worker)
        old = self.view()
        self.batch((b, y), (a, x), (c, z))
        after = self.view()
        for key in (x, y, z):
            self.assertEqual(after[key], old[key])
        self.assertEqual({after[k]["dispatch_seq"] for k in (a, b)}, {first, second})
        self.assertEqual(after[c]["dispatch_seq"], last)
        self.assertFalse(list(runtime.missing_stops(self.db.read("alpha"), self.db.receipts("alpha"))))
        for key in (a, b, c):
            self.assertGreaterEqual(after[key]["host_stop_seq"], after[key]["dispatch_seq"])

    def test_mixed_spawn_and_explicit_followup_never_trade_kinds(self):
        (job,) = self.flow.dispatch()
        self.flow.finish(job)
        a, b = self.reserve(2)
        self.grant("followup_task")
        self.grant()
        self.fire("SubagentStart", child="fresh")
        self.batch((a, "fresh"), (b, job["key"]))
        rows = self.view()
        self.assertEqual(rows[a]["dispatch_kind"], "spawn")
        self.assertEqual(rows[b]["dispatch_kind"], "followup")
        self.assertNotIn("host_stopped", rows[b])

    def test_no_partial_write_on_rejected_order_or_duplicate_identity(self):
        a, b = self.reserve(2)
        self.grant()
        self.fire("SubagentStart", child="one")
        before = self.db.read("alpha")
        with self.assertRaises(SwarmError):
            self.batch((a, "one"), (b, "two"))
        self.assert_unchanged(before)
        self.grant()
        self.fire("SubagentStart", child="two")
        before = self.db.read("alpha")
        for order, flags in [
            (((a, "one"), (a, "two")), ()),
            (((a, "one"), (b, "one")), ()),
            (((a, "one"), (b, "unknown")), ()),
            (((a, "one"), (b, "two")), ("--local",)),
        ]:
            with self.subTest(order=order, flags=flags), self.assertRaises(SwarmError):
                self.batch(*order, flags=flags)
            self.assert_unchanged(before)
        self.batch((a, "one"), (b, "two"))
        self.assertTrue(all(self.view()[k]["status"] == "running" for k in (a, b)))

    def test_assignment_outside_launch_window_rejected_as_a_whole(self):
        (a,) = self.reserve(1)
        self.grant()
        self.fire("SubagentStart", child="one")
        (b,) = self.reserve(1)
        self.grant()
        self.fire("SubagentStart", child="two")
        before = self.db.read("alpha")
        with self.assertRaises(SwarmError):
            self.batch((a, "two"), (b, "one"))
        self.assert_unchanged(before)
        self.batch((a, "one"), (b, "two"))

    def test_existing_checkpoint_cannot_be_assigned_an_earlier_permit(self):
        a, b = self.reserve(2)
        file = Path(self.flow.home, self.view()[b]["directory"], "draft.txt")
        file.write_bytes(b"preserve")
        self.grant()
        self.fire("SubagentStart", child="one")
        file.rename(self.flow.project / "draft.txt")
        self.grant()
        self.fire("SubagentStart", child="two")
        before = self.db.read("alpha")
        with self.assertRaises(SwarmError):
            self.batch((a, "two"), (b, "one"))
        self.assert_unchanged(before)
        self.batch((a, "one"), (b, "two"))

    def test_partial_batch_keeps_every_grant_and_allows_complete_retry(self):
        a, b, c = self.reserve(3)
        for worker in "abc":
            self.grant()
            self.fire("SubagentStart", child=worker)
        before = self.db.read("alpha")
        with self.assertRaises(SwarmError):
            self.batch((a, "a"), (c, "c"))
        self.assert_unchanged(before)
        self.batch((a, "a"), (b, "b"), (c, "c"))

    def test_two_callbacks_with_only_one_mutually_eligible_permit(self):
        (a,) = self.reserve(1)
        self.grant()
        b, c = self.reserve(2)
        self.grant()
        for worker in ("b", "c"):
            self.fire("SubagentStart", child=worker)
        self.grant()
        self.fire("SubagentStart", child="a")
        before = self.db.read("alpha")
        receipts = self.cmd("receipts")
        with self.assertRaises(SwarmError):
            self.batch((b, "b"), (c, "c"), (a, "a"))
        self.assert_unchanged(before)
        self.assertEqual(self.cmd("receipts"), receipts)

    def test_two_followups_stopped_before_second_permit_is_not_a_complete_wave(self):
        x, y = [o["key"] for o in self.flow.dispatch(2)]
        for worker in (x, y):
            self.fire("SubagentStop", child=worker)
            self.cmd("stop", worker, "--reason", "verified interruption")
            self.cmd("retry", worker, "--reason", "new folder")
        a, b = self.reserve(2)
        self.grant("followup_task")
        self.fire("SubagentStop", child=x)
        self.fire("SubagentStop", child=y)
        self.grant("followup_task")
        before = self.db.read("alpha")
        receipts = self.cmd("receipts")
        with self.assertRaises(SwarmError):
            self.batch((a, x), (b, y))
        self.assert_unchanged(before)
        self.assertEqual(self.cmd("receipts"), receipts)


if __name__ == "__main__":
    unittest.main()
