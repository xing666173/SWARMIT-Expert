"""Controller checks using a temporary isolated ledger, real files and synthetic actors."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_rc3_exchange_review as fixture
from test_rc3_exchange_review import A, B, C, D
from swarm_it import controller, exchange, model, quality
from swarm_it.common import SwarmError, digest


class RelayCases(unittest.TestCase):
    def setUp(self):
        self.case = fixture.ExchangeReview()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.call = self.case.invoke
        self.handoff = self.case.handoff
        self.write = self.case.write
        self.read = lambda: self.case.store.read("sample")

    def test_reverting_acknowledged_bytes_cannot_be_hidden_by_new_log(self):
        mid = self.handoff(["answer.txt"])
        self.case.reject_and_correct(mid)
        self.write(A, "answer.txt", "cent")
        new = self.handoff(["answer.txt"], "--replace", mid)
        self.call(B, "receipt", new, "--accept", "Reviewed", "--sha256", digest("cent"))
        for content in [A, "cent"]:
            self.assertEqual((self.case.home / "exchange" / digest(content)).read_text(), content)
        self.write(A, "answer.txt", A)
        self.write(A, "extra", "new")
        with self.assertRaisesRegex(SwarmError, "重新交接"):
            self.call(A, "submit", A, "--file", "answer.txt", "--file", "extra", "--evidence", "Tested")

    def test_changed_source_and_duplicate_receipt_do_not_commit(self):
        mid = self.handoff(["answer.txt"])
        before = self.read()["seq"]
        self.write(A, "answer.txt", "drift")
        args = B, "receipt", mid, "--accept", "verified", "--sha256", digest(A)
        with self.assertRaises(SwarmError):
            self.call(*args)
        self.assertEqual(self.read()["seq"], before)
        self.write(A, "answer.txt", A)
        self.call(*args)
        with self.assertRaises(SwarmError):
            self.call(*args)
        self.assertEqual(self.read()["seq"], before + 1)

    def test_pending_rejects_wrong_actor_and_cannot_impersonate_correction(self):
        self.call("main", "correct", A, "--instruction", "Measure x")
        with self.assertRaisesRegex(SwarmError, "亲自回执"):
            self.call("main", "report", A, "--current", "done", "--next", "test", "--ack", "OK")
        with self.assertRaises(SwarmError):
            self.call(C, "send", A, B, "forged")
        with self.assertRaises(SwarmError):
            self.call("main", "submit", C, "--file", "answer.txt", "--evidence", "no worker activity")

    def test_concurrent_main_messages_and_recovery(self):
        # Same actor across concurrent transactions. Never race mutations of os.environ.
        def send(n):
            cmd = self.case.parser.parse_args(
                ["--root", str(self.case.root), "--run", "sample", "send", "main", B, f"step {n}"]
            )
            return controller.execute(cmd)["message"]["id"]

        with patch.dict("os.environ", CODEX_THREAD_ID="main", CODEX_SESSION_ID="main"):
            with ThreadPoolExecutor(max_workers=4) as pool:
                ids = list(pool.map(send, range(8)))
        self.assertEqual(set(ids), {f"M{i}" for i in range(1, 9)})
        self.assertEqual(len(self.call(B, "inbox")["messages"]), 8)
        with self.assertRaises(SwarmError):
            self.case.submit(B)
        for mid in ids:
            self.call(B, "receipt", mid, "--accept", "Checked " + mid)
        self.assertFalse(self.call(B, "inbox")["messages"])
        f = self.case.home / "subExcel.md"
        saved = f.read_bytes()
        f.unlink()
        self.call("main", "recover", "--preserve")
        self.assertEqual(f.read_bytes(), saved)
        self.assertEqual(len(self.call("main", "verify")["verified"]), 4)

    def test_same_task_sibling_history_not_in_status(self):
        self.call(C, "report", C, "--current", "private candidate", "--next", "comparison")
        state = self.call(D, "status")
        self.assertEqual([r["key"] for r in state["rows"]], [D])
        self.assertNotIn("private candidate", json.dumps(state))

    def test_rejection_blocks_other_consumers_of_same_source_only(self):
        s = self.read()
        s["plan"]["tasks"].append(fixture.task("Other", depends=["API"]))
        other = model.add_row(s, s["plan"]["tasks"][-1], s["plan"]["tasks"][-1]["variants"][0])
        s["messages"] = [
            dict(id="M1", version="V1", status="rejected", source=A, recipient=fixture.E, sender="main")
        ]
        self.assertIn("Other", quality.affected(s, "API"))
        with self.assertRaises(SwarmError):
            exchange.ensure_clear(s, other["key"])
        exchange.ensure_clear(s, B)


class CompleteRelay(unittest.TestCase):
    """Eight workers with the production floor and CLI, synthetic host, real files and loopback server."""

    def test_eight_workers_reject_correct_select_handoff_verify_and_deliver(self):
        import test_rc3_floor
        import test_runtime
        import urllib.request
        from pathlib import Path

        flow = test_runtime.Workflow()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        flow.floor_fixture.stop()
        call = flow.run_cmd
        plan = flow.project / "relay.json"
        plan.write_text(json.dumps(dict(test_rc3_floor.plan(), version="V2")), encoding="utf8")
        flow.init = call("revise", plan, "--reason", "eight-person test plan")
        flow.ready()
        peer, producer, first = flow.dispatch(3)
        a, b = peer["key"], producer["key"]
        f = Path(producer["directory"]) / "a.txt"
        f.write_bytes(b"bad")

        def handoff(*extra):
            return call("send", b, a, "Sample", "--kind", "handoff", "--file", f.name, *extra, as_child=b)[
                "message"
            ]["id"]

        mid = handoff()
        call("receipt", mid, "--reject", "Negative timestamp delta", as_child=a)
        call("correct", b, "--message", mid, "--instruction", "Keep ID and change last timestamp")
        # Neither the communication nor the correction prevents the other task from finishing.
        flow.finish(first)
        (second,) = flow.dispatch(1)
        call(
            "report",
            b,
            "--current",
            "recalc",
            "--next",
            "replace",
            "--ack-id",
            "C1",
            "--ack",
            "Changing time",
            "--file",
            f.name,
            as_child=b,
        )
        f.write_text("verified " + b, encoding="utf8")
        new = handoff("--replace", mid)
        call(
            "receipt", new, "--accept", "independently read", "--sha256", digest(f.read_bytes()), as_child=a
        )
        flow.finish(producer)
        flow.finish(peer)
        flow.finish(second)
        alternatives = flow.dispatch(3)
        self.assertEqual({job["key"] for job in alternatives}, {"P03-C-1", "P03-D-1", "P03-E-1"})
        for job in alternatives:
            flow.finish(job)
        for job in [peer, producer, second]:
            call("select", job["key"], "--reason", "accept reviewed")
        (last,) = flow.dispatch()
        self.assertEqual(len(last["inputs"]), 3)
        self.assertEqual(len(call("inbox", as_child=last["key"])["messages"]), 3)
        flow.finish(last)
        call("select", last["key"], "--reason", "verification")
        call("integrate")
        for req in ["R1", "R2", "R3"]:
            call("accept", req, "--evidence", "fixture integration ok")
        call("deliver", "--evidence", "test only")
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            flow.server.url + "state", timeout=4
        ) as response:
            state = json.load(response)
        self.assertEqual(state["participation"]["reviewed"], 8)
        self.assertEqual(state["phase"], "delivered")
        self.assertEqual([m["status"] for m in state["messages"]], ["closed"] + ["accepted"] * 4)
        self.assertEqual(len(call("verify")["verified"]), 4)
