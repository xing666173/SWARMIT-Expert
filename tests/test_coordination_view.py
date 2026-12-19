"""Scoped watch and correction guidance. Real temporary controller, synthetic actors."""

import os
import unittest
from unittest.mock import patch

import test_rc3_exchange_review as fixture
from swarm_it import controller, coordination, exchange, model, quality, runtime
from swarm_it.common import SwarmError
from swarm_it.store import principal
from test_rc3_exchange_review import A, B, C, D, E


class WatchProjection(unittest.TestCase):
    def setUp(self):
        self.case = fixture.ExchangeReview()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.invoke

    def test_owner_receipt_and_replacement_do_not_require_worker_correction(self):
        self.call("main", "send", "main", A, "wrong unit")
        self.call(A, "receipt", "M1", "--reject", "use cents")
        with patch.object(coordination, "analyze", wraps=coordination.analyze) as analyze:
            result = self.call("main", "watch")
        analyze.assert_called_once()
        (action,) = result["coordination"]["actions"]
        self.assertEqual((action["kind"], action["actor"]), ("replace", "main"))
        (item,) = result["checks"]
        self.assertIn(action["action"], item["action"])
        self.assertNotIn("correct", item["action"].lower())
        self.call("main", "send", "main", A, "use cents", "--replace", "M1")
        (item,) = self.call("main", "watch")["checks"]
        self.assertEqual(item["key"], A)
        self.assertIn("M2", item["action"])
        self.call(A, "receipt", "M2", "--accept", "amount validated")
        self.assertFalse(self.call("main", "watch")["checks"])

    def test_peer_rejection_has_one_next_actor_until_replacement_is_accepted(self):
        self.case.handoff(["answer.txt"])
        self.call(B, "receipt", "M1", "--reject", "wrong unit")

        def step(actor, kind):
            result = self.call("main", "watch")
            (action,) = result["coordination"]["actions"]
            self.assertEqual((action["actor"], action["kind"]), (actor, kind))
            (item,) = result["checks"]
            self.assertIn(action["action"], item["action"])
            if actor != "main":
                self.assertEqual(item["key"], actor)
                self.assertEqual(self.call(actor, "watch")["checks"], [item])
            return item["action"]

        step("main", "correct")
        self.call("main", "correct", A, "--message", "M1", "--instruction", "correct currency")
        self.assertIn("C1", step(A, "ack"))
        self.call(A, "report", A, "--current", "fix", "--next", "test", "--ack", "read")
        self.assertIn("M1", step(A, "replace"))
        self.case.write(A, "answer.txt", "corrected")
        self.assertEqual(self.case.handoff(["answer.txt"], "--replace", "M1"), "M2")
        self.assertIn("M2", step(B, "receipt"))

    def test_pause_disables_receipts_resends_and_correction_acks(self):
        self.case.handoff(["answer.txt"])
        self.call(B, "receipt", "M1", "--reject", "incorrect")
        self.call("main", "correct", A, "--message", "M1", "--instruction", "fix")
        self.call("main", "send", "main", B, "check")
        self.call("main", "pause", "--reason", "internal management note")
        owner = self.call("main", "watch")
        self.assertNotRegex(str(owner["checks"]), "(?i)receipt|replac|acknowledge|M1|M2")
        worker = self.call(A, "watch")
        self.assertNotIn("internal management note", str(worker))
        self.assertIn("pause", str(worker["checks"]).lower())
        self.call(A, "report", A, "--current", "saved", "--next", "waiting", "--hold")
        self.assertFalse(self.call(A, "watch")["checks"])

    def test_upstream_dispute_never_suggests_ordinary_replacement(self):
        self.case.submit(A)
        self.call("main", "review", A, "pass", "--evidence", "approved")
        with self.case.store.edit("sample", owner=principal("main")) as (s, *_):
            quality.select(s, self.case.home, A, "chosen")
            (row,) = model.reserve(s, 1)
            model.start(s, E, "/root/test", principal(E))
            exchange.handoffs(s, row)
        consumer = self.call(E, "status")
        self.assertEqual(consumer["selected"], {"API": A})
        self.assertEqual({r["key"] for r in consumer["rows"]}, {E, A})
        self.assertEqual(self.call(C, "status")["selected"], {})
        self.call(E, "receipt", "M1", "--reject", "incompatible")
        result = self.call("main", "watch")
        (action,) = result["coordination"]["actions"]
        self.assertEqual(action["kind"], "source")
        self.assertIn(action["action"], str(result["checks"]))
        self.assertNotRegex(str(result["checks"]), "(?i)replac|correct")
        self.assertFalse(self.call(E, "watch")["checks"])

    def test_worker_cannot_observe_competitor_or_other_branches(self):
        self.call(C, "report", C, "--current", "working", "--next", "verify", "--blocker", "PRIVATE")
        self.call("main", "send", "main", C, "exclusive note")
        self.call("main", "send", "main", D, "different note")
        parent = self.call("main", "watch")
        self.assertIn("PRIVATE", str(parent))
        self.assertIn("M1", str(parent))
        with patch.object(quality, "blocked_inputs", side_effect=AssertionError("global file scan")):
            worker = self.call(D, "watch")
        self.assertNotIn("coordination", worker)
        self.assertNotRegex(str(worker), "PRIVATE|Map-X-1|M1|exclusive note")
        self.assertIn("M2", str(worker["checks"]))
        self.assertEqual(worker["seq"], parent["seq"])
        for key in ("ready", "dependency_ready", "queued"):
            self.assertEqual(worker[key], [])

    def test_worker_must_be_bound_to_current_instance_and_version(self):
        with self.assertRaises(SwarmError):
            self.call("intruder", "watch")
        cmd = self.case.parser.parse_args(["--root", str(self.case.root), "--run", "sample", "watch"])
        with (
            patch.dict(os.environ, CODEX_THREAD_ID=C, CODEX_SESSION_ID="former"),
            self.assertRaises(SwarmError),
        ):
            controller.execute(cmd)
        seq = self.call(C, "watch")["seq"]
        self.call("main", "send", "main", C, "new note")
        with self.assertRaises(SwarmError):
            self.call(C, "--expect", str(seq), "watch")
        with patch.object(runtime, "_confirmed_readback", return_value=None):
            stale = self.call(C, "watch")
        self.assertTrue(stale["state_changed"])
        self.assertEqual(stale["checks"], [])
        self.assertNotIn("coordination", stale)
        self.call("main", "stop", C, "--reason", "exited")
        with self.assertRaises(SwarmError):
            self.call(C, "watch")

    def test_each_worker_write_returns_only_its_own_receipt_or_actions(self):
        self.call(C, "report", C, "--current", "working", "--next", "verify", "--blocker", "PRIVATE")
        self.call("main", "send", "main", C, "exclusive note")
        owner = self.call("main", "report", D, "--current", "noted", "--next", "verify")
        self.assertIn("coordination", owner)
        self.assertIn("PRIVATE", str(owner))
        with patch.object(quality, "blocked_inputs", side_effect=AssertionError("global file scan")):
            outgoing = self.call(D, "send", D, "main", "progress")
            self.call("main", "receipt", "M2", "--accept", "seen")
            self.call("main", "send", "main", D, "verify")
            report = self.call(D, "report", D, "--current", "checking", "--next", "submit")
            receipt = self.call(D, "receipt", "M3", "--accept", "checked")
            submit = self.case.submit(D)
        self.assertEqual(set(outgoing), {"message"})
        self.assertEqual(set(receipt), {"message"})
        self.assertIn("M3", str(report["checks"]))
        self.assertFalse(submit["checks"])
        for result in (report, submit):
            self.assertEqual(result["ready"] + result["queued"] + result["dependency_ready"], [])
            self.assertNotIn("coordination", result)
            self.assertNotRegex(str(result), "PRIVATE|Map-X-1|M1|exclusive note")
        self.assertEqual(submit["seq"], self.call("main", "verify")["seq"])

    def test_current_common_plan_and_own_hook_receipts_remain_available(self):
        store = self.case.store
        with store.edit("sample", owner=principal("main")) as (s, db, *_):
            s["versions"][0]["reason"] = "PRIVATE"
            s["original"]["goal"] = "PRIVATE"
            s["gates"]["issues"] = ["PRIVATE"]
            db.execute("INSERT INTO archive VALUES (?,?,?)", ("sample", "V0", '{"goal":"PRIVATE"}'))
            for thread in (C, D, "main"):
                store.log_hook(db, s, {}, "PreToolUse", principal(thread))
        self.assertEqual(len(self.call("main", "plans")), 2)
        self.assertEqual(len(self.call("main", "receipts")), 3)
        worker = self.call(D, "status")
        self.assertNotIn("PRIVATE", str(worker))
        with patch.dict(os.environ, CODEX_THREAD_ID=D, CODEX_SESSION_ID="main"):
            online = runtime.snapshot(store, "sample", online=True, worker=principal(D))
        self.assertNotIn("coordination", online)
        self.assertNotIn("PRIVATE", str(online))
        self.assertEqual(self.call(D, "plans"), [worker["plan"]])
        self.assertEqual(worker["plan"]["requirements"], fixture.plan()["requirements"])
        (own,) = self.call(D, "receipts")
        self.assertEqual(own["subject"], principal(D)[:16])
        for command in ("plans", "receipts"):
            with self.assertRaises(SwarmError):
                self.call("unknown", command)
