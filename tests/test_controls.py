"""Cross-command handling of drift, cancellation and host faults with synthetic events."""

import json
import unittest
from pathlib import Path

import bootstrap  # noqa: F401 - add the local skill package to sys.path
import test_runtime
from swarm_it import controller, runtime
from swarm_it.common import SwarmError
from swarm_it.store import Store


class Controls(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.run_cmd = self.flow.run_cmd
        self.flow.ready()

    def test_duplicate_json_field_rejected_before_confirm(self):
        bad = self.flow.project / "duplicate.json"
        raw = self.flow.plan.read_text(encoding="utf-8")
        bad.write_text('{"version":"V2",' + raw[1:], encoding="utf-8")
        with self.assertRaisesRegex(SwarmError, "[Dd]uplicate"):
            controller.read_plan(bad)

    def test_intake_records_before_planning_and_remains_non_dispatchable(self):
        self.flow.actor = "intake-owner"

        def invoke(*args):
            return self.run_cmd(*args, run="beta")

        brief = invoke("intake", "--goal", "Calculate a summary first")
        home = Path(brief["directory"])
        self.assertIsNone(brief["diagram"])
        self.assertEqual(len(invoke("verify")["verified"]), 4)
        self.assertFalse((home / "plan.html").exists())
        self.assertEqual(invoke("watch")["ready"], [])
        with self.assertRaises(SwarmError):
            invoke("confirm", brief["fingerprint"], "--evidence", "premature")
        invoke("finding", "clarification", "Median of four values")
        (home / "progress.md").unlink()
        invoke("recover", "--preserve")
        self.assertEqual(len(invoke("verify")["verified"]), 4)
        self.assertFalse((home / "plan.html").exists())
        draft = invoke("revise", self.flow.plan, "--reason", "two approaches")
        self.assertTrue(Path(draft["diagram"]).is_file())
        self.assertEqual([r["version"] for r in invoke("plans")], ["intake", "V1"])
        self.assertIn("Calculate a summary first", (home / "task_plan.md").read_text("utf-8"))
        invoke("confirm", draft["fingerprint"], "--evidence", "approved fixture")
        self.assertTrue(any("capacity" in i for i in invoke("preflight")["issues"]))
        self.assertEqual(invoke("status")["capacity"], 0)
        invoke("capacity", "3", "--evidence", "fixture")
        self.assertFalse(any("capacity" in i for i in invoke("preflight")["issues"]))
        self.assertIn("Median of four values", (home / "findings.md").read_text("utf-8"))

    def test_cutover_rejects_an_old_child_despite_matching_subject(self):
        (order,) = self.flow.dispatch()
        self.flow.actor = "second"
        self.run_cmd("bind", "--takeover", "--evidence", "previous controller closed")
        self.flow.actor = "root"
        with self.assertRaisesRegex(SwarmError, "old main session"):
            self.run_cmd(
                "report",
                order["key"],
                "--hold",
                "--current",
                "save",
                "--next",
                "resume",
                as_child=order["key"],
            )
        self.flow.actor = "second"
        self.run_cmd("stop", order["key"], "--reason", "checked inactive in original session")

    def test_hook_failure_survives_repair_and_forces_fresh_receipts(self):
        self.flow.dispatch()
        output = self.flow.home / "progress.md"
        output.write_bytes(b"deliberate external edit")
        response = self.flow.fire("PreToolUse", tool_name="collaborationspawn_agent")
        self.assertEqual(response["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(output.read_bytes(), b"deliberate external edit")
        self.assertEqual(
            runtime.snapshot(Store(self.flow.project), "alpha", online=True)["gates"]["hooks"], "blocked"
        )
        self.assertFalse({"PreToolUse", "PostToolUse"} & {r["event"] for r in self.run_cmd("receipts")})
        result = self.run_cmd("recover", "--preserve")
        self.assertEqual((Path(result["backup"]) / "progress.md").read_bytes(), b"deliberate external edit")
        self.assertFalse(self.run_cmd("preflight")["ok"])
        state = self.run_cmd("status")
        self.assertEqual(state["phase"], "paused")
        self.assertEqual(len([e for e in state["events"] if e["kind"] == "hook_failure"]), 1)
        self.run_cmd("report", "P01-A-1", "--hold", "--current", "safe", "--next", "check")
        self.flow.credentials()
        self.run_cmd("resume", "--evidence", "checked against preserved copy")
        self.assertEqual(self.run_cmd("status")["phase"], "active")

    def test_cancel_is_terminal_preserves_history_and_requires_restore(self):
        (order,) = self.flow.dispatch()
        with self.assertRaises(SwarmError):
            self.run_cmd("cancel", "--reason", "requested")
        self.run_cmd("config", "test-setting", "--evidence", "before")
        self.run_cmd("stop", order["key"], "--reason", "host verified interrupted")
        with self.assertRaisesRegex(SwarmError, "temporary settings"):
            self.run_cmd("cancel", "--reason", "requested")
        self.run_cmd("config", "test-setting", "--restore", "--evidence", "checked original")
        self.run_cmd("cancel", "--reason", "user withdrew request")
        self.assertEqual(self.run_cmd("status")["phase"], "cancelled")
        self.assertIn("user withdrew request", (self.flow.home / "progress.md").read_text("utf-8"))
        with self.assertRaises(SwarmError):
            self.run_cmd("reserve", "--slots", 3)
        self.run_cmd("unbind")
        self.assertEqual(self.run_cmd("status")["phase"], "cancelled")

    def test_compaction_denies_already_reserved_dispatch(self):
        self.run_cmd("reserve", "--slots", 1)
        self.flow.fire("PreCompact", trigger="auto")
        out = self.flow.fire("PreToolUse", tool_name="collaborationspawn_agent")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse(self.run_cmd("preflight")["ok"])

    def test_missing_precompact_cannot_be_replaced_by_a_late_session_start(self):
        self.flow.fire("PostCompact", trigger="auto")
        self.flow.fire("SessionStart", source="compact")
        self.flow.credentials()
        gate = self.run_cmd("preflight")
        self.assertFalse(gate["ok"])
        self.assertTrue(any("PreCompact" in e for e in gate["issues"]))
        with self.assertRaises(SwarmError):
            self.run_cmd("resume", "--evidence", "incomplete receipts")
        self.flow.fire("PreCompact", trigger="manual")
        self.flow.fire("PostCompact", trigger="manual")
        self.flow.fire("SessionStart", source="compact")
        self.flow.credentials()
        self.run_cmd("resume", "--evidence", "verified ordered readback")

    def test_postcompact_alone_requires_a_successful_readback(self):
        self.flow.fire("PreCompact", trigger="auto")
        self.flow.fire("PostCompact", trigger="auto")
        self.flow.credentials()
        with self.assertRaisesRegex(SwarmError, "SessionStart"):
            self.run_cmd("resume", "--evidence", "incomplete readback")
        self.flow.fire("SessionStart", source="compact")
        self.flow.credentials()
        self.run_cmd("resume", "--evidence", "verified latest records")

    def test_multiple_corrections_and_bounded_subexcel_readback(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        first = self.run_cmd("correct", key, "--instruction", "preserve input and check R1")
        second = self.run_cmd("correct", key, "--instruction", "retain R1 verify R2")

        def ack(cid):
            self.run_cmd(
                "report",
                key,
                "--current",
                "fix",
                "--next",
                "verify",
                "--ack",
                "received",
                "--ack-id",
                cid,
                as_child=key,
            )

        self.assertEqual((first["ack_id"], second["ack_id"]), ("C1", "C2"))
        with self.assertRaises(SwarmError):
            ack("C2")
        before = self.flow.fire("PostToolUse", tool_name="Bash", child=key)["hookSpecificOutput"][
            "additionalContext"
        ]
        self.assertIn("correcting", before)
        self.assertNotIn("preserve input", before)
        self.assertIn(self.run_cmd("verify")["verified"]["subExcel.md"][:16], before)
        ack("C1")
        with self.assertRaises(SwarmError):
            ack("C1")
        ack("C2")
        after = self.flow.fire("PreToolUse", tool_name="Bash", child=key)["hookSpecificOutput"][
            "additionalContext"
        ]
        self.assertIn('"pending_ack":[]', after)
        self.assertIn(self.run_cmd("verify")["verified"]["subExcel.md"][:16], after)
        self.assertNotEqual(before, after)
        self.flow.finish(order)
        row = self.run_cmd("status")["rows"][0]
        self.assertTrue(all(c["ack_at"] and c["retested_at"] for c in row["corrections"]))

    def test_long_row_ids_do_not_truncate_json_or_inject_report_content(self):
        row = {
            "key": "x" * 100,
            "status": "correcting",
            "done": 0,
            "subject": "actor",
            "corrections": [{"ack": "", "instruction": "NEVER INCLUDE PRIVATE CONTENT"}],
            "version": "test",
        }
        state = {
            "id": "job",
            "seq": 2,
            "plan": {"version": "test"},
            "phase": "active",
            "confirmed": True,
            "rows": [row] * 20,
            "selected": {str(i): "v" * 100 for i in range(15)},
        }
        out = runtime.context(state, "actor", "actor", {"subExcel.md": "1" * 64}, True)
        self.assertLess(len(out), 4096)
        self.assertTrue(json.loads(out[out.index("{") :])["truncated"])
        self.assertNotIn("PRIVATE CONTENT", out)

    def test_no_tool_permit_no_fresh_worker(self):
        (order,) = self.run_cmd("reserve", "--slots", 1)["dispatch"]
        self.flow.fire("SubagentStart", child="unattached")
        token = self.run_cmd("identify", as_child="unattached")["subject"]
        with self.assertRaisesRegex(SwarmError, "PreToolUse"):
            self.run_cmd("start", order["key"], "/root/other", "--subject", token)

    def test_reverse_launch_registration_consumes_exactly_one_permit(self):
        first, other, last = self.run_cmd("reserve", "--slots", 3)["dispatch"]
        for order in (last, other, first):
            reply = self.flow.fire("PreToolUse", tool_name="collaborationspawn_agent")
            self.assertNotIn("permissionDecision", reply["hookSpecificOutput"])
            self.flow.fire("SubagentStart", child=order["key"])
            token = self.run_cmd("identify", as_child=order["key"])["subject"]
            self.run_cmd("start", order["key"], "/root/" + order["key"], "--subject", token)
        rows = self.run_cmd("status")["rows"]
        self.assertEqual(len({r["dispatch_seq"] for r in rows if r["status"] == "running"}), 3)
        denied = self.flow.fire("PreToolUse", tool_name="collaborationspawn_agent")
        self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"], "deny")
        plan = (self.flow.home / "task_plan.md").read_text(encoding="utf-8")
        self.assertIn("P01-A-1 / /root/P01-A-1", plan)
        self.assertIn("P01-B-1 / /root/P01-B-1", plan)

    def test_pre_dispatch_source_drift_and_rejection(self):
        first, _, second = wave = self.flow.dispatch(3)
        for order in wave:
            self.flow.finish(order)
        key = self.run_cmd(
            "merge",
            first["key"],
            second["key"],
            "--variant",
            "C",
            "--tool",
            "mix",
            "--reason",
            "complementary",
        )["key"]
        self.run_cmd("reserve", "--slots", 1)
        (Path(first["directory"]) / "a.txt").write_bytes(b"bad")
        before = self.flow.fire("PreToolUse", tool_name="spawn_agent")
        self.assertEqual(before["hookSpecificOutput"]["permissionDecision"], "deny")
        self.run_cmd("review", first["key"], "fail", "--evidence", "detected drift")
        after = self.flow.fire("PreToolUse", tool_name="spawn_agent")
        self.assertEqual(after["hookSpecificOutput"]["permissionDecision"], "deny")
        with self.assertRaises(SwarmError):
            self.run_cmd("start", key, "/root/new")
        self.run_cmd("stop", key, "--reason", "no child running")
        self.run_cmd("select", second["key"], "--reason", "best valid source")

    def test_local_strict_chain_delivers_without_child_stops(self):
        self.complete_local_chain(reverse=False)

    def test_reversed_json_order_is_still_a_strict_chain(self):
        self.complete_local_chain(reverse=True)

    def launch_local_chain(self, *, reverse):
        plan = json.loads(self.flow.plan.read_bytes())
        plan["version"] = "serial"
        plan["tasks"][0]["variants"].pop()
        plan["tasks"][1]["depends"] = ["P01"]
        if reverse:
            plan["tasks"].reverse()
        path = self.flow.project / "chain.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        revised = self.run_cmd("revise", path, "--reason", "strict chain only")
        self.run_cmd("confirm", revised["fingerprint"], "--evidence", "verified fixture confirmation")
        return plan

    def test_local_execution_cannot_replace_a_native_launch(self):
        self.launch_local_chain(reverse=True)
        (order,) = self.run_cmd("reserve", "--slots", 1)["dispatch"]
        self.flow.fire("PreToolUse", tool_name="spawn_agent")
        with self.assertRaisesRegex(SwarmError, "native launch"):
            self.run_cmd("start", order["key"], "main", "--local")
        self.flow.fire("SubagentStart", child="independent")
        with self.assertRaisesRegex(SwarmError, "native launch"):
            self.run_cmd("start", order["key"], "main", "--local")
        token = self.run_cmd("identify", as_child="independent")["subject"]
        self.run_cmd("start", order["key"], "/root/independent", "--subject", token)

    def complete_local_chain(self, *, reverse):
        plan = self.launch_local_chain(reverse=reverse)
        for _ in plan["tasks"]:
            (order,) = self.run_cmd("reserve", "--slots", 3)["dispatch"]
            key = order["key"]
            self.run_cmd("start", key, "main", "--local")
            # A local chain has one actor and no child to sign an upstream receipt.
            self.assertEqual(self.run_cmd("inbox", "--all")["messages"], [])
            (Path(order["directory"]) / "result.txt").write_bytes(b"checked")
            self.run_cmd(
                "report", key, "--current", "done", "--next", "submit", "--done", len(order["checks"])
            )
            self.run_cmd("submit", key, "--file", "result.txt", "--evidence", "file exists")
            self.run_cmd("review", key, "pass", "--evidence", "checked contents")
            self.run_cmd("select", key, "--reason", "passes")
        self.run_cmd("integrate")
        for req in plan["requirements"]:
            self.run_cmd("accept", req["id"], "--evidence", "checked")
        self.run_cmd("deliver", "--evidence", "checked complete chain")
        self.assertEqual(self.run_cmd("status")["phase"], "delivered")

    def test_no_serial_shortcut_for_independent_routes(self):
        (order,) = self.run_cmd("reserve", "--slots", 1)["dispatch"]
        with self.assertRaisesRegex(SwarmError, "strictly sequential"):
            self.run_cmd("start", order["key"], "main", "--local")

    def test_serial_shortcut_rejected_for_branch_even_if_only_one_root(self):
        plan = json.loads(self.flow.plan.read_bytes())
        plan["version"] = "branch"
        plan["tasks"][0]["variants"].pop()
        plan["tasks"][1]["depends"] = ["P01"]
        plan["tasks"][2]["depends"] = ["P01"]
        path = self.flow.project / "branch.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        rev = self.run_cmd("revise", path, "--reason", "branch after start")
        self.run_cmd("confirm", rev["fingerprint"], "--evidence", "fixture approval")
        (order,) = self.run_cmd("reserve", "--slots", 3)["dispatch"]
        with self.assertRaisesRegex(SwarmError, "strictly sequential"):
            self.run_cmd("start", order["key"], "main", "--local")

    def test_crlf_plan_confirmation_checks_exact_bytes(self):
        plan = json.loads(self.flow.plan.read_bytes())
        plan.update(version="multiline", goal="first line\r\nsecond line")
        path = self.flow.project / "multiline.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        draft = self.run_cmd("revise", path, "--reason", "Windows multiline request")
        diagram = Path(draft["diagram"])
        original = diagram.read_bytes()
        self.assertIn(b"\r\n", original)
        diagram.write_bytes(original.replace(b"\r\n", b"\n"))
        with self.assertRaisesRegex(SwarmError, "confirmation diagram"):
            self.run_cmd("confirm", draft["fingerprint"], "--evidence", "altered file")
        diagram.write_bytes(original)
        self.run_cmd("confirm", draft["fingerprint"], "--evidence", "same bytes")
        self.assertEqual(self.run_cmd("status")["phase"], "active")

    def test_first_binding_of_unconfirmed_terminal_draft_preserves_fingerprint(self):
        self.flow.actor = ""
        draft = self.run_cmd("init", self.flow.plan, "--capacity", 3, run="terminal")
        self.flow.actor = "new-session"
        self.run_cmd("bind", "--evidence", "adopt local draft", run="terminal")
        with self.assertRaisesRegex(SwarmError, "resume"):
            self.run_cmd("confirm", draft["fingerprint"], "--evidence", "paused", run="terminal")
        self.run_cmd("resume", "--evidence", "checked draft", run="terminal")
        result = self.run_cmd("confirm", draft["fingerprint"], "--evidence", "approved", run="terminal")
        self.assertEqual(result["phase"], "active")
