"""Plan review and run-wide evaluation charges, without invoking any evaluator."""

import unittest
from unittest.mock import patch

from test_diagram import sample
from swarm_it import budget, common, diagram, model, records


class BudgetViewTests(unittest.TestCase):
    def setUp(self):
        with patch.object(model, "now", return_value="2026-12-18T00:00:00+00:00"):
            self.state = model.initial("legacy", sample(), 4)
        self.plan = self.state["plan"]

    def test_no_budget_keeps_the_original_diagram_and_four_record_bytes(self):
        # Existing runs verify these bytes against their stored projection hashes.
        for legacy_cr in (True, False):
            for state in (self.state, dict(self.state, trials=[])):
                outputs = [diagram.render(self.plan), records.project(state, legacy_cr=legacy_cr)]
                self.assertEqual(
                    common.digest(common.dumps(outputs)),
                    "fd8a2ddb819b16f796c38aeaca9fafc05b192632b153e2b79ef706912242d7d5",
                )

    def test_budget_and_review_rules_are_visible_before_confirmation(self):
        self.plan["budget"] = {"limit": 3, "evaluator": "judge/score.py"}
        draft = diagram.render(self.plan)
        self.assertNotIn("用户已确认", draft)
        self.assertIn("用户已确认 V1", diagram.render(self.plan, confirmed=True))
        self.assertIn(records.plan_hash(self.plan), draft)
        plan = records.project(self.state)["task_plan.md"]
        for phrase in (
            "评估入口",
            "judge/score.py",
            "总限额 3 次",
            "当前确认版本",
            "至少 4 名不同原生子代理",
            "按需增派",
            "各自提交",
            "独立复验",
            "仅主代理",
            "复验通过",
            "失败也计入已用次数",
            "改版沿用剩余额度",
        ):
            self.assertIn(phrase, draft.split("<h2>需求与验收")[0])
            self.assertIn(phrase, plan)
        self.assertIn("已用 0 次 · 剩余 3 次", plan)

    def test_revisions_and_pending_results_do_not_restore_charges(self):
        self.plan["budget"] = {"limit": 2, "evaluator": "judge/score.py"}
        trial = dict(
            tag="T1",
            key="P01-A-1",
            version="V1",
            sha256="a" * 64,
            path="draft.txt",
            at="2026-12-18T01:00:00+00:00",
        )
        pending = dict(trial, version="V2", key="P01-A-2", tag="T2", sha256="b" * 64)
        self.state["trials"] = [trial]
        budget.settle(self.state, "T1", "82 分")
        model.revise(self.state, dict(self.plan, version="V2"), "修改分工")
        self.assertIn("已用 1 次 · 剩余 1 次", records.project(self.state)["task_plan.md"])
        self.state["trials"].append(pending)
        output = records.project(self.state)
        for name in ("task_plan.md", "progress.md"):
            self.assertIn("已用 2 次 · 剩余 0 次", output[name])
        log = output["progress.md"].split("## 事件历史")[0]
        for value in trial.values():
            self.assertIn(value, log)
        self.assertLess(log.index("T1"), log.index("T2"))
        self.assertIn("待回填", log)
        budget.settle(self.state, "T2", "失败 | 超时\r\n<详情>")
        log = records.project(self.state)["progress.md"].split("## 事件历史")[0]
        self.assertNotIn("待回填", log)
        self.assertIn("已用 2 次 · 剩余 0 次", log)
        self.assertIn(r"失败 \| 超时 / &lt;详情&gt;", log)

    def test_evaluator_is_escaped_text(self):
        self.plan["budget"] = {"limit": 1, "evaluator": "<img src=x>|\nscore"}
        draft = diagram.render(self.plan)
        self.assertNotIn("<img", draft)
        self.assertIn("&lt;img src=x&gt;", draft)
        self.assertIn(r"&lt;img src=x&gt;\| / score", records.project(self.state)["task_plan.md"])
