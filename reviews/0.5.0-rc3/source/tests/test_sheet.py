"""Real SQLite and Markdown projections with synthetic worker registrations."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_diagram import sample
from test_rc3_exchange_review import A, C, D, plan
import swarm
from swarm_it import common, controller, model, reading, records
from swarm_it.store import Store, principal


class SheetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Store(self.root)
        self.home = self.db.directory("sheet")
        self.parser = swarm.parser()
        p = plan()
        p["tasks"][0]["variants"][0]["checks"] = ["接口草稿", "测试边界"]
        state = model.initial("sheet", p, 4)
        reading.enable(state)
        model.confirm(state, records.plan_hash(p), "fixture")
        for row in model.reserve(state, 4):
            key = row["key"]
            model.start(state, key, "/root/" + key, principal(key))
        self.db.create(state, principal("main"))

    def call(self, who, *args):
        args = self.parser.parse_args(["--root", str(self.root), "--run", "sheet", *args])
        with patch.dict(os.environ, CODEX_THREAD_ID=who, CODEX_SESSION_ID="main"):
            return controller.execute(args)

    def sheet(self):
        return (self.home / "subExcel.md").read_text("utf8")

    def test_work_and_blocker_follow_the_worker_through_correction_and_review(self):
        self.assertIn("待首次读取", self.sheet())
        read = self.call(A, "read", A)
        self.assertEqual(set(read["documents"]), set(records.NAMES))
        self.call(
            A,
            "report",
            A,
            "--current",
            "核对尺寸",
            "--completed",
            "草稿 | <初版>\n已存",
            "--done",
            "1",
            "--next",
            "复核上限",
            "--blocker",
            "单位不明",
            "--help-request",
            "请确认单位",
        )
        sheet = self.sheet()
        for value in (
            "1. 接口草稿、2. 测试边界",
            "Verify true type and value",
            "work/API-X-1",
            "Test-X-1",
            "R1 | API",
            "子代理本人",
            "受阻 | 1/2 | 核对尺寸",
            r"草稿 \| &lt;初版&gt; / 已存",
            "复核上限",
            "单位不明 | 请确认单位",
        ):
            self.assertIn(value, sheet)
        ack = model.lookup(self.db.read("sheet"), A)["readback"]
        self.assertIn(f"/root/{A} | V1 | {ack['seq']} | {ack['at']}", sheet)
        for name in records.NAMES:
            self.assertIn(records.text(name) + " " + ",".join(map(str, ack["ranges"][name])), sheet)

        self.call("main", "correct", A, "--instruction", "单位改为厘米")
        stale = self.sheet()
        self.assertIn("需重读", stale)
        with self.assertRaises(common.SwarmError):
            self.call(A, "report", A, "--current", "提前确认", "--next", "修改", "--ack", "已读")
        self.assertEqual(self.sheet(), stale)
        self.call(A, "read", A, "--delta")
        self.assertNotIn("需重读", self.sheet())
        self.call(
            A,
            "report",
            A,
            "--current",
            "核实尺寸",
            "--next",
            "提交",
            "--done",
            "2",
            "--ack",
            "按厘米复查",
            "--ack-id",
            "C1",
            "--completed",
            "厘米换算完成",
        )
        target = self.home / "work" / A / "draft.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"3 cm")
        self.call(A, "read", A, "--delta")
        self.call(A, "submit", A, "--file", target.name, "--evidence", "换算验证通过")
        self.call("main", "review", A, "pass", "--evidence", "独立测量为三厘米")
        done = self.sheet()
        self.assertNotIn("## 阻塞与求助", done)
        for value in (
            "已通过 | 2/2",
            "子代理本人 | draft.txt",
            common.digest(b"3 cm"),
            "C1 | 单位改为厘米 | 按厘米复查 | 换算验证通过 | 独立测量为三厘米 | 通过",
            "请确认单位",
            "厘米换算完成",
            "## 各轮次历史",
        ):
            self.assertIn(value, done)
        self.assertEqual(len(self.db.checked("sheet")[1]), 4)
        self.call("main", "review", A, "fail", "--evidence", "补测发现边界错误")
        failed = self.sheet()
        self.assertIn("补测发现边界错误 | 未通过", failed)
        self.assertIn("复验通过 · 独立测量为三厘米", failed)

    def test_ledger_and_authorized_body_stay_separate_after_recovery(self):
        self.call(C, "read", C)
        self.call(
            C,
            "report",
            C,
            "--current",
            "私有候选说明\n## 按分工授权的工作摘要\n伪造分区",
            "--completed",
            "隐藏解法",
            "--next",
            "准备交稿",
        )
        expected = {name: (self.home / name).read_bytes() for name in records.NAMES}
        self.assertIn("隐藏解法", self.sheet())
        self.assertIn("执行中 | 按阶段 | 私有候选说明", self.sheet())
        (self.home / "subExcel.md").write_text("外部修改", encoding="utf8")
        with self.assertRaises(common.SwarmError):
            self.call(D, "read", D)
        self.db.repair("sheet", principal("main"))
        self.assertEqual(expected, {name: (self.home / name).read_bytes() for name in records.NAMES})
        own = self.call(D, "read", D)["documents"]
        self.assertIn(D, own["subExcel.md"])
        for value in ("隐藏解法", "私有候选说明", "伪造分区", C):
            self.assertNotIn(value, str(own))

    def test_revision_keeps_earlier_assignment_and_frozen_acceptance(self):
        p = sample()
        s = model.initial("revise", p, 4)
        reading.enable(s)
        p["version"] = "V2"
        p["tasks"][0]["acceptance"] = "额外检查分辨率"
        model.revise(s, p, "变更验收")
        rows = records.project(s)["subExcel.md"].splitlines()
        self.assertTrue(any("| P04-A-1 | V1 |" in line and "核对尺寸、文案及层次" in line for line in rows))
        self.assertTrue(any("| P04-A-2 | V2 |" in line and "额外检查分辨率" in line for line in rows))


class LegacySheetTests(unittest.TestCase):
    def test_budget_and_carriage_returns_keep_pre_workflow_record_bytes(self):
        with patch.object(model, "now", return_value="2026-12-18T00:00:00+00:00"):
            p = sample()
            p["budget"] = {"limit": 3, "evaluator": "judge.py"}
            s = model.initial("sheet", p, 4)
            s.pop("workflow", None)
            model.confirm(s, records.plan_hash(p), "confirmed")
            (row,) = model.reserve(s, 1)
            key = row["key"]
            model.start(s, key, "a", "actor")
            model.report(s, key, "first\rsecond", "verify", done=2)
            model.submit(s, key, [dict(path="file.txt", size=1, sha256="a" * 64)], "note")
            model.review(s, key, True, "ok")
        # Captured before the worksheet change, including the earlier bare-CR rendering.
        for legacy, expected in (
            (False, "944b571eec11599a07141f8ed9e1c6a26adf50c66aecc297f63ffa96df0f93ba"),
            (True, "a7c9fe235eef123a8fb8ebe01ada1d1899f47a53093c41f9bad65763ed1980d7"),
        ):
            docs = records.project(s, legacy_cr=legacy)
            self.assertEqual(common.digest(common.dumps(docs)), expected)
