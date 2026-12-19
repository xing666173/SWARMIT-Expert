"""CLI rendering over a disposable ledger and synthetic thread identities."""

import copy
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import test_rc3_exchange_review as fixture
import swarm
from test_rc3_exchange_review import A, B, C, D
from swarm_it import concise, controller
from swarm_it.common import digest


class ConciseCLI(unittest.TestCase):
    def setUp(self):
        self.case = fixture.ExchangeReview()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def cli(self, who, *args, brief=True, code=0):
        cmd = ["--root", str(self.case.root), "--run", "sample"]
        if brief:
            cmd.append("--brief")
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.dict("os.environ", CODEX_THREAD_ID=who, CODEX_SESSION_ID="main"),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            result = swarm.main([*cmd, *args])
        self.assertEqual(result, code, err.getvalue())
        stdout = out.getvalue()
        if stdout:
            self.assertFalse(err.getvalue())
            self.assertEqual(stdout.count("\n") == 1, brief)
            return json.loads(stdout)
        self.assertEqual(code, 2)
        return json.loads(err.getvalue())

    def test_status_and_watch_keep_actions_and_proof_without_replaying_history(self):
        self.cli(
            A,
            "report",
            A,
            "--current",
            "recheck",
            "--next",
            "integration",
            "--blocker",
            "missing column",
            "--file",
            "answer.txt",
            "--evidence",
            "check header",
        )
        self.cli("main", "correct", A, "--instruction", "add missing column")
        full = self.cli("main", "status", brief=False)
        brief = self.cli("main", "status")
        for key in ("fingerprint", "participation", "gates", "confirmed", "seq", "phase"):
            self.assertEqual(brief[key], full[key])
        self.assertEqual(brief["plan"]["version"], full["plan"]["version"])
        self.assertTrue(full["events"])
        self.assertNotIn("events", brief)
        self.assertNotIn("original", brief)
        self.assertLess(len(json.dumps(brief)), len(json.dumps(full)) // 2)
        row = next(r for r in brief["rows"] if r["key"] == A)
        self.assertEqual((row["done"], row["total"], row["blocker"]), (0, 0, "missing column"))
        self.assertEqual(row["evidence"], ["check header"])
        self.assertEqual(row["artifacts"][0]["sha256"], digest(A))
        self.assertEqual(row["corrections"][0]["id"], "C1")
        self.assertNotIn("history", row)
        watch = self.cli("main", "watch")
        original = self.cli("main", "watch", brief=False)
        for key in ("ready", "queued", "dependency_ready", "gate_issues", "checks", "participation"):
            self.assertEqual(watch[key], original[key])
        self.assertEqual(watch["coordination"]["actions"], original["coordination"]["actions"])
        self.assertEqual(watch["coordination"]["actions"][0]["actor"], A)
        self.assertNotIn("competitions", watch["coordination"])

    def test_messages_keep_hashes_and_explicit_history_with_worker_scope(self):
        sent = self.cli(A, "send", A, B, "sample", "--kind", "handoff", "--file", "answer.txt")
        message = sent["message"]
        self.assertEqual(message["files"][0]["sha256"], digest(A))
        self.assertEqual(self.cli(B, "inbox")["messages"], [message])
        self.assertEqual(self.cli(B, "status")["messages"], [message])
        signed = self.cli(B, "receipt", message["id"], "--accept", "read", "--sha256", digest(A))
        self.assertEqual(signed["message"]["ack"], "read")
        self.assertFalse(self.cli("main", "status")["messages"])
        self.assertEqual(self.cli(A, "inbox", "--all")["messages"], [signed["message"]])
        self.cli(C, "report", C, "--current", "private progress", "--next", "review")
        self.cli(C, "send", C, "main", "private draft")
        for cmd in ("status", "inbox", "watch"):
            result = self.cli(D, cmd)
            self.assertNotIn("private", str(result))
            self.assertNotIn("coordination", result)
        self.assertEqual([row["key"] for row in self.cli(D, "status")["rows"]], [D])

    def test_pause_stale_input_and_projection_recovery(self):
        seq = self.cli("main", "status")["seq"]
        paused = self.cli("main", "pause", "--reason", "audit failure")
        self.assertEqual((paused["phase"], paused["pause"]), ("paused", "audit failure"))
        self.assertTrue(any(a["kind"] == "hold" for a in paused["coordination"]["actions"]))
        self.assertEqual(self.cli(A, "status")["pause_reason"], "Paused")
        args = ("--expect", str(seq), "finding", "fixture", "stale")
        rejected = self.cli("main", *args, code=2)
        self.assertIn("changed", rejected["error"])
        self.assertEqual(rejected, self.cli("main", *args, brief=False, code=2))
        self.assertEqual(self.cli("main", "status")["seq"], paused["seq"])
        f = self.case.home / "progress.md"
        f.write_bytes(b"external edit")
        repaired = self.cli("main", "recover", "--preserve")
        self.assertTrue(repaired["restored"])
        self.assertEqual((Path(repaired["backup"]) / f.name).read_bytes(), b"external edit")
        self.assertEqual(self.cli("main", "verify")["verified"][f.name], digest(f.read_bytes()))

    def test_failed_preflight_and_message_instructions_pass_through(self):
        failure = dict(ok=False, issues=["unverified"], not_observed=["SubagentStop"], backup="review")
        with patch.object(controller, "execute", return_value=failure) as execute:
            self.assertEqual(self.cli("main", "preflight", code=2), failure)
            execute.assert_called_once()
        reply = dict(message={"id": "M1"}, instructions=[{"key": A}], state_changed=True)
        for command in ("send", "receipt"):
            self.assertEqual(concise.project(command, reply), reply)

    def test_affected_consumers_survive_without_mutating_snapshot(self):
        state = self.case.invoke("main", "status")
        route = dict(id="M2", source=A, recipient=B, affected=["API", "Test"])
        state["coordination"].update(edges=[dict(id="M1"), route])
        original = copy.deepcopy(state)
        result = concise.project("status", state)
        self.assertEqual(state, original)
        self.assertEqual(result["coordination"]["edges"], [route])
