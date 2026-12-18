"""RC3 peer protocol. Real controller transactions, synthetic identities and launch states."""

from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap  # noqa: F401
import swarm
from swarm_it import controller, exchange, model, quality
from swarm_it.common import SwarmError, digest
from swarm_it.records import plan_hash
from swarm_it.store import Store, principal

A, B, C, D, E = "API-X-1", "UI-X-1", "Map-X-1", "Map-Y-1", "Test-X-1"


def task(name, variants="X", **options):
    return {
        "id": name,
        "title": name,
        "acceptance": "Verify true type and value",
        "requirements": ["R1"],
        "depends": [],
        "variants": [dict(id=code, tool="Python", reason="Offline test", checks=[]) for code in variants],
        **options,
    }


def plan():
    return {
        "version": "V1",
        "goal": "Offline interface checks",
        "planner": "Independent cross-checks",
        "clarifications": ["Use exact amounts"],
        "requirements": [dict(id="R1", text="Contract", acceptance="Integer cents")],
        "tasks": [
            task("API", peers=["UI"]),
            task("UI", peers=["API"]),
            task("Map", "XY"),
            task("Test", "XYZW", depends=["API"]),
        ],
    }


class ExchangeReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root)
        self.home = self.store.directory("sample")
        state = model.initial("sample", plan(), 5)
        model.confirm(state, plan_hash(state["plan"]), "fixture")
        for row in model.reserve(state, 5):
            key = row["key"]
            model.start(state, key, "/root/" + key, principal(key))
        self.store.create(state, principal("main"))
        self.parser = swarm.parser()
        for key in (A, B, C, D):
            self.write(key, "answer.txt", key)

    def invoke(self, who, *args):
        cmd = self.parser.parse_args(["--root", str(self.root), "--run", "sample", *args])
        with patch.dict(os.environ, CODEX_THREAD_ID=who, CODEX_SESSION_ID="main"):
            return controller.execute(cmd)

    def write(self, key, name, data):
        folder = self.home / "work" / key
        folder.mkdir(exist_ok=True, parents=True)
        (folder / name).write_bytes(data.encode("utf8"))

    def submit(self, who):
        return self.invoke(who, "submit", who, "--file", "answer.txt", "--evidence", "Ran parser")

    def handoff(self, filenames, *extra):
        paths = [x for name in filenames for x in ("--file", name)]
        result = self.invoke(A, "send", A, B, "Integer cents", "--kind", "handoff", *paths, *extra)
        return result["message"]["id"]

    def reject_and_correct(self, mid):
        self.invoke(B, "receipt", mid, "--reject", "Wrong currency unit")
        self.invoke("main", "correct", A, "--message", mid, "--instruction", "Convert USD to cents")
        self.invoke(
            A,
            "report",
            A,
            "--ack",
            "Converting units",
            "--ack-id",
            "C1",
            "--current",
            "Adjust",
            "--next",
            "Retest",
        )

    def test_peers_are_opt_in_symmetric_and_dependency_free(self):
        for mode in ("unilateral", "self", "competing", "ancestor", "duplicate"):
            with self.subTest(mode=mode):
                p = plan()
                a, b, mapping, downstream = p["tasks"]
                if mode == "unilateral":
                    del b["peers"]
                elif mode == "self":
                    b["peers"].append("UI")
                elif mode == "competing":
                    a["variants"] = copy.deepcopy(mapping["variants"])
                elif mode == "ancestor":
                    b["depends"] = [downstream["id"]]
                else:
                    a["peers"].append("UI")
                with self.assertRaises(SwarmError):
                    model.validate(p)

    def test_no_candidate_cross_talk_or_cross_read(self):
        for other in (D, A, B, C):
            with self.subTest(other=other), self.assertRaises(SwarmError):
                self.invoke(C, "send", C, other, "Blind alternative")
        self.invoke(C, "send", C, "main", "Candidate private proof")
        for route in (("inbox", "--all"), ("status",)):
            self.assertNotIn("Candidate private proof", str(self.invoke(D, *route)))
        with self.assertRaises(SwarmError):
            self.invoke(D, "receipt", "M1", "--accept", "Read")
        self.invoke("main", "receipt", "M1", "--accept", "Verified")
        self.assertEqual(self.invoke(C, "inbox", "--all")["messages"][0]["status"], "accepted")

    def test_rejected_pair_must_preserve_paths_and_have_fresh_bytes(self):
        self.write(A, "unit", "dollar")
        mid = self.handoff(["answer.txt", "unit"])
        self.reject_and_correct(mid)
        self.write(A, "other", "misc")
        for paths in (["answer.txt"], ["answer.txt", "other"], ["answer.txt", "unit", "other"]):
            with self.subTest(paths=paths), self.assertRaises(SwarmError):
                self.handoff(paths, "--replace", mid)
        self.write(A, "unit", A)
        self.write(A, "answer.txt", "dollar")
        with self.assertRaises(SwarmError):
            self.handoff(["unit", "answer.txt"], "--replace", mid)
        self.write(A, "unit", "cent")
        self.write(A, "answer.txt", A)
        revised = self.handoff(["unit", "answer.txt"], "--replace", mid)
        with self.assertRaises(SwarmError):
            self.invoke(B, "receipt", revised, "--accept", "No unit", "--sha256", digest(A))
        self.invoke(
            B,
            "receipt",
            revised,
            "--accept",
            "Read integer",
            "--sha256",
            digest("cent"),
            "--sha256",
            digest(A),
        )
        first, second = self.invoke(A, "inbox", "--all")["messages"]
        self.assertEqual((first["status"], second["status"]), ("closed", "accepted"))
        self.assertEqual(first["correction"], "C1")
        self.assertEqual((self.home / "exchange" / digest("dollar")).read_bytes(), b"dollar")

    def test_rejected_replacement_preserves_older_chain_until_every_receipt(self):
        mid = self.handoff(["answer.txt"])
        self.reject_and_correct(mid)
        self.write(A, "answer.txt", "2")
        second = self.handoff(["answer.txt"], "--replace", mid)
        self.invoke(B, "receipt", second, "--reject", "Must be JSON")
        with self.assertRaises(SwarmError):
            self.handoff(["answer.txt"], "--replace", mid)
        self.invoke("main", "correct", A, "--message", second, "--instruction", "Use JSON object")
        self.invoke(
            A, "report", A, "--ack", "Format", "--ack-id", "C2", "--current", "Convert", "--next", "Send"
        )
        self.write(A, "answer.txt", '{"amount": 2}')
        third = self.handoff(["answer.txt"], "--replace", second)
        self.submit(C)
        for key in (A, B):
            with self.assertRaises(SwarmError):
                self.submit(key)
        self.invoke(B, "receipt", third, "--accept", "Object decoded", "--sha256", digest('{"amount": 2}'))
        statuses = [m["status"] for m in self.invoke(A, "inbox", "--all")["messages"]]
        self.assertEqual(statuses, ["closed", "closed", "accepted"])
        self.submit(A)
        self.submit(B)
        self.invoke("main", "review", A, "pass", "--evidence", "Verified JSON amount == 2")
        resolved = self.store.read("sample")["rows"][0]["corrections"]
        self.assertEqual([c["message"] for c in resolved], [mid, second])
        self.assertTrue(all(c["retest"] and c["passed"] for c in resolved))

    def test_stopped_sender_does_not_let_receiver_submit_an_orphaned_contract(self):
        mid = self.handoff(["answer.txt"])
        self.invoke("main", "stop", A, "--reason", "Worker stopped before transfer")
        self.assertEqual(self.invoke(B, "inbox", "--all")["messages"][0]["status"], "void")
        with self.assertRaises(SwarmError):
            self.submit(B)
        with self.assertRaises(SwarmError):
            self.invoke(B, "disposition", mid, "--evidence", "Ignore")
        self.submit(C)
        self.invoke("main", "disposition", mid, "--evidence", "Confirmed fixture never entered renderer")
        self.submit(B)

    def test_hard_input_rejection_is_not_a_regular_resend(self):
        self.submit(A)
        self.invoke("main", "review", A, "pass", "--evidence", "Checked integer")
        with self.store.edit("sample", owner=principal("main")) as (state, *_):
            quality.select(state, self.home, A, "Chosen producer")
            (row,) = model.reserve(state, 1)
            self.assertEqual(row["key"], E)
            model.start(state, E, "/root/consumer", principal(E))
            exchange.handoffs(state, row)
        self.write(E, "answer.txt", "Integration")
        (message,) = self.invoke(E, "inbox")["messages"]
        self.assertEqual((message["sender"], message["source"]), ("main", A))
        mid = message["id"]
        self.invoke(E, "receipt", mid, "--reject", "Missing schema requirement")
        with self.assertRaises(SwarmError):
            self.submit(E)
        with self.assertRaises(SwarmError):
            self.invoke("main", "send", "main", E, "Use this", "--replace", mid)
        self.invoke("main", "stop", E, "--reason", "Only affected consumer stopped")
        with self.store.edit("sample", owner=principal("main")) as (state, *_):
            quality.rework(state, "API", "Incompatible schema", self.home)
            exchange.retire(state)
        state = self.store.read("sample")
        self.assertEqual(exchange.get(state, mid)["status"], "void")
        self.assertEqual([r["key"] for r in model.available(state)[0]], ["API-X-2"])
        self.assertEqual(model.lookup(state, B)["status"], "running")
        self.assertFalse(model.lookup(state, "Test-X-2")["inputs"])

    def test_old_parent_or_old_round_cannot_ack_another_assignment(self):
        self.invoke("main", "send", "main", A, "Verify interface")
        state = self.store.read("sample")
        with patch.dict(os.environ, CODEX_SESSION_ID="stale"):
            with self.assertRaises(SwarmError):
                exchange.actor(state, principal(A), principal("main"))
        self.invoke("main", "stop", A, "--reason", "Agent stopped")
        with self.store.edit("sample", owner=principal("main")) as (state, *_):
            replacement = quality.retry(state, A, "Reassign")
            model.reserve(state, 1)
            model.start(state, replacement["key"], "new round", principal(A))
        self.assertFalse(self.invoke(A, "inbox", "--all")["messages"])
        with self.assertRaises(SwarmError):
            self.invoke(A, "receipt", "M1", "--accept", "Old round")
