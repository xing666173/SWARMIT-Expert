"""Owner pulse over synthetic ledgers. No real host calls or session identities."""

import copy
import unittest
from types import SimpleNamespace

from test_rc3_exchange_review import A, B, C, E, plan
from swarm_it import exchange, model, quality
from swarm_it.common import dumps
from swarm_it.pulse import pulse
from swarm_it.records import plan_hash


class PulseTests(unittest.TestCase):
    def setUp(self):
        s = self.state = model.initial("sample", plan(), 3)
        model.confirm(s, plan_hash(s["plan"]), "private confirmation")
        for row in model.reserve(s, 3):
            model.start(s, row["key"], "/root/" + row["key"], "private subject-" + row["key"])
        s["seq"] = 7

    def test_initial_snapshot_and_compact_repeat_do_not_alter_ledger(self):
        s = self.state
        original = copy.deepcopy(s)
        first = pulse(s)
        self.assertTrue(first["changed"])
        self.assertTrue(first["reset"])
        self.assertEqual(first["events"], [])
        self.assertEqual(len(first["rows"]), 8)
        self.assertEqual(first["participation"]["distinct"], 3)
        self.assertEqual(first["waiting"], {"Test": ["API"]})
        self.assertNotIn("private", dumps(first))
        self.assertNotIn("sample", first["cursor"])
        self.assertEqual(first, pulse(s))
        repeat = pulse(s, first["cursor"])
        self.assertFalse(repeat["changed"])
        self.assertFalse(repeat["reset"])
        self.assertEqual(repeat["cursor"], first["cursor"])
        self.assertLess(len(dumps(repeat)), 200)
        self.assertEqual(s, original)

    def test_ordinary_progress_does_not_replay_or_clear_previous_open_work(self):
        s = self.state
        model.correct(s, A, "verify input")
        before = pulse(s)
        self.assertTrue(before["pending_changed"])
        self.assertEqual(before["corrections"][0]["id"], "C1")
        model.report(s, B, "work", "verify")
        delta = pulse(s, before["cursor"])
        self.assertFalse(delta["pending_changed"])
        self.assertNotIn("actions", delta)
        self.assertNotIn("corrections", delta)
        self.assertEqual(delta["rows"][0]["key"], B)
        self.assertLess(len(dumps(delta)), 400)
        model.report(s, A, "testing", "submit", ack="received", ack_id="C1")
        updated = pulse(s, delta["cursor"])
        self.assertTrue(updated["pending_changed"])
        self.assertEqual(updated["corrections"][0]["status"], "rework")

    def test_one_commit_many_events_only_changed_rows_and_pending_actions(self):
        s = self.state
        previous = pulse(s)["cursor"]
        model.report(s, A, "checking", "parse", blocker="wrong type", evidence="private proof")
        model.correct(s, A, "private instructions")
        model.correct(s, A, "second fix")
        s["seq"] += 1
        delta = pulse(s, previous)
        self.assertFalse(delta["reset"])
        self.assertEqual([e["kind"] for e in delta["events"]], ["report", "correct", "correct"])
        self.assertEqual([r["key"] for r in delta["rows"]], [A])
        self.assertEqual([c["status"] for c in delta["corrections"]], ["ack", "queued"])
        self.assertEqual({a["kind"] for a in delta["actions"]}, {"ack", "blocker"})
        self.assertNotIn("private", dumps(delta))
        model.report(s, A, "fixing", "parse", ack="received", ack_id="C1")
        after = pulse(s, delta["cursor"])
        self.assertEqual([c["status"] for c in after["corrections"]], ["rework", "ack"])
        self.assertEqual(after["actions"][0]["id"], "C2")

    def test_communication_status_and_retired_round(self):
        s = self.state
        cursor = pulse(s)["cursor"]
        args = SimpleNamespace(
            sender=A, recipient=B, kind="note", text="private note", reply_to=None, file=[], replace=None
        )
        exchange.send(s, None, A, args)
        sent = pulse(s, cursor)
        self.assertEqual(sent["rows"], [])
        self.assertEqual([m["id"] for m in sent["messages"]], ["M1"])
        self.assertEqual(sent["actions"][0]["actor"], B)
        self.assertNotIn("private", dumps(sent))
        model.stop(s, A, "stop")
        exchange.retire(s)
        stopped = pulse(s, sent["cursor"])
        self.assertEqual(stopped["messages"][0]["status"], "void")
        self.assertIn("disposition", [a["kind"] for a in stopped["actions"]])
        exchange.disposition(s, "M1", "checked")
        new = quality.retry(s, A, "retry")
        after = pulse(s, stopped["cursor"])
        self.assertFalse(after["messages"])
        self.assertEqual(after["retired"], [A])
        self.assertEqual([r["key"] for r in after["rows"]], [new["key"]])
        self.assertNotIn(A, after["dependency_ready"])

    def test_same_revision_staleness_gate_and_file_checks_are_not_hidden(self):
        s = self.state
        row = model.lookup(s, C)
        cursor = pulse(s)["cursor"]
        row["stale"] = True
        late = pulse(s, cursor)
        self.assertTrue(late["changed"])
        self.assertEqual(late["stale"], [C])
        self.assertIn("stale", [a["kind"] for a in late["actions"]])
        self.assertFalse(pulse(s, late["cursor"])["changed"])
        row["stale"] = False
        fresh = pulse(s, late["cursor"])
        self.assertTrue(fresh["changed"])
        self.assertFalse(fresh["stale"])
        s.update(ready=[], checks=[dict(key=A, action="files changed")], gate_issues=[])
        fault = pulse(s, fresh["cursor"])
        self.assertEqual(fault["checks"], s["checks"])
        self.assertTrue(fault["changed"])
        s["gate_issues"] = ["gate expired"]
        expired = pulse(s, fault["cursor"])
        self.assertTrue(expired["changed"])
        self.assertEqual(expired["gate_issues"], ["gate expired"])
        self.assertEqual(expired["seq"], late["seq"])

    def test_advice_is_authoritative_and_pause_cannot_dispatch(self):
        s = self.state
        model.submit(s, A, [dict(path="a.txt", sha256="private hash")], "private evidence")
        model.review(s, A, True, "independent check")
        row = model.lookup(s, A)
        row["status"] = "selected"
        s["selected"]["API"] = A
        model.event(s, "select", "chosen", row)
        raw = pulse(s)
        self.assertFalse(raw["waiting"])
        self.assertIn(E, raw["dependency_ready"])
        self.assertFalse(raw["ready"])
        self.assertNotIn("private", dumps(raw))
        s.update(ready=[E], dependency_ready=[E], queued=[], gate_issues=[], checks=[])
        current = pulse(s, raw["cursor"])
        self.assertEqual(current["ready"], [E])
        self.assertEqual(current["dependency_ready"], [E])
        self.assertEqual(current["queued"], [])
        model.pause(s, "verify status")
        paused = pulse(s, current["cursor"])
        self.assertFalse(paused["ready"])
        self.assertEqual(paused["phase"], "paused")
        self.assertIn("hold", [a["kind"] for a in paused["actions"]])

    def test_unusable_cursors_fall_back_to_current_plan_without_old_events(self):
        s = self.state
        cursor = pulse(s)["cursor"]
        future = copy.deepcopy(s)
        future["seq"] += 1
        longer = copy.deepcopy(s)
        model.report(longer, A, "new", "next")
        other = copy.deepcopy(s)
        other["id"] = "other"
        altered_plan = copy.deepcopy(s)
        altered_plan["plan"]["goal"] = "changed"
        diverged = copy.deepcopy(s)
        diverged["events"][1]["message"] = "other history"
        for invalid in (
            "",
            0,
            {},
            "X" * 50000,
            "⚠" * len(cursor),
            cursor[:-2] + "!!",
            pulse(future)["cursor"],
            pulse(longer)["cursor"],
            pulse(other)["cursor"],
            pulse(altered_plan)["cursor"],
            pulse(diverged)["cursor"],
        ):
            with self.subTest(prefix=str(invalid)[:10]):
                recovered = pulse(s, invalid)
                self.assertTrue(recovered["reset"])
                self.assertTrue(recovered["changed"])
                self.assertEqual(len(recovered["rows"]), 8)
                self.assertEqual(recovered["events"], [])
                self.assertEqual(recovered["cursor"], cursor)
                self.assertFalse(pulse(s, recovered["cursor"])["changed"])
        for key in (A, B, C):
            model.stop(s, key, "stopped")
        model.revise(s, dict(plan(), version="V2"), "replan")
        reset = pulse(s, cursor)
        self.assertTrue(reset["reset"])
        self.assertEqual(reset["version"], "V2")
        self.assertNotIn(A, [r["key"] for r in reset["rows"]])
        self.assertFalse(reset["events"])

    def test_large_burst_keeps_latest_state_and_explicit_omission_count(self):
        s = self.state
        cursor = pulse(s)["cursor"]
        model.report(s, B, "earlier", "wait", blocker="shared issue")
        for number in range(80):
            model.report(s, A, str(number), "next", evidence="private" * 500)
        delta = pulse(s, cursor)
        self.assertEqual(len(delta["events"]) + delta["omitted"]["events"], 81)
        self.assertEqual({r["key"] for r in delta["rows"]}, {A, B})
        self.assertIn("blocker", [a["kind"] for a in delta["actions"]])
        self.assertLess(len(dumps(delta)), 3000)
        self.assertFalse(pulse(s, delta["cursor"])["changed"])
