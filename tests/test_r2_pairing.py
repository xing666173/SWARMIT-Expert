"""Synthetic simultaneous callbacks with two or more independent workers."""

import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_review_runtime
import test_runtime
from swarm_it import common, runtime


class PairingTests(unittest.TestCase):
    def setUp(self):
        test_review_runtime.Clock.seconds = 0
        self.enterContext(patch.object(common, "datetime", test_review_runtime.Clock))
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire

    def grant(self, name="followup_task"):
        response = self.fire("PreToolUse", tool_name="collaboration" + name)
        self.assertNotIn("permissionDecision", response["hookSpecificOutput"])
        return self.flow.store.read("alpha")["seq"]

    def start(self, order, worker):
        token = self.cmd("identify", as_child=worker)["subject"]
        self.cmd("start", order["key"], "/root/" + worker, "--subject", token)

    def missing(self):
        store = self.flow.store
        return {r["key"] for r in runtime.missing_stops(store.read("alpha"), store.receipts("alpha"))}

    def test_three_spawn_callbacks_can_rotate_among_unbound_grants(self):
        a, b = self.cmd("reserve", "--slots", 2)["dispatch"]
        early = self.grant("spawn_agent")
        (c,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        middle = self.grant("spawn_agent")
        self.fire("SubagentStart", child="c")
        late = self.grant("spawn_agent")
        for name in "ab":
            self.fire("SubagentStart", child=name)
        self.start(b, "b")
        self.start(a, "a")
        self.start(c, "c")
        rows = {r["key"]: r for r in self.flow.store.read("alpha")["rows"]}
        for order, grant in ((a, late), (b, early), (c, middle)):
            row = rows[order["key"]]
            self.assertEqual(row["dispatch_seq"], grant)
            self.assertEqual(row["launch_seen"], row["subject"][:16])
            self.assertLess(row["reserved_seq"], grant)
            self.assertGreaterEqual(row["launch_seq"], grant)

    def test_late_registration_leaves_the_only_eligible_grant_for_a_concurrent_launch(self):
        (a,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        early = self.grant("spawn_agent")
        b, c = self.cmd("reserve", "--slots", 2)["dispatch"]
        middle = self.grant("spawn_agent")
        self.fire("SubagentStart", child="b")
        self.fire("SubagentStop", child="b")
        late = self.grant("spawn_agent")
        for name in "ac":
            self.fire("SubagentStart", child=name)
        self.start(c, "c")
        saved = self.flow.store.read("alpha")
        self.start(a, "a")
        self.start(b, "b")
        rows = {r["key"]: r for r in self.flow.store.read("alpha")["rows"]}
        self.assertEqual(rows[c["key"]], next(r for r in saved["rows"] if r["key"] == c["key"]))
        self.assertEqual([rows[o["key"]]["dispatch_seq"] for o in (a, b, c)], [early, middle, late])
        self.assertEqual(self.missing(), {a["key"], c["key"]})

    def test_reverse_followups_preserve_the_only_permit_after_late_stop(self):
        early, late = [order["key"] for order in self.flow.dispatch(2)]
        self.fire("SubagentStop", child=early)
        for worker in (early, late):
            self.cmd("stop", worker, "--reason", "verified interruption")
            self.cmd("retry", worker, "--reason", "fresh output directory")
        first, second = self.cmd("reserve", "--slots", 2)["dispatch"]
        early_grant = self.grant()
        self.fire("SubagentStop", child=late)
        late_grant = self.grant()
        self.start(second, early)
        self.start(first, late)
        rows = {r["key"]: r for r in self.flow.store.read("alpha")["rows"]}
        self.assertEqual(rows[first["key"]]["dispatch_seq"], late_grant)
        self.assertEqual(rows[second["key"]]["dispatch_seq"], early_grant)
        self.assertEqual(self.missing(), {first["key"], second["key"]})
        self.fire("SubagentStop", child=early)
        self.assertEqual(self.missing(), {first["key"]})
        self.fire("SubagentStop", child=late)
        self.assertEqual(self.missing(), set())

    def test_late_stop_of_retired_round_is_not_lost_to_a_second_stop(self):
        (previous,) = self.flow.dispatch()
        worker = previous["key"]
        self.cmd("stop", worker, "--reason", "confirmed interruption")
        self.cmd("retry", worker, "--reason", "fresh directory")
        (new,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        ledger = self.flow.store
        old = next(row for row in ledger.read("alpha")["rows"] if row["key"] == worker)
        self.fire("SubagentStop", child=worker)
        issued = self.grant()
        self.fire("SubagentStop", child=worker)
        self.start(new, worker)
        current = {row["key"]: row for row in ledger.read("alpha")["rows"]}
        self.assertEqual(current[worker], old)
        self.assertEqual(current[new["key"]]["dispatch_seq"], issued)
        self.assertTrue(current[new["key"]].get("host_stopped"))
        self.assertFalse(self.missing())

    def test_two_new_stops_cannot_share_one_followup_permit(self):
        first, second = [order["key"] for order in self.flow.dispatch(2)]
        for worker in (first, second):
            self.fire("SubagentStop", child=worker)
            self.cmd("stop", worker, "--reason", "confirmed interruption")
            self.cmd("retry", worker, "--reason", "fresh directory")
        a, b = self.cmd("reserve", "--slots", 2)["dispatch"]
        self.grant()
        for worker in (first, second):
            self.fire("SubagentStop", child=worker)
        self.grant()
        self.start(a, first)
        before = self.flow.store.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.start(b, second)
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.fire("SubagentStop", child=second)
        self.start(b, second)
        self.assertFalse(self.missing())

    def test_followup_stopped_before_second_grant_survives_reverse_registration(self):
        early, late = [order["key"] for order in self.flow.dispatch(2)]
        for worker in (early, late):
            self.fire("SubagentStop", child=worker)
            self.cmd("stop", worker, "--reason", "host confirmed interruption")
            self.cmd("retry", worker, "--reason", "retry in fresh directory")
        first, second = self.cmd("reserve", "--slots", 2)["dispatch"]
        early_grant = self.grant()
        self.fire("SubagentStop", child=early)
        late_grant = self.grant()
        self.start(second, late)
        self.start(first, early)
        rows = {r["key"]: r for r in self.flow.store.read("alpha")["rows"]}
        self.assertEqual(rows[first["key"]]["dispatch_seq"], early_grant)
        self.assertEqual(rows[second["key"]]["dispatch_seq"], late_grant)
        self.assertEqual(self.missing(), {second["key"]})
