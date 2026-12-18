"""State transitions only. Host callbacks, evidence files and approval are tested separately."""

import copy
import json
import unittest

import bootstrap
from swarm_it import model
from swarm_it.common import SwarmError
from swarm_it.records import plan_hash


def sample_plan():
    path = bootstrap.SCRIPTS.parent / "assets" / "plan.example.json"
    return json.loads(path.read_text(encoding="utf-8"))


def started(capacity=3, workers=1):
    state = model.initial("sample", sample_plan(), capacity)
    model.confirm(state, plan_hash(state["plan"]), "test fixture")
    rows = model.reserve(state, workers)
    for i, row in enumerate(rows):
        model.start(state, row["key"], f"agent-{i}", f"subject-{i}")
    return state


class PlanTests(unittest.TestCase):
    def test_example_and_invalid_fields(self):
        plan = sample_plan()
        self.assertEqual(model.validate(plan), plan)
        for malformed in [
            dict(plan, confirmed=True),
            dict(plan, clarifications=[" "]),
            dict(plan, goal=" "),
            dict(plan, tasks=[]),
            dict(plan, version="../v1"),
            dict(plan, requirements=plan["requirements"] + [{"id": "r1"}]),
        ]:
            with self.subTest(plan=malformed), self.assertRaises(SwarmError):
                model.validate(malformed)
        for field, value in [
            ("id", "CON"),
            ("id", "p02"),
            ("requirements", []),
            ("requirements", ["R1", "R1"]),
            ("requirements", ["F"]),
            ("depends", ["P03"]),
            ("depends", ["unknown"]),
            ("variants", []),
            ("variants", [{"id": "A"}, {"id": "a"}]),
        ]:
            malformed = copy.deepcopy(plan)
            malformed["tasks"][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(SwarmError):
                model.validate(malformed)
        plan["requirements"].append({"id": "R3", "text": "unassigned", "acceptance": "check"})
        with self.assertRaises(SwarmError):
            model.validate(plan)

    def test_no_auto_confirmation_or_mutable_alias(self):
        plan = sample_plan()
        state = model.initial("sample", plan, 3)
        plan["goal"] = "changed externally"
        self.assertNotEqual(state["original"]["goal"], plan["goal"])
        model.pause(state, "hold")
        model.resume(state, "restored")
        self.assertFalse(state["confirmed"])
        self.assertEqual(state["phase"], "draft")
        with self.assertRaises(SwarmError):
            model.reserve(state, 1)
        with self.assertRaises(SwarmError):
            model.confirm(state, plan_hash(plan), "wrong plan")
        with self.assertRaises(SwarmError):
            model.confirm(state, plan_hash(state["plan"]), " ")
        model.confirm(state, plan_hash(state["plan"]), "fixture")
        self.assertTrue(state["confirmed"])
        with self.assertRaises(SwarmError):
            model.confirm(state, plan_hash(state["plan"]), "replay")

    def test_capacity_and_staleness_constraints(self):
        for capacity, age in [(0, 60), (True, 60), (-1, 10), (1, 4)]:
            with self.assertRaises(SwarmError):
                model.initial("sample", sample_plan(), capacity, age)
        state = started(workers=0)
        for value in [False, -1, 2.5]:
            with self.assertRaises(SwarmError):
                model.reserve(state, value)
        self.assertFalse(model.reserve(state, 0))

    def test_revise_requires_safe_point_and_fresh_confirmation(self):
        state = started()
        rev = dict(sample_plan(), version="V2", goal="revised")
        with self.assertRaises(SwarmError):
            model.revise(state, rev, "premature")
        model.pause(state, "revision")
        model.report(state, "P01-A-1", "saved", "wait", hold=True)
        before = copy.deepcopy(state)
        for bad in [dict(rev, version="v1"), dict(rev, planner="")]:
            with self.assertRaises(SwarmError):
                model.revise(state, bad, "bad")
            self.assertEqual(before, state)
        model.revise(state, rev, "updated scope")
        self.assertFalse(state["confirmed"])
        self.assertEqual(state["phase"], "draft")
        self.assertEqual(state["original"]["version"], "V1")
        self.assertEqual(model.lookup(state, "P01-A-1")["status"], "superseded")
        self.assertEqual(model.lookup(state, "P01-A-2")["version"], "V2")
        with self.assertRaises(SwarmError):
            model.confirm(state, plan_hash(state["original"]), "old")
        model.confirm(state, plan_hash(rev), "new")
        with self.assertRaises(SwarmError):
            model.report(state, "P01-A-1", "late", "stop")


class LifecycleTests(unittest.TestCase):
    key = "P01-A-1"
    files = [{"path": "summary.json"}]

    def test_fair_capacity_and_dependency_selection(self):
        state = started(workers=0)
        rows = model.reserve(state, 2)
        self.assertEqual([r["task"] for r in rows], ["P01", "P02"])
        self.assertEqual([r["key"] for r in model.reserve(state, 8)], ["P01-B-1"])
        self.assertFalse(model.reserve(state, 1))
        self.assertEqual(len({r["directory"] for r in state["rows"]}), 4)
        for row in rows:
            row["status"] = "passed"
        self.assertFalse(model.available(state)[0])
        for row in rows:
            row["status"] = "selected"
            state["selected"][row["task"]] = row["key"]
        (downstream,) = model.reserve(state, 1)
        self.assertEqual(downstream["task"], "P03")
        self.assertEqual(downstream["inputs"], state["selected"])

    def test_no_duplicate_worker_or_subject(self):
        state = started()
        key = model.reserve(state, 1)[0]["key"]
        for agent, subject in [("agent-0", "fresh"), ("fresh", "subject-0")]:
            with self.assertRaises(SwarmError):
                model.start(state, key, agent, subject)

    def test_pause_releases_reservation_and_waits_for_registered_workers(self):
        state = started(workers=2)
        other = "P02-A-1"
        (reserved,) = model.reserve(state, 1)
        model.report(state, self.key, "waiting", "ask", blocker="missing input", done=1)
        model.pause(state, "hold")
        self.assertEqual(reserved["status"], "pending")
        self.assertNotIn("reserved_at", reserved)
        self.assertNotIn("permitted", reserved)
        with self.assertRaises(SwarmError):
            model.start(state, reserved["key"], "late worker")
        with self.assertRaises(SwarmError):
            model.report(state, self.key, "work", "continue")
        model.report(state, self.key, "saved", "await resume", hold=True)
        model.report(state, self.key, "still saved", "wait", hold=True)
        with self.assertRaises(SwarmError):
            model.resume(state, "other worker has no acknowledgement")
        self.assertEqual(state["phase"], "paused")
        model.stop(state, other, "worker stopped before acknowledgement")
        model.resume(state, "checked")
        row = model.lookup(state, self.key)
        self.assertEqual((row["status"], row["blocker"], row["done"]), ("blocked", "missing input", 1))
        self.assertEqual(model.reserve(state, 3), [reserved])
        self.assertEqual(model.lookup(state, other)["status"], "stopped")

    def test_hold_preserves_pending_correction(self):
        state = started()
        model.correct(state, self.key, "fix")
        model.pause(state, "wait")
        model.report(state, self.key, "safe", "hold", hold=True)
        model.resume(state, "verified")
        self.assertEqual(model.lookup(state, self.key)["status"], "correcting")
        with self.assertRaises(SwarmError):
            model.submit(state, self.key, self.files, "incomplete")

    def test_bad_report_does_not_mutate_checkpoints_or_evidence(self):
        state = started()
        model.report(state, self.key, "one", "two", done=1)
        before = copy.deepcopy(state)
        for kwargs in (
            {"done": 3},
            {"done": 0},
            {"done": True},
            {"done": 2, "ack": "unknown"},
            {"done": 2, "hold": True},
            {"done": 2, "evidence": " "},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(SwarmError):
                model.report(state, self.key, "test", "test", **kwargs)
            self.assertEqual(state, before)
        with self.assertRaises(SwarmError):
            model.submit(state, self.key, self.files, "premature")

    def test_corrections_require_individual_ack_and_review(self):
        state = started()
        for instruction in ("R1 formatting", "R1 total"):
            model.correct(state, self.key, instruction)
        with self.assertRaises(SwarmError):
            model.report(state, self.key, "skip", "submit", done=2)
        with self.assertRaises(SwarmError):
            model.report(state, self.key, "part", "more", done=2, ack="unspecified")
        model.report(state, self.key, "part", "more", done=2, ack="first", ack_id="C1")
        with self.assertRaises(SwarmError):
            model.report(state, self.key, "part", "more", done=2, ack="first", ack_id="C1")
        with self.assertRaises(SwarmError):
            model.submit(state, self.key, self.files, "second unacknowledged")
        model.report(state, self.key, "fixed", "submit", ack="second", ack_id="C2", evidence="recomputed")
        with self.assertRaises(SwarmError):
            model.submit(state, self.key, [], "empty")
        model.submit(state, self.key, self.files, "ready")
        row = model.lookup(state, self.key)
        self.assertEqual(row["status"], "submitted")
        self.assertFalse(any(c["retest"] for c in row["corrections"]))
        model.review(state, self.key, True, "verified both")
        self.assertEqual(row["status"], "passed")
        self.assertTrue(all(c["retest"] == "verified both" for c in row["corrections"]))

    def test_no_unreviewed_reactivation_or_false_positive(self):
        state = started(capacity=1)
        model.report(state, self.key, "complete", "submit", done=2)
        model.submit(state, self.key, self.files, "done")
        (next_row,) = model.reserve(state, 1)
        model.start(state, next_row["key"], "agent-0", "subject-0")
        with self.assertRaises(SwarmError):
            model.correct(state, self.key, "cannot reopen after releasing a slot")
        with self.assertRaises(SwarmError):
            model.stop(state, self.key, "late stop event")
        with self.assertRaises(SwarmError):
            model.review(state, self.key, "false", "text is not a boolean")
        self.assertEqual(sum(r["status"] in model.LIVE for r in state["rows"]), 1)
        self.assertEqual(model.lookup(state, self.key)["status"], "submitted")
        model.review(state, self.key, False, "requires retry")
        self.assertEqual(model.lookup(state, self.key)["status"], "failed")
