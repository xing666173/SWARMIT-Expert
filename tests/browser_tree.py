"""Exercise the polling tree via its real HTTP server and isolated synthetic actors."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

import bootstrap
import test_rc3_exchange_review as fx
from browser_board import chromium, expect, service, sync_playwright

from swarm_it import runtime


def exercise(browser, case, out):
    errors, urls = [], []
    with service() as (url, publish):

        def update():
            view = runtime.snapshot(case.store, "sample", online=True)
            publish(view, advance=False)
            return view

        update()
        page = browser.new_page(viewport={"width": 1366, "height": 900}, locale="zh-CN")
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on("request", lambda req: urls.append(req.url))
        page.goto(url)
        node = page.locator(f'#net-nodes [data-key="{fx.A}"]')
        svg = page.locator("#net-links")
        expect(node).to_be_visible()
        expect(page.locator(".net-node")).to_have_count(8)
        expect(svg.locator(".net-peer")).to_have_count(0)
        mid = case.handoff(["answer.txt"])
        case.invoke("main", "send", "main", fx.C, "<img src=missing>")
        case.invoke(fx.D, "send", fx.D, "main", "feedback")
        update()
        expect(svg.locator(".net-peer")).to_have_count(2)
        expect(page.locator("#net-log")).to_contain_text("<img src=missing>")
        expect(page.locator("#network img")).to_have_count(0)
        expect(page.locator("#net-switch b")).to_have_text(["3", "1", "1", "1", "0"])
        node.click()
        expect(page.locator("#net-log .net-line")).to_have_count(1)
        entry = page.locator("#net-log .net-line summary").first
        entry.click()
        entry.focus()
        case.invoke(fx.B, "receipt", mid, "--reject", "Wrong unit")
        update()
        expect(page.locator("#net-actions")).to_contain_text("主代理")
        expect(entry).to_be_focused()
        expect(page.locator("#net-log details[open]")).to_contain_text("Wrong unit")
        case.invoke("main", "correct", fx.A, "--message", mid, "--instruction", "Correct unit")
        view = update()
        expect(page.locator("#net-actions")).to_contain_text(fx.A)
        expect(svg.locator(".net-correct")).to_have_count(1)
        expect(page.locator("#net-log")).to_contain_text("已关联纠偏")
        page.locator('#net-switch [data-kind="correct"]').click()
        expect(page.locator("#net-log .net-line")).to_have_count(1)
        expect(page.locator("#net-log")).to_contain_text("Correct unit")
        page.locator("#net-root").click()
        expect(page.locator("#net-log .net-line")).to_have_count(4)
        for kind in ("peer", "up", "down", "correct"):
            page.locator(f'#net-switch [data-kind="{kind}"]').click()
            expect(page.locator(f'#net-log [data-direction="{kind}"]')).to_have_count(1)
        page.locator("#net-root").click()
        page.locator("#net-fold").click()
        expect(node).not_to_be_visible()
        page.locator("#net-fold").click()
        widths = [1440, 1280, 1181, 1180, 940, 768, 640, 390, 320]
        for w in widths:
            page.set_viewport_size({"width": w, "height": 920})
            page.wait_for_timeout(100)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), w
            # Eight desktop cards may scroll inside the stage. Narrow layouts stack instead.
            stage = page.locator(".net-stage")
            nodes = stage.locator(".net-node")
            layout = stage.evaluate("""stage => {
                const list = stage.querySelector("#net-nodes");
                const vertical = getComputedStyle(list).flexDirection === "column";
                const boxes = [...list.children].map(node => node.getBoundingClientRect());
                const ordered = boxes.every((box, i) => box.width > 0 && box.height > 0 &&
                    (!i || (vertical ? boxes[i - 1].bottom <= box.top : boxes[i - 1].right <= box.left)));
                return {vertical, ordered, overflowX: stage.scrollWidth - stage.clientWidth};
            }""")
            assert layout["vertical"] == (w <= 1180) and layout["ordered"], (w, layout)
            if layout["vertical"]:
                assert layout["overflowX"] <= 1, (w, layout)
            page.locator("#net-root").focus()
            for i in range(8):
                page.keyboard.press("Tab")
                current = nodes.nth(i)
                expect(current).to_be_focused()
                expect(current).to_be_in_viewport()
            expect(nodes.last).to_be_in_viewport(ratio=0.995)
            assert nodes.last.evaluate("""node => {
                const stage = node.closest(".net-stage");
                const box = node.getBoundingClientRect(), bounds = stage.getBoundingClientRect();
                const x = bounds.left + stage.clientLeft, y = bounds.top + stage.clientTop;
                return box.left >= x - 1 && box.right <= x + stage.clientWidth + 1 &&
                    box.top >= y - 1 && box.bottom <= y + stage.clientHeight + 1;
            }"""), (w, layout)
            assert svg.evaluate("e => Math.abs(e.viewBox.baseVal.width - e.clientWidth) <= 1"), w
        # A superseded sender leaves an unresolved impact visible to its recipient.
        view["rows"][0]["status"] = "superseded"
        view["messages"][0].update(status="void", needs_check=True)
        view["coordination"]["actions"] = [
            dict(actor="main", key=fx.A, id=mid, priority="urgent", action="核查停工影响")
        ]
        view["coordination"]["seq"] = view["seq"] + 1
        publish(view)
        expect(node).to_have_count(0)
        page.locator(f'#net-nodes [data-key="{fx.B}"]').click()
        expect(page.locator("#net-actions")).to_contain_text("核查停工影响")
        view["rows"][0]["status"] = "running"
        view["rows"][0]["invalid_source"] = True
        publish(view)
        expect(node).to_contain_text("来源失效")
        view["rows"][0].update(invalid_source=False, host_stopped="stopped")
        publish(view)
        expect(node).to_contain_text("待核实")
        view["plan"]["version"] = "V2"
        publish(view)
        expect(page.locator("#network")).to_be_hidden()
        assert urls.count(url) == 1 and all(urlsplit(r).netloc == urlsplit(url).netloc for r in urls)
        assert not errors, errors
        page.close()
        result = {
            "scope": "Temporary project, synthetic actors and stop flags; real browser and HTTP",
            "browser": browser.version,
            "widths": widths,
            "errors": errors,
            "navigations": urls.count(url),
            "polls": urls.count(url + "state"),
            "checked": ["scope", "handoff", "correction", "focus", "directions", "stopped", "resize"],
        }
        raw = json.dumps(result, indent=2)
        if out:
            bootstrap.save_evidence({out: raw.encode("utf8")})
        print(raw)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    case = fx.ExchangeReview()
    try:
        case.setUp()
        with sync_playwright() as pw:
            browser = chromium(pw)
            try:
                exercise(browser, case, args.out)
            finally:
                browser.close()
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
