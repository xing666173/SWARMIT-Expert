"""Checks over detached snapshots. Controller paths use real files and synthetic host identities."""

import copy
import json
import unittest

import test_rc3_exchange_review as fixture
from swarm_it import coordination, exchange, model, quality, runtime
from swarm_it.common import digest
from test_rc3_exchange_review import A, B, C, D, E


class Coordination(unittest.TestCase):
    def setUp(self):
        self.case = fixture.ExchangeReview()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.read = lambda: self.case.store.read("sample")
        self.call = self.case.invoke

    def analyze(self, state=None):
        state = self.read() if state is None else state
        before = copy.deepcopy(state)
        result = coordination.analyze(state)
        self.assertEqual(before, state)
        self.assertEqual(result, coordination.analyze(state))
        self.assertEqual(result["version"], state["plan"]["version"])
        self.assertEqual(result["seq"], state["seq"])
        return result

    def test_plan_relationships_do_not_prove_messages(self):
        s = self.read()
        out = self.analyze(s)
        self.assertEqual(out["peers"], [dict(left=A, right=B, active=True)])
        self.assertEqual(
            out["competitions"],
            [
                dict(task="Map", keys=[C, D]),
                dict(task="Test", keys=[E, "Test-Y-1", "Test-Z-1", "Test-W-1"]),
            ],
        )
        self.assertFalse(out["edges"])
        self.assertFalse(out["actions"])
        model.lookup(s, B)["host_stopped"] = "fixture"
        self.assertFalse(self.analyze(s)["peers"][0]["active"])
        self.assertFalse(self.analyze(model.intake("run", "Offline"))["peers"])

    def test_directions_and_minimal_projection(self):
        for a, b in [(A, B), (B, A), (A, "main"), ("main", A)]:
            self.call(a, "send", a, b, "CONFIDENTIAL")
        out = self.analyze()
        self.assertEqual([e["direction"] for e in out["edges"]], ["peer", "peer", "up", "down"])
        self.assertEqual([e["actor"] for e in out["edges"]], [B, A, "main", A])
        self.assertEqual(out["counts"]["open"], 4)
        self.assertNotIn("CONFIDENTIAL", json.dumps(out))
        self.assertNotIn("/root/", json.dumps(out))
        self.assertNotIn(model.lookup(self.read(), A)["subject"], json.dumps(out))

    def test_rejected_peer_requires_linked_instruction_and_real_receipt(self):
        mid = self.case.handoff(["answer.txt"])
        self.call(B, "receipt", mid, "--reject", "Incorrect")
        self.assertEqual(self.analyze()["edges"][0]["actor"], "main")
        self.call("main", "correct", A, "--message", mid, "--instruction", "fix it")
        out = self.analyze()
        self.assertEqual(out["corrections"][0]["status"], "ack")
        self.assertEqual(len(out["actions"]), 1)
        self.assertEqual(out["actions"][0]["actor"], A)
        self.call(A, "report", A, "--current", "fixing", "--next", "verify", "--ack", "receipt")
        out = self.analyze()
        self.assertEqual(out["edges"][0]["correction"], "C1")
        self.assertIn("换版", out["actions"][0]["action"])
        self.case.write(A, "answer.txt", "fixed")
        new = self.case.handoff(["answer.txt"], "--replace", mid)
        out = self.analyze()
        self.assertEqual(out["counts"]["open"], 2)
        self.assertEqual(out["edges"][1]["replaces"], mid)
        self.assertEqual([a["actor"] for a in out["actions"]], [B])
        self.call(B, "receipt", new, "--accept", "Verified", "--sha256", digest("fixed"))
        out = self.analyze()
        self.assertFalse(out["counts"]["open"])
        self.assertEqual(out["corrections"][0]["status"], "rework")
        self.assertEqual(out["actions"][0]["actor"], A)
        self.case.submit(A)
        out = self.analyze()
        self.assertEqual(out["corrections"][0]["status"], "review")
        self.assertEqual([a["actor"] for a in out["actions"]], ["main"])
        s = self.read()
        model.review(s, A, True, "Independent retest")
        out = self.analyze(s)
        self.assertEqual(out["corrections"][0]["status"], "passed")
        self.assertFalse(out["actions"])
        model.lookup(s, A)["artifacts"][0]["sha256"] = "different"
        self.assertEqual(self.analyze(s)["corrections"][0]["status"], "conflict")

    def test_successive_rejections_only_prompt_latest(self):
        mid = self.case.handoff(["answer.txt"])
        self.case.reject_and_correct(mid)
        self.case.write(A, "answer.txt", "new")
        new = self.case.handoff(["answer.txt"], "--replace", mid)
        self.call(B, "receipt", new, "--reject", "still wrong")
        out = self.analyze()
        self.assertEqual([(a["id"], a["actor"]) for a in out["actions"]], [(new, "main")])
        self.call("main", "correct", A, "--message", new, "--instruction", "try again")
        out = self.analyze()
        self.assertEqual([a["id"] for a in out["actions"]], ["C2"])

    def test_only_first_unacknowledged_instruction_per_worker(self):
        for key in [A, B]:
            model_cmd = ("main", "correct", key, "--instruction")
            self.call(*model_cmd, "test one")
            self.call(*model_cmd, "test two")
        out = self.analyze()
        self.assertEqual([(a["actor"], a["id"]) for a in out["actions"]], [(A, "C1"), (B, "C1")])
        self.assertEqual(out["counts"]["corrections"], 4)

    def test_rejected_source_and_superseded_inputs(self):
        s = self.read()
        source, consumer = model.lookup(s, A), model.lookup(s, E)
        source.update(status="selected", artifacts=[{"path": "answer.txt", "sha256": digest(A)}])
        consumer.update(status="running", inputs={"API": A})
        s["selected"]["API"] = A
        exchange.handoffs(s, consumer)
        out = self.analyze(s)
        self.assertEqual((out["counts"]["down"], out["counts"]["source"]), (1, 1))
        self.assertEqual(out["edges"][0]["source"], A)
        self.assertEqual(out["actions"][0]["actor"], E)
        s["messages"][0].update(status="rejected", ack="Invalid source")
        out = self.analyze(s)
        self.assertEqual(out["actions"][0]["actor"], "main")
        self.assertEqual(set(out["edges"][0]["affected"]), {"API", "Test"})
        self.assertNotIn("换版", out["actions"][0]["action"])
        consumer["inputs"] = {"API": "API-X-2"}
        self.assertEqual(self.analyze(s)["actions"][0]["kind"], "conflict")

    def test_void_and_retry_keep_old_address(self):
        mid = self.case.handoff(["answer.txt"])
        s = self.read()
        model.stop(s, A, "Stopped")
        exchange.retire(s)
        new = quality.retry(s, A, "Fresh worker")
        out = self.analyze(s)
        self.assertEqual(out["edges"][0]["sender"], A)
        self.assertTrue(out["edges"][0]["historical"])
        self.assertEqual(out["actions"][0]["kind"], "disposition")
        self.assertEqual(out["peers"][0]["left"], new["key"])
        self.assertFalse(out["peers"][0]["active"])
        exchange.disposition(s, mid, "No handoff needed")
        self.assertFalse(self.analyze(s)["actions"])

    def test_stale_pause_terminal_and_changed_version(self):
        self.call("main", "send", "main", A, "check")
        s = self.read()
        model.lookup(s, A)["stale"] = True
        out = self.analyze(s)
        self.assertEqual(out["counts"]["stale"], 1)
        self.assertEqual(out["actions"][0]["kind"], "stale")
        model.pause(s, "pause")
        out = self.analyze(s)
        self.assertFalse(any(a["kind"] == "receipt" for a in out["actions"]))
        self.assertFalse(out["peers"][0]["active"])
        self.assertFalse(out["edges"][0]["actor"])
        s["phase"] = "cancelled"
        self.assertFalse(self.analyze(s)["actions"])
        s["plan"]["version"] = "V2"
        out = self.analyze(s)
        self.assertFalse(out["edges"])
        self.assertFalse(out["peers"])

    def test_main_revises_own_note_without_worker_correction(self):
        self.call("main", "send", "main", A, "check")
        self.call(A, "receipt", "M1", "--reject", "bad")
        (item,) = self.analyze()["actions"]
        self.assertEqual(item["actor"], "main")
        self.assertEqual(item["kind"], "replace")
        s = self.read()
        s["messages"][0]["replacement"] = "missing"
        self.assertEqual(self.analyze(s)["actions"][0]["kind"], "conflict")

    def test_status_watch_and_board_exclude_worker_view(self):
        self.case.handoff(["answer.txt"])
        expected = self.analyze()
        self.assertEqual(self.call("main", "status")["coordination"], expected)
        self.assertEqual(self.call("main", "watch")["coordination"], expected)
        self.assertEqual(runtime.snapshot(self.case.store, "sample", online=True)["coordination"], expected)
        self.assertNotIn("coordination", self.call(C, "status"))
        self.assertNotIn("coordination", self.read())

    def test_prefix_task_ids_do_not_reverse_pair(self):
        p = fixture.plan()
        p["tasks"] = [fixture.task("X", peers=["X-1"]), fixture.task("X-1", peers=["X"])]
        s = model.initial("sample", p, 2)
        s.update(phase="active", confirmed=True)
        for r in s["rows"]:
            r.update(status="running")
        s["messages"] = [
            dict(id="M1", version="V1", status="pending", kind="note", sender="X-X-1", recipient="X-1-X-1")
        ]
        self.assertEqual(self.analyze(s)["actions"][0]["kind"], "receipt")

    def test_stopped_host_only_prompted_once(self):
        self.call("main", "send", "main", A, "note")
        self.case.handoff(["answer.txt"])
        s = self.read()
        model.lookup(s, A)["host_stopped"] = "stopped"
        out = self.analyze(s)
        self.assertEqual([(a["key"], a["kind"]) for a in out["actions"]], [(A, "stop")])
        self.assertTrue(all(e["actor"] == "main" for e in out["edges"]))

    def test_failed_retest_and_retry_never_authorize_old_correction(self):
        self.call("main", "correct", A, "--instruction", "fix")
        self.call(A, "report", A, "--current", "fixing", "--next", "verify", "--ack", "receipt")
        self.case.submit(A)
        s = self.read()
        model.review(s, A, False, "proof missing")
        out = self.analyze(s)
        self.assertEqual(out["corrections"][0]["status"], "failed")
        self.assertEqual(out["actions"][0]["kind"], "retry")
        quality.retry(s, A, "try again")
        out = self.analyze(s)
        self.assertEqual(out["corrections"][0]["status"], "retired")
        self.assertFalse(out["actions"])

    def test_old_order_replacement_cycle_yields_conflict_not_hang(self):
        for _ in range(2):
            self.call("main", "send", "main", A, "note")
        s = self.read()
        for msg, ref in zip(s["messages"], ["M2", "M1"], strict=True):
            msg.update(status="rejected", replaces=ref, replacement=ref)
        self.assertEqual([a["kind"] for a in self.analyze(s)["actions"]], ["conflict", "conflict"])
