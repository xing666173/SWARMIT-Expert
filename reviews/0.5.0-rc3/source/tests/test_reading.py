"""Synthetic Codex identities and hook events, real CLI transactions and Markdown."""

import json
import unittest
from datetime import datetime
from pathlib import Path

import test_runtime
from swarm_it import model, records
from swarm_it.common import SwarmError, digest


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.auto_read = False
        self.flow.ready()
        self.call = self.flow.run_cmd

    def row(self, key):
        return model.lookup(self.flow.store.read("alpha"), key)

    def read(self, key, *options):
        return self.call("read", key, *options, as_child=key)

    def report(self, key, *options):
        self.call("report", key, "--current", "复核结果", "--next", "提交", *options, as_child=key)

    def submit(self, key):
        self.call("submit", key, "--file", "answer.txt", "--evidence", "逐项核对通过", as_child=key)

    def test_corrupt_receipt_forces_full_readback(self):
        from swarm_it import reading

        (order,) = self.flow.dispatch()
        key = order["key"]
        self.read(key)
        for field in ("seq", "at", "ranges", "files", "marks", "epoch", "actor", "key", "version"):
            state = self.flow.store.read("alpha")
            row = model.lookup(state, key)
            del row["readback"][field]
            self.assertTrue(reading.stale(state, row))
            result = reading.read(state, self.flow.home, row["subject"], row, delta=True)
            self.assertEqual(set(result["documents"]), set(records.NAMES))
            self.assertFalse(reading.stale(state, row))

    def test_worker_plan_does_not_disclose_other_routes(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        (plan,) = self.call("plans", as_child=key)
        self.assertEqual(len(plan["tasks"]), 1)
        self.assertEqual(len(plan["tasks"][0]["variants"]), 1)
        self.assertNotIn("planner", plan)
        self.assertEqual(plan, self.call("status", as_child=key)["plan"])

    def test_first_delta_reads_exact_authorized_lines_from_all_four_files(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        self.call("finding", "public", "保留重复值")
        before = self.flow.store.read("alpha")
        lines = {name: (self.flow.home / name).read_text("utf8").splitlines() for name in records.NAMES}
        result = self.read(key, "--delta")
        self.assertIn("可逆", result["guidance"])
        self.assertNotIn("计费", result["guidance"])
        docs = result["documents"]
        self.assertEqual(set(docs), {"task_plan.md", "findings.md", "progress.md", "subExcel.md"})
        self.assertIn("交付 summary.json", docs["task_plan.md"])
        self.assertIn("count、sum、mean、median", docs["task_plan.md"])
        self.assertNotIn("verification.md", docs["task_plan.md"])
        self.assertIn("保留重复值", docs["findings.md"])
        self.assertIn("执行中 1", docs["progress.md"])
        self.assertIn("两案互不读取", docs["subExcel.md"])
        self.assertIn(key, docs["subExcel.md"])
        row = self.row(key)
        ack = row["readback"]
        self.assertEqual(ack["key"], key)
        self.assertEqual(ack["actor"], "/root/" + key)
        self.assertEqual(ack["version"], before["plan"]["version"])
        self.assertEqual(ack["seq"], before["seq"])
        self.assertIsNotNone(datetime.fromisoformat(ack["at"]).tzinfo)
        self.assertEqual(ack["ranges"], result["ranges"])
        self.assertEqual(set(ack["files"]), set(docs))
        for name, body in docs.items():
            positions = ack["ranges"][name]
            self.assertTrue(positions and min(positions) > 0)
            self.assertEqual(body, "\n".join(lines[name][i - 1] for i in positions))
            self.assertEqual(ack["marks"][name], digest(body))
        self.assertEqual(row["reads"][0]["ranges"], ack["ranges"])

    def test_unchanged_delta_does_not_write_another_receipt_or_echo_body(self):
        key = self.flow.dispatch()[0]["key"]
        self.read(key)
        before = self.flow.store.read("alpha")
        result = self.read(key, "--delta")
        self.assertNotIn("guidance", result)
        self.assertFalse(result["changed"])
        self.assertEqual(result["documents"], {})
        self.assertEqual(self.flow.store.read("alpha"), before)

    def test_inbox_and_hook_summary_do_not_authorize_report_or_submit(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        (Path(order["directory"]) / "answer.txt").write_text("4", encoding="utf8")
        self.call("inbox", as_child=key)
        self.flow.fire("PreToolUse", child=key, tool_name="Bash")
        self.assertFalse(self.row(key).get("readback"))
        with self.assertRaisesRegex(SwarmError, "四文件"):
            self.report(key, "--done", len(order["checks"]))
        with self.assertRaisesRegex(SwarmError, "四文件"):
            self.submit(key)
        self.read(key)
        self.report(key, "--done", len(order["checks"]))
        self.submit(key)
        self.assertEqual(self.row(key)["submitted_by"], "worker")

    def test_owner_another_worker_and_unbound_identity_cannot_read_for_worker(self):
        first, second = self.flow.dispatch(2)
        key = first["key"]
        for actor in (None, second["key"], "unbound"):
            with self.subTest(actor=actor), self.assertRaises(SwarmError):
                self.call("read", key, as_child=actor)
        self.assertFalse(self.row(key).get("reads"))
        self.assertFalse(self.row(second["key"]).get("reads"))

    def test_new_public_finding_blocks_ready_submission_until_delta(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        (Path(order["directory"]) / "answer.txt").write_text("4", encoding="utf8")
        self.read(key)
        self.report(key, "--done", len(order["checks"]))
        self.read(key, "--delta")
        self.call("finding", "private", "主代理的选稿意见")
        self.assertFalse(self.read(key, "--delta")["changed"])
        self.call("finding", "public", "复核样本数量")
        with self.assertRaisesRegex(SwarmError, "四文件"):
            self.submit(key)
        self.assertEqual(self.row(key)["status"], "running")
        docs = self.read(key, "--delta")["documents"]
        self.assertEqual(set(docs), {"findings.md"})
        self.assertIn("复核样本数量", docs["findings.md"])
        self.assertNotIn("选稿意见", docs["findings.md"])
        self.submit(key)
        self.assertEqual(self.row(key)["status"], "submitted")

    def test_correction_requires_own_fresh_read_and_stays_out_of_competitor_view(self):
        first, _, second = self.flow.dispatch(3)
        key, competitor = first["key"], second["key"]
        self.read(key)
        self.report(key, "--completed", "候选甲私有推导")
        self.call("correct", key, "--instruction", "修正甲的排序步骤")
        with self.assertRaisesRegex(SwarmError, "四文件"):
            self.report(key, "--ack", "未读先确认")
        other = self.read(competitor)["documents"]
        for hidden in (key, "候选甲私有推导", "修正甲的排序步骤", "statistics"):
            self.assertNotIn(hidden, str(other))
        docs = self.read(key, "--delta")["documents"]
        self.assertIn("修正甲的排序步骤", docs["progress.md"])
        self.assertIn("候选甲私有推导", docs["subExcel.md"])
        self.report(key, "--ack", "已重新排序")
        self.assertEqual(self.row(key)["corrections"][0]["ack"], "已重新排序")

    def test_child_compaction_forces_full_delta_only_for_that_child(self):
        first, second = self.flow.dispatch(2)
        key, other = first["key"], second["key"]
        self.read(key)
        self.read(other)
        for event in ("PreCompact", "PostCompact"):
            self.flow.fire(event, child=key, trigger="manual")
        with self.assertRaisesRegex(SwarmError, "四文件"):
            self.report(key)
        self.assertFalse(self.read(other, "--delta")["changed"])
        self.assertEqual(set(self.read(key, "--delta")["documents"]), set(records.NAMES))
        self.report(key)
        self.assertEqual(len(self.row(key)["reads"]), 2)

    def test_unread_correction_cannot_be_acknowledged_during_hold(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        self.call("correct", key, "--instruction", "检查偏差")
        self.call("pause", "--reason", "等待输入")
        with self.assertRaisesRegex(SwarmError, "安全点"):
            self.report(key, "--hold", "--ack-id", "C1", "--ack", "跳过正文")
        self.report(key, "--hold")
        self.assertFalse(self.row(key)["corrections"][0]["ack"])

    def test_pause_allows_hold_but_resume_requires_full_read_again(self):
        key = self.flow.dispatch()[0]["key"]
        self.read(key)
        self.call("pause", "--reason", "等待核对输入")
        self.report(key, "--hold")
        self.call("resume", "--evidence", "已核对输入")
        with self.assertRaisesRegex(SwarmError, "四文件"):
            self.report(key)
        self.assertEqual(set(self.read(key, "--delta")["documents"]), set(records.NAMES))
        self.report(key)

    def test_revised_round_does_not_inherit_earlier_private_work_or_public_findings(self):
        old = self.flow.dispatch()[0]["key"]
        self.call("finding", "public", "第一版独有结论")
        self.read(old)
        self.report(old, "--completed", "第一轮私有草稿")
        self.call("stop", old, "--reason", "第一轮已停止")
        revised = json.loads(self.flow.plan.read_text("utf8"))
        revised.update(version="V2", goal="修订后的目标")
        path = self.flow.project / "revised.json"
        path.write_text(json.dumps(revised), encoding="utf8")
        self.flow.init = self.call("revise", path, "--reason", "确认范围变更")
        self.flow.ready()
        new = self.flow.dispatch()[0]["key"]
        self.assertNotEqual(old, new)
        with self.assertRaises(SwarmError):
            self.call("read", new, as_child=old)
        with self.assertRaisesRegex(SwarmError, "四文件"):
            self.report(new)
        docs = self.read(new, "--delta")["documents"]
        self.assertEqual(set(docs), set(records.NAMES))
        self.assertIn("修订后的目标", docs["task_plan.md"])
        for hidden in (old, "第一轮私有草稿", "第一版独有结论"):
            self.assertNotIn(hidden, str(docs))
        self.assertEqual(self.row(new)["readback"]["version"], "V2")
        self.assertEqual(self.row(old)["readback"]["version"], "V1")
