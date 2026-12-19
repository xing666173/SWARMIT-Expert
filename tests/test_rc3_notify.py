"""RC3 synthetic hook delivery. Uses isolated disk, HTTP and Python controller fixtures."""

import json
import unittest
from pathlib import Path

import bootstrap  # noqa: F401
import test_runtime
from swarm_it import hooks, model, runtime
from swarm_it.store import principal


def alert(mid, sender, recipient, status="pending", version="V1"):
    return {
        "id": mid,
        "version": version,
        "sender": sender,
        "recipient": recipient,
        "status": status,
        "text": "PRIVATE message",
        "ack": "PRIVATE reply",
        "resolution": "PRIVATE decision",
        "files": [{"path": "PRIVATE"}],
    }


class Notifications(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire
        self.one, self.two, self.three = self.flow.dispatch(3)
        self.a, self.b, self.c = [order["key"] for order in (self.one, self.two, self.three)]
        self.state = self.flow.store.read("alpha")
        self.state["messages"] = [
            alert("M1", "main", self.a),
            alert("M2", self.a, self.b),
            alert("M3", self.b, self.a, "rejected"),
            alert("M4", self.c, "main"),
            alert("M5", self.a, self.b, "accepted"),
            alert("M6", self.c, self.a, "closed"),
            alert("M7", self.a, self.b, "void"),
            alert("M8", self.a, self.b, version="OLD"),
            alert("PRIVATE", self.a, self.b),
        ]

    def decode(self, text):
        self.assertLess(len(text), 4096)
        self.assertNotIn("PRIVATE", text)
        return json.loads(text[text.index("{") :])

    def context(self, actor="root", *, full=True):
        text = runtime.context(
            self.state, principal(actor), principal("root"), {"subExcel.md": "f" * 64}, full
        )
        return self.decode(text)

    def test_pending_messages_scoped_by_binding_and_visibility(self):
        self.state["selected"] = {"old": "unrelated-key"}
        model.lookup(self.state, self.b)["inputs"] = {"upstream": "permitted-key"}
        for full in (False, True):
            main = self.context(full=full)
            self.assertEqual(main["inbox"], ["M4"])
            self.assertEqual(main["rejected"], ["M3"])
            self.assertEqual(main["awaiting_receipt"], ["M1", "M2"])
            a = self.context(self.a, full=full)
            b = self.context(self.b, full=full)
            self.assertEqual(a["inbox"], ["M1"])
            self.assertEqual(a["awaiting_receipt"], ["M2"])
            self.assertNotIn("rejected", a)
            self.assertEqual(b["inbox"], ["M2"])
            self.assertEqual(b["rejected"], ["M3"])
            self.assertNotIn("awaiting_receipt", b)
            for key in (self.a, self.c, "unrelated-key"):
                self.assertNotIn(key, str(b))
            if full:
                self.assertEqual(b["selected"], ["permitted-key"])
        unknown = self.context("unattached")
        self.assertEqual(unknown["selected"], [])
        self.assertNotIn("inbox", unknown)
        self.assertNotIn("awaiting_receipt", unknown)
        self.assertNotIn("rejected", unknown)

    def test_receipt_visibility_ends_with_round_or_source(self):
        row = model.lookup(self.state, self.a)
        row["corrections"] = [{"id": "C1", "instruction": "PRIVATE", "ack": ""}]
        for change in (
            {"host_stopped": "observed"},
            {"invalid_source": "retired"},
            {"status": "submitted"},
            {"status": "stopped"},
            {"status": "superseded"},
        ):
            orig = row.copy()
            row.update(change)
            body = self.context(self.a)
            self.assertNotIn("inbox", body)
            self.assertNotIn("ack_next", body)
            self.assertEqual(body["pending_ack"], [])
            row.clear()
            row.update(orig)

    def test_large_queues_are_limited_valid_json(self):
        self.state["messages"] = [alert(f"M{i}", self.a, self.b) for i in range(1, 151)]
        body = self.context(self.b)
        self.assertEqual(body["inbox"], [f"M{i}" for i in range(1, 13)])
        self.assertTrue(body["truncated"])
        row = model.lookup(self.state, self.b)
        row.update(blocker="PRIVATE", corrections=[{"id": "C1", "ack": ""}])
        self.state["rows"] = [dict(row, key="X" * 96 + str(i)) for i in range(30)]
        body = self.context()
        self.assertTrue(body["truncated"])
        self.assertTrue(body["ack_next"])
        self.assertTrue(body["awaiting_receipt"])

    def test_paused_callbacks_keep_pending_ids_but_prompt_only_safe_actions(self):
        def observe(actor=None):
            out = self.fire("PostToolUse", child=actor, tool_name="Bash")["hookSpecificOutput"]
            text = out["additionalContext"]
            body = self.decode(text)
            hint = text.partition("{")[0]
            if body["phase"] == "paused":
                self.assertNotRegex(hint, "receipt|--ack|disposition|Resolve blocker")
                self.assertEqual(body["ack_next"], [[self.a, "C1"]])
                self.assertEqual(body["inbox" if actor else "awaiting_receipt"], ["M1"])
            return hint

        self.cmd("send", "main", self.a, "PRIVATE note")
        self.cmd("correct", self.a, "--instruction", "PRIVATE fix")
        self.cmd("pause", "--reason", "PRIVATE pause")
        self.assertIn("verify stops", observe())
        self.assertIn("report --hold", observe(self.a))
        for key in (self.a, self.b, self.c):
            self.cmd("report", key, "--current", "saved", "--next", "wait", "--hold", as_child=key)
        waiting = observe(self.a)
        self.assertIn("wait", waiting)
        self.assertNotIn("--hold", waiting)
        self.cmd("resume", "--evidence", "checked")
        resumed = observe(self.a)
        self.assertIn("receipt", resumed)
        self.assertIn("--ack-id", resumed)

    def test_paused_main_defers_disposition_and_stopped_worker_does_not_report(self):
        self.state["messages"][6]["needs_check"] = True
        model.lookup(self.state, self.a)["host_stopped"] = "stopped"
        model.pause(self.state, "PRIVATE pause")
        hashes = {"subExcel.md": "f" * 64}
        owner = principal("root")
        main = runtime.context(self.state, owner, owner, hashes, True)
        self.assertEqual(self.decode(main)["disposition"], ["M7"])
        self.assertNotIn("disposition", main.partition("{")[0])
        worker = runtime.context(self.state, principal(self.a), owner, hashes, True)
        self.assertNotIn("--hold", worker)

    def test_real_controller_correction_lifecycle_and_inert_receipts(self):
        key = self.a
        self.cmd("report", key, "--current", "run", "--next", "fix", "--blocker", "PRIVATE", as_child=key)
        for note in ("a", "b"):
            self.cmd("correct", key, "--instruction", "PRIVATE " + note)

        def observe(actor=None):
            out = self.fire("PostToolUse", child=actor, tool_name="Bash")["hookSpecificOutput"]
            return self.decode(out["additionalContext"])

        before = self.cmd("verify")
        main = observe()
        self.assertEqual(main["blocked"], [key])
        self.assertEqual(main["ack_next"], [[key, "C1"]])
        self.assertNotIn("ack_next", observe(self.b))
        self.assertEqual(observe(key)["ack_next"], [[key, "C1"]])
        self.assertEqual(before, self.cmd("verify"))
        for cid in ("C1", "C2"):
            self.assertEqual(observe(key)["ack_next"], [[key, cid]])
            self.cmd(
                "report",
                key,
                "--current",
                "fix",
                "--next",
                "test",
                "--ack",
                "PRIVATE receipt",
                "--ack-id",
                cid,
                as_child=key,
            )
        self.assertNotIn("ack_next", observe(key))
        self.assertNotIn("blocked", observe())
        (Path(self.one["directory"]) / "result.txt").write_text("new", "utf-8")
        self.cmd(
            "report",
            key,
            "--done",
            len(self.one["checks"]),
            "--current",
            "done",
            "--next",
            "submit",
            "--file",
            "result.txt",
            as_child=key,
        )
        self.cmd("submit", key, "--file", "result.txt", "--evidence", "PRIVATE new", as_child=key)
        self.fire("SubagentStop", child=key)
        self.assertEqual(observe()["retest"], [key])
        self.assertNotIn("retest", observe(self.b))
        self.cmd("review", key, "pass", "--evidence", "PRIVATE independent")
        self.assertNotIn("retest", observe())

    def test_permission_and_stop_never_inject_or_grant(self):
        context = runtime.context(
            self.state, principal(self.b), principal("root"), {"subExcel.md": "f" * 64}, False
        )
        self.assertIn("inbox", context)
        self.assertIn("receipt", context)
        for event in hooks.EVENTS:
            out = hooks._response(event, context=context)
            if event in hooks.CONTEXT_EVENTS:
                self.assertEqual(out["hookSpecificOutput"]["additionalContext"], context)
            else:
                self.assertEqual(out, {})
        denied = hooks._response("PreToolUse", context=context, deny="cancel")
        self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNotIn("additionalContext", denied["hookSpecificOutput"])


if __name__ == "__main__":
    unittest.main()
