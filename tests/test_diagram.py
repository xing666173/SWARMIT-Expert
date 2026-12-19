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
            "acceptance": "Check dimensions, copy and hierarchy",
            "variants": [
                {"id": label, "tool": tool, "reason": reason, "checks": checks}
                for label, tool, reason, checks in [
                    ("A", "SVG", "Vector graphics scale for print", ["Draft", "Export"]),
                    ("B", "Pillow", "Raster graphics allow pixel-level checks", []),
                ][:count]
            ],
        }

    return {
        "version": "V1",
        "goal": "Create trade show materials",
        "clarifications": ["For an in-person trade show"],
        "planner": "Independent planning and clarification",
        "requirements": [{"id": "R1", "text": "Print-ready poster", "acceptance": "A4, 300 dpi"}],
        "tasks": [
            task("P04", "Review deliverables", ["P01", "P03"]),
            task("P01", "Prepare product visuals", []),
            task("P02", "Write event copy", []),
            task("P03", "Design the event poster", ["P01", "P02"], 2),
        ],
    }


class DiagramTests(unittest.TestCase):
    def test_short_english_titles_and_variant_counts_fit_the_compact_graph(self):
        plan = sample()
        plan["tasks"][1]["title"] = "Compute stats"
        output = render(plan)
        self.assertIn('lang="en-GB"', output)
        self.assertIn(">Compute stats</text>", output)
        self.assertIn(">P01 · 1 variant</text>", output)
        self.assertIn(">P03 · 2 variants</text>", output)

    def test_separate_lanes_and_full_titles_for_wide_graphs(self):
        plan = sample()
        title = "W" * 24 + " Wide glyph test"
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
        self.assertLess(output.index("Level 1 · 2 tasks"), output.index("P03-A"))
        self.assertLess(output.index("P03-B"), output.index("P04-A"))
        self.assertEqual(output.count('marker-end="url(#tip)"'), 4)
        for item in (
            "V1",
            "R1",
            "A4, 300 dpi",
            "in-person trade show",
            "Independent planning",
            "Parallel variants",
            "P03-B · Pillow",
            "Draft → Export",
            "by stage",
            "P01, P03",
            "Check dimensions",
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
        self.assertNotIn("confirmed", output)
        self.assertIn("The user confirmed", render(plan, confirmed=True))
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
