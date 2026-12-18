import copy
import unittest
from html.parser import HTMLParser

import bootstrap  # noqa: F401 - add the local skill package to sys.path
from swarm_it.diagram import render
from swarm_it.records import plan_hash


def sample():
    def task(key, title, depends, count=1):
        return {
            "id": key,
            "title": title,
            "depends": depends,
            "requirements": ["R1"],
            "acceptance": "核对尺寸、文案及层次",
            "variants": [
                {"id": label, "tool": tool, "reason": reason, "checks": checks}
                for label, tool, reason, checks in [
                    ("A", "SVG", "矢量图形便于印刷放大", ["草稿", "导出"]),
                    ("B", "Pillow", "栅格图形便于像素级检查", []),
                ][:count]
            ],
        }

    return {
        "version": "V1",
        "goal": "为展会制作活动物料",
        "clarifications": ["面向线下展会"],
        "planner": "独立规划与需求澄清",
        "requirements": [{"id": "R1", "text": "可印刷海报", "acceptance": "A4，300 dpi"}],
        "tasks": [
            task("P04", "复核交付文件", ["P01", "P03"]),
            task("P01", "准备产品视觉", []),
            task("P02", "撰写活动文案", []),
            task("P03", "制作活动海报", ["P01", "P02"], 2),
        ],
    }


class DiagramTests(unittest.TestCase):
    def test_separate_lanes_and_full_titles_for_wide_graphs(self):
        plan = sample()
        title = "W" * 24 + " 宽字符排版检查"
        plan["tasks"].append(dict(copy.deepcopy(plan["tasks"][1]), id="P05", title=title))
        plan["tasks"][0]["depends"].extend(["P02", "P05"])
        output = render(plan)
        tags = []
        reader = HTMLParser()
        reader.handle_starttag = lambda name, attrs: tags.append((name, dict(attrs)))
        reader.feed(output)
        connectors = {
            (attrs["data-from"], attrs["data-to"]): attrs["d"]
            for tag, attrs in tags
            if tag == "path" and attrs.get("marker-end")
        }
        expected = {(parent, task["id"]) for task in plan["tasks"] for parent in task["depends"]}
        self.assertEqual(set(connectors), expected)
        jumps = [d for d in connectors.values() if "H" in d]
        self.assertEqual(len(jumps), 3)
        self.assertEqual(len({d.split("H")[1].split()[0] for d in jumps}), 3)
        self.assertIn(f"<title>P05 · {title}</title>", output)
        self.assertIn(f"</span>{title}</h3>", output)
        self.assertTrue(any(a.get("role") == "region" and a.get("tabindex") == "0" for _, a in tags))

    def test_dag_order_routes_and_cross_rank_dependencies(self):
        plan = sample()
        original = copy.deepcopy(plan)
        output = render(plan)
        self.assertEqual(plan, original)
        self.assertEqual(output, render(plan))
        self.assertLess(output.index("第 1 层　·　2 项任务"), output.index("P03-A"))
        self.assertLess(output.index("P03-B"), output.index("P04-A"))
        self.assertEqual(output.count('marker-end="url(#tip)"'), 4)
        for item in (
            "V1",
            "R1",
            "A4，300 dpi",
            "线下展会",
            "独立规划",
            "同题并行",
            "P03-B · Pillow",
            "草稿 → 导出",
            "实际阶段",
            "P01、P03",
            "核对尺寸",
            "@media print",
        ):
            self.assertIn(item, output)

    def test_untrusted_values_cannot_execute_or_assert_approval(self):
        plan = sample()
        payload = '</title><script>alert(1)</script><img src="//bad"><a onload="x">&'
        plan.update(version=payload, goal=payload, planner=payload, confirmed=True)
        plan["tasks"][0]["title"] = payload
        plan["tasks"][1]["variants"][0]["tool"] = payload
        output = render(plan)
        self.assertIn("&lt;script&gt;", output)
        self.assertIn("default-src 'none'", output)
        self.assertNotIn("已确认", output)
        self.assertIn("用户已确认", render(plan, confirmed=True))
        self.assertIn(plan_hash(plan), render(plan, confirmed=True))
        tags = []
        reader = HTMLParser()
        reader.handle_starttag = lambda name, attrs: tags.append((name, dict(attrs)))
        reader.feed(output)
        for tag, attrs in tags:
            self.assertNotIn(tag, {"script", "img", "iframe", "a", "link", "object"})
            self.assertFalse({"href", "src", "onload"} & attrs.keys())

    def test_bad_graph_fails_before_render(self):
        for depends in [["unknown"], ["P01"], ["P04"]]:
            plan = sample()
            plan["tasks"][1]["depends"] = depends
            with self.assertRaises(ValueError):
                render(plan)
        dup = sample()
        dup["tasks"].append(dup["tasks"][0])
        with self.assertRaises(ValueError):
            render(dup)
