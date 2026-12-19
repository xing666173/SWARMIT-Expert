"""Synthetic Codex events, real temporary four-file projections and receipts."""

import json
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_runtime
from swarm_it import common, runtime
from swarm_it.store import principal
from test_review_runtime import Clock


class ToolContext(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire

    def tool(self, actor=None, *, event="PostToolUse"):
        out = self.fire(event, child=actor, tool_name="Bash")
        self.assertNotIn("systemMessage", out)
        self.assertNotIn("PRIVATE", str(out))
        return out.get("hookSpecificOutput", {}).get("additionalContext", "")

    def body(self, text):
        self.assertLess(len(text), 4096)
        return json.loads(text[text.index("{") :])

    def test_quiet_pairs_still_check_all_files_and_record_every_event(self):
        before = self.cmd("verify")
        original = {r["event"]: r["count"] for r in self.cmd("receipts")}
        output = [self.tool(event=event) for _ in range(10) for event in ("PreToolUse", "PostToolUse")]
        self.assertTrue(output[0])
        self.assertLessEqual(sum(map(bool, output)), 2)
        self.assertEqual(self.cmd("verify"), before)
        for item in self.cmd("receipts"):
            self.assertEqual(item["count"], original[item["event"]] + 10)
            self.assertEqual(item["seq"], before["seq"])
            self.assertEqual(item["record_hash"], common.digest(common.dumps(before["verified"])))
        self.cmd("finding", "note", "PRIVATE update")
        changed = self.body(self.tool())
        self.assertEqual(changed["rev"], before["seq"] + 1)
        self.assertEqual(changed["subExcel"], self.cmd("verify")["verified"]["subExcel.md"][:16])
        self.assertEqual(self.tool(), "")
        self.assertIn(
            "fingerprint",
            self.body(self.fire("UserPromptSubmit")["hookSpecificOutput"]["additionalContext"]),
        )

    def test_new_read_receipts_do_not_repeat_context_or_hide_other_changes(self):
        a, b = (order["key"] for order in self.flow.dispatch(2))
        for actor in (None, a, b):
            self.assertTrue(self.tool(actor))
        before = self.cmd("verify")
        for key in (a, b):
            self.cmd("read", key, as_child=key)
        after = self.cmd("verify")
        self.assertEqual(after["seq"], before["seq"] + 2)
        for actor in (None, a, b):
            self.assertEqual(self.tool(actor), "")
        receipts = [r for r in self.cmd("receipts") if r["event"] == "PostToolUse"]
        self.assertEqual(sum(r["seq"] == after["seq"] for r in receipts), 3)
        self.cmd("finding", "public", "units changed")
        self.cmd("read", a, "--delta", as_child=a)
        self.assertIn(b, self.body(self.tool(b))["read_required"])
        self.assertEqual(self.body(self.tool())["rev"], after["seq"] + 2)
        self.cmd("correct", b, "--instruction", "check new units")
        self.cmd("read", b, "--delta", as_child=b)
        self.assertEqual(self.body(self.tool(b))["ack_next"], [[b, "C1"]])

    def test_actor_boundaries_and_compaction_without_a_new_worker_session(self):
        a, b = (order["key"] for order in self.flow.dispatch(2))
        for actor in (None, a, b):
            summary = self.body(self.tool(actor))
            if actor:
                self.assertEqual([row[0] for row in summary["open"]], [actor])
            self.assertEqual(self.tool(actor), "")
        before = self.cmd("verify")
        for kind in ("PreCompact", "PostCompact"):
            self.assertEqual(self.fire(kind, child=a, trigger="auto"), {})
        self.assertEqual(self.cmd("verify"), before)
        self.assertEqual(self.tool(b), "")
        restored = self.body(self.tool(a, event="PreToolUse"))
        self.assertIn("fingerprint", restored)
        self.assertEqual(restored["open"], [[a, "running", 0]])
        self.assertNotIn(b, str(restored))

    def test_same_revision_alerts_are_short_and_visible_to_the_right_role(self):
        a, b = (order["key"] for order in self.flow.dispatch(2))
        self.cmd("send", "main", a, "PRIVATE note")
        self.cmd("correct", a, "--instruction", "PRIVATE edit")
        for actor in (None, a):
            initial = self.tool(actor)
            reminder = self.tool(actor)
            self.assertLess(len(reminder), len(initial))
            view = self.body(reminder)
            self.assertNotIn("open", view)
            self.assertEqual(view["ack_next"], [[a, "C1"]])
            self.assertEqual(view["inbox" if actor else "awaiting_receipt"], ["M1"])
        self.assertNotIn(a, self.tool(b))
        self.assertEqual(self.tool(b), "")
        self.cmd("pause", "--reason", "PRIVATE pause")
        for _ in range(2):
            note = self.tool(a)
            self.assertIn("report --hold", note)
            self.assertNotRegex(note.partition("{")[0], "receipt|--ack|disposition")
            self.assertEqual(self.body(note)["phase"], "paused")

    def test_fault_and_dispatch_checks_precede_suppression(self):
        self.tool()
        self.assertEqual(self.tool(), "")
        denied = self.fire("PreToolUse", tool_name="collaborationspawn_agent")
        self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNotIn("additionalContext", denied["hookSpecificOutput"])
        (self.flow.home / "subExcel.md").write_text("PRIVATE tamper", encoding="utf-8")
        failed = self.fire("PostToolUse", tool_name="Bash")
        self.assertIn("systemMessage", failed)
        self.assertNotIn("PRIVATE", str(failed))
        self.assertEqual(self.cmd("receipts"), [])
        self.cmd("recover", "--preserve")
        self.assertEqual(self.body(self.tool())["phase"], "paused")

    def test_expiry_and_mismatched_receipts_cannot_keep_tools_silent(self):
        with self.flow.store.connect() as db:
            for column, value in (("record_hash", "wrong"), ("at", "2020-01-01T00:00:00+00:00")):
                self.tool()
                self.assertEqual(self.tool(), "")
                db.execute(
                    f"UPDATE receipts SET {column}=? WHERE subject=? AND event='PostToolUse'",
                    (value, principal(self.flow.actor)),
                )
                self.assertTrue(self.tool())
        with patch.object(Clock, "seconds", 0), patch.object(common, "datetime", Clock):
            self.flow.credentials()
            self.cmd("preflight")
            self.tool()
            self.assertEqual(self.tool(), "")
            Clock.seconds += runtime.FRESH_SECONDS + 1
            self.assertEqual(self.body(self.tool())["phase"], "paused")

    def test_uninterrupted_identical_reads_periodically_refresh(self):
        self.tool()
        output = [self.tool() for _ in range(16)]
        self.assertEqual(sum(map(bool, output)), 1)
        refreshed = self.body(next(filter(bool, output)))
        self.assertIn("open", refreshed)
        self.assertEqual(refreshed["rev"], self.cmd("verify")["seq"])

    def test_no_suppression_of_unreconciled_worker_or_failed_preflight(self):
        (order,) = self.flow.dispatch()
        self.fire("SubagentStop", child=order["key"])
        for _ in range(2):
            self.assertIn("open", self.body(self.tool()))
        self.flow.registration["hooks"]["PreCompact"]["ok"] = False
        self.assertFalse(self.cmd("preflight")["ok"])
        for _ in range(2):
            self.assertEqual(self.body(self.tool())["phase"], "paused")
