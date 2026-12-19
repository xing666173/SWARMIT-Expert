"""Offline planning-page acceptance. Run python -B tests/browser_diagram.py [--out DIR].

Requires Playwright and Chromium, Chrome or Edge. Creates fresh unbound CLI runs,
never starts an agent or grants trust, and uses a new headless browser profile.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

import bootstrap
from playwright.sync_api import Error, expect, sync_playwright


WIDTHS = (1366, 1024, 768, 641, 640, 390, 320)
EXAMPLE = bootstrap.SCRIPTS.parent / "assets" / "plan.example.json"


def complex_plan():
    """A shuffled DAG with multiple jumps, independent alternatives and wide text."""

    def task(key, title, dependencies=(), tools=("Python",)):
        return dict(
            id=key,
            title=title,
            depends=list(dependencies),
            requirements=["R1"],
            acceptance="Cite data sources and verify fields, file hashes and export format.",
            variants=[
                dict(
                    id=letter,
                    tool=tool,
                    reason="Check deliverables against prepared samples.",
                    checks=[] if letter == "C" else ["Draft", "Review"],
                )
                for letter, tool in zip("ABC", tools, strict=False)
            ],
        )

    return dict(
        version="V3",
        goal="Combine multiple datasets into a single report for offline review.",
        planner="Verify inputs, compare delivery methods and check the final report.",
        clarifications=[
            "Test multiple task levels and data sources.",
            "Display the fields <img src='x'> and A & B literally.",
        ],
        requirements=[
            dict(
                id="R1",
                text="Keep inputs and verification evidence.",
                acceptance="Compare variants and publish one report.",
            )
        ],
        tasks=[
            task("P09", "Archive deliverables", ["P07", "P08", "P06", "P02"]),
            task("P01", "List metrics"),
            task("P02", "Verify original samples"),
            task("P03", "Prepare review data"),
            task("P04", "W" * 24 + " Wide glyph test"),
            task("P05", "Analyse samples and generate a report", ["P01", "P02"], ("Python", "Julia", "R")),
            task("P06", "Generate a field map", ["P02", "P03"], ("Markdown", "HTML")),
            task("P07", "Check metrics and overall presentation", ["P05", "P06", "P04", "P02"]),
            task("P08", "Check pages at multiple widths", ["P06", "P04", "P01"]),
        ],
    )


def initialize(folder, name, source):
    # No inherited thread association, model requests or project hook setup.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("CODEX_")}
    cli = [
        sys.executable,
        "-I",
        "-B",
        "-X",
        "utf8",
        str(bootstrap.SCRIPTS / "swarm.py"),
        "--root",
        str(folder),
        "--run",
        name,
    ]

    def run(*args):
        return json.loads(subprocess.check_output([*cli, *args], env=env, cwd=folder, timeout=30))

    result = run("init", str(source), "--capacity", "4")
    assert result["phase"] == "draft" and result["confirmed"] is False
    assert len(run("verify")["verified"]) == 4
    diagram = Path(result["diagram"]).resolve(strict=True)
    assert diagram.is_relative_to(folder.resolve())
    return diagram, result["fingerprint"]


def launch(p):
    for options in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
        try:
            return p.chromium.launch(headless=True, **options)
        except Error:
            continue
    raise RuntimeError("Install Chromium, Chrome or Edge before running this optional test.")


# Check real SVG geometry. An arrow count alone misses wrong endpoints, coincident
# side lanes and labels clipped by a scaled node on a narrow screen.
MEASURE = """() => {
    const all = (selector, root=document) => [...root.querySelectorAll(selector)];
    const rect = node => node.getBoundingClientRect();
    const svg = document.querySelector("svg");
    const bounds = rect(svg), graph = document.querySelector(".scroll");
    const nodes = new Map(), failures = [], links = [], lanes = new Set();
    let minFont = Infinity;
    for (const group of all("g[data-id]", svg)) {
        const box = rect(group.querySelector("rect"));
        const id = group.dataset.id;
        if (box.left < bounds.left || box.right > bounds.right || box.top < bounds.top ||
            box.bottom > bounds.bottom) failures.push("clipped node " + id);
        nodes.set(id, box);
        for (const text of all("text", group)) {
            const content = rect(text);
            if (content.left < box.left + 2 || content.right > box.right - 2 ||
                content.top < box.top || content.bottom > box.bottom) failures.push("label " + id);
            minFont = Math.min(minFont, parseFloat(getComputedStyle(text).fontSize) * text.getScreenCTM().a);
        }
    }
    for (const edge of all("path.edge", svg)) {
        const {from, to} = edge.dataset;
        links.push(from + "->" + to);
        const src = nodes.get(from), dst = nodes.get(to);
        const total = edge.getTotalLength(), transform = edge.getScreenCTM();
        const point = n => edge.getPointAtLength(n).matrixTransform(transform);
        const start = point(0), end = point(total);
        if (Math.abs(start.y - src.bottom) > 1 || start.x <= src.left || start.x >= src.right ||
            Math.abs(end.y - dst.top) > 4 || end.x <= dst.left || end.x >= dst.right ||
            end.y <= start.y || edge.getAttribute("marker-end") !== "url(#tip)" ||
            !svg.querySelector("marker#tip")) failures.push("endpoints " + from + " " + to);
        for (let n = 0; n <= total; n += 2) {
            const p = point(n);
            for (const [key, box] of nodes) {
                if (p.x > box.left + 1 && p.x < box.right - 1 && p.y > box.top + 1 &&
                    p.y < box.bottom - 1) failures.push("edge crosses " + key);
            }
        }
        const path = edge.getAttribute("d");
        if (path.includes("H")) {
            const x = path.split("H")[1].split(" ")[0];
            if (lanes.has(x)) failures.push("shared vertical lane");
            lanes.add(x);
        }
    }
    const stages = all(".grid").map(grid => all("article .code",grid).map(el => el.textContent));
    const cards = all("article").map(card => {
        const variants = all(".route",card);
        return {key:card.querySelector(".code").textContent,
                cols:new Set(variants.map(v => Math.round(rect(v).left))).size,
                variants:variants.map(v => v.innerText), body:card.innerText};
    });
    for (const el of all("header,aside,section,article,.route,.req,footer")) {
        if (el.scrollWidth > el.clientWidth + 1) failures.push("overflow " + el.tagName);
    }
    return {failures, nodes:[...nodes.keys()], links:links.sort(), lanes:lanes.size, stages, cards,
            min_font_px:Number(minFont.toFixed(2)), overflow:document.documentElement.scrollWidth-innerWidth,
            pan:Math.max(0,graph.scrollWidth-graph.clientWidth)};
}"""


def inspect_page(browser, name, plan, diagram, fingerprint):
    page = browser.new_page(viewport={"width": WIDTHS[0], "height": 844}, locale="en-GB", offline=True)
    errors, requests = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: requests.append(r.url))
    page.goto(diagram.as_uri(), wait_until="load")
    assert page.locator("footer code").text_content() == fingerprint
    assert "The user confirmed" not in page.locator("aside").inner_text()
    assert page.locator("li").all_text_contents() == plan.get("clarifications", [])
    if not plan.get("clarifications"):
        assert "No clarifications recorded" in page.locator("aside").inner_text()
        assert "explicit user confirmation" in page.locator("aside").inner_text()
    assert page.locator("script,img,iframe,link,object").count() == 0
    assert page.locator(".req").count() == len(plan["requirements"])
    tasks = {t["id"]: t for t in plan["tasks"]}
    edges = sorted(parent + "->" + key for key, t in tasks.items() for parent in t["depends"])
    widths = []
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 844})
        page.locator(".scroll").evaluate("node => node.scrollLeft = 0")
        view = page.evaluate(MEASURE)
        assert not view["failures"], (name, width, view["failures"][:5])
        assert view["min_font_px"] >= 12 and view["overflow"] <= 0, (name, width, view)
        assert sorted(view["nodes"]) == sorted(tasks) and view["links"] == edges
        order = {key: idx for idx, layer in enumerate(view["stages"]) for key in layer}
        assert all(
            order[k] == 1 + max((order[d] for d in t["depends"]), default=-1) for k, t in tasks.items()
        )
        jumps = sum(order[k] - order[d] > 1 for k, t in tasks.items() for d in t["depends"])
        assert view["lanes"] == jumps
        assert len(view["cards"]) == len(tasks)
        for card in view["cards"]:
            task = tasks[card["key"]]
            assert task["title"] in card["body"] and task["acceptance"] in card["body"]
            for route, text in zip(task["variants"], card["variants"], strict=True):
                assert task["id"] + "-" + route["id"] in text and route["tool"] in text
                assert (
                    route["reason"] in text
                    and (" → ".join(route["checks"]) or "Track progress by stage") in text
                )
        cols = max(c["cols"] for c in view["cards"])
        if width == WIDTHS[0]:
            assert cols == max(len(task["variants"]) for task in tasks.values())
            screenshot = page.screenshot(full_page=True)
        if width <= 390:
            assert cols == 1
        if name == "example":
            assert not view["pan"]
        assert page.locator(".pan").is_visible() == bool(view["pan"])
        if view["pan"]:
            region = page.get_by_role("region")
            region.focus()
            page.keyboard.press("ArrowRight")
            expect(region).not_to_have_js_property("scrollLeft", 0, timeout=2000)
        widths.append(
            dict(
                width=width,
                min_svg_font_px=view["min_font_px"],
                route_columns=cols,
                graph_pan_px=view["pan"],
                page_overflow_px=view["overflow"],
            )
        )
    assert not errors and requests == [diagram.as_uri()], (errors, requests)
    page.close()
    return dict(
        fixture=name,
        fingerprint=fingerprint,
        tasks=len(tasks),
        layers=view["stages"],
        routes=sum(len(t["variants"]) for t in tasks.values()),
        arrows=edges,
        cross_rank_lanes=jumps,
        widths=widths,
        errors=errors,
        external_requests=0,
    ), screenshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, help="save plan.png and plan-browser.json after all checks pass"
    )
    out = parser.parse_args().out
    if out:
        bootstrap.check_output(out / "plan.png", out / "plan-browser.json")
    samples = []
    with tempfile.TemporaryDirectory(prefix="swarm-diagram-") as folder, sync_playwright() as p:
        root = Path(folder).resolve()
        complex_source = root / "complex.json"
        complex_source.write_text(json.dumps(complex_plan(), ensure_ascii=False), encoding="utf-8")
        clear_source = root / "clear.json"
        clear = json.loads((EXAMPLE.parent / "plan.eight.json").read_text(encoding="utf8"))
        clear.pop("clarifications", None)
        clear_source.write_text(json.dumps(clear, ensure_ascii=False), encoding="utf8")
        browser = launch(p)
        try:
            engine = browser.version
            for name, source in (
                ("example", EXAMPLE),
                ("complex", complex_source),
                ("clear", clear_source),
            ):
                plan = json.loads(source.read_text(encoding="utf-8"))
                diagram, fingerprint = initialize(root, name, source)
                sample, image = inspect_page(browser, name, plan, diagram, fingerprint)
                samples.append(sample)
                if name == "example":
                    example_image = image
        finally:
            browser.close()
    result = dict(
        scope="Offline Chromium, CLI init and verify in disposable projects. Draft plans only. No model or trusted hooks.",
        command="python -B tests/browser_diagram.py" + (" --out <fresh-directory>" if out else ""),
        at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        chromium=engine,
        checks=[
            "four records",
            "draft and fingerprint",
            "no clarification record with explicit approval still required",
            "task and route content",
            "stage order",
            "arrow endpoints and no intersections with nodes",
            "separate cross-rank lanes",
            "node label bounds",
            "keyboard scrolling on wide graphs",
            "no external requests",
        ],
        screenshot=dict(
            file="plan.png",
            fixture="example",
            width=WIDTHS[0],
            sha256=hashlib.sha256(example_image).hexdigest(),
        ),
        samples=samples,
    )
    report = json.dumps(result, ensure_ascii=False, indent=2)
    print(report)
    if out:
        bootstrap.save_evidence(
            {out / "plan.png": example_image, out / "plan-browser.json": (report + "\n").encode("utf-8")}
        )


if __name__ == "__main__":
    main()
