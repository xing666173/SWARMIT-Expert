"""Optional browser integration test. Uses in-memory model transitions, not native agents.

Run python tests/browser_board.py [--out .lab/browser]. Requires Playwright and
Chromium, Chrome or Edge. Never attaches to a user's browser profile.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import bootstrap
from playwright.sync_api import Error, expect, sync_playwright

from swarm_it import model, quality
from swarm_it.board import make_server
from swarm_it.common import artifact, now
from swarm_it.records import plan_hash


def sample_plan():
    """Label synthetic agent identities explicitly. Avoid relying on live projects."""

    def task(code, title, deps, variants):
        return dict(
            id=code,
            title=title,
            depends=deps,
            requirements=["R1"],
            acceptance="Check the inputs and outputs",
            variants=[
                dict(id=letter, tool=tool, reason="Compare results across tools", checks=checks)
                for letter, tool, checks in variants
            ],
        )

    return dict(
        version="V1",
        goal="Verify deliverables, corrections and final review",
        planner="Browser test fixture",
        clarifications=["Use simulated agents only"],
        requirements=[dict(id="R1", text="Retain verification evidence", acceptance="Verify file hashes")],
        tasks=[
            task(
                "P01",
                "File verification",
                [],
                [
                    ("A", "Python", ["Read", "Compute", "Compare"]),
                    ("B", "PowerShell", []),
                ],
            ),
            task("P02", "Independent review", [], [("A", "Review", ["Verify"])]),
            task("P03", "Release package", ["P01", "P02"], [("A", "Archive", ["Package"])]),
        ],
    )


def sample():
    plan = sample_plan()
    state = model.initial("browser-fixture", plan, 3)
    model.confirm(state, plan_hash(plan), "Fixture approval")
    model.reserve(state, 3)
    for key, name in (("P01-A-1", "alpha"), ("P01-B-1", "beta"), ("P02-A-1", "audit")):
        model.start(state, key, "/test/" + name)
    model.report(state, "P01-A-1", "Read files", "Compute hashes", 1)
    model.report(state, "P01-B-1", "Check paths", "Compare results")
    model.report(
        state, "P02-A-1", "Waiting for reference data", "Check source files", 0, blocker="Missing receipt"
    )
    return state


def finish(state, home):
    """Run through actual selection, integration and acceptance with local files."""
    for row in state["rows"]:
        key = row["key"]
        if row["status"] == "pending":
            model.reserve(state, 1)
            model.start(state, key, "/test/release")
        dest = home / row["directory"]
        dest.mkdir(parents=True)
        (dest / "result.txt").write_bytes((home / "result.txt").read_bytes())
        if row["status"] != "passed":
            model.report(state, key, "Verification complete", "Submit", row["total"])
            model.submit(state, key, [artifact(dest, "result.txt")], "Manifest matches")
            model.review(state, key, True, "File checks complete")
        if key == "P01-B-1":
            quality.select(state, home, "P01-A-1", "Select the variant with all checkpoints complete")
        elif row["task"] != "P01":
            quality.select(state, home, key, "File checks passed")
    quality.integrate(state, home)
    quality.accept(state, home, "R1", "Integrated files match the original hashes")
    quality.deliver(state, home, "Final acceptance complete")


@contextmanager
def service():
    published = {}

    def publish(s, advance=True):
        if advance:
            s["seq"] += 1
            s["updated_at"] = now()
        nonlocal published
        published = copy.deepcopy(s)

    httpd = make_server(lambda: published, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.url, publish
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def chromium(p):
    for options in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
        try:
            return p.chromium.launch(headless=True, **options)
        except Error:
            continue
    raise RuntimeError("Chromium, Google Chrome or Microsoft Edge is required")


def fixture_page(browser, images):
    def save(name):
        if images is not None:
            page.evaluate("window.scrollTo(0, 0)")
            images["fixture-" + name + ".png"] = page.screenshot(full_page=True)

    page = browser.new_page(viewport={"width": 1366, "height": 840}, locale="en-GB")
    errors, requests = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda request: requests.append(request.url))
    return page, errors, requests, save


def exercise(browser, url, publish, folder, images=None):
    page, errors, requests, save = fixture_page(browser, images)
    transitions = []
    state = sample()
    publish(state)
    page.goto(url, wait_until="domcontentloaded")
    row = page.locator('tbody[data-key="P01-A-1"]')
    detail = row.locator(".detail")
    button = row.get_by_role("button")
    indicator = row.locator(".state .tag")
    expect(indicator).to_have_text("Running")
    expect(row.locator("progress")).to_have_attribute("max", "3")
    expect(page.locator('tbody[data-key="P01-B-1"] progress')).to_have_count(0)
    expect(page.locator("#gates")).to_contain_text("Needs verification")
    save("desktop")
    button.focus()
    page.keyboard.press("Enter")
    expect(detail).to_contain_text("Retain verification evidence")
    handle = button.element_handle()

    def observe(expected):
        start = time.monotonic()
        publish(state)
        expect(indicator).to_have_text(expected, timeout=5000)
        assert handle.evaluate("node => node.isConnected && node === document.activeElement")
        expect(detail).to_be_visible()
        transitions.append(
            dict(
                seq=state["seq"],
                at=now(),
                observed=expected,
                elapsed_ms=round((time.monotonic() - start) * 1000),
            )
        )

    transitions.append(dict(seq=state["seq"], at=now(), observed=indicator.inner_text()))
    key = "P01-A-1"
    model.report(state, key, "Mismatch found", "Check inputs", 1, blocker="Missing manifest")
    observe("Blocked")
    expect(detail).to_contain_text("Missing manifest")
    model.correct(state, key, "Complete the manifest and verify it again")
    model.report(state, key, "Complete the manifest", "Verify files", 2, ack="Instruction received")
    observe("Correcting")
    expect(detail).to_contain_text("Instruction received")
    (folder / "result.txt").write_text("fixture\n", encoding="utf-8")
    record = artifact(folder, "result.txt")
    model.report(state, key, "Checks complete", "Submit", 3)
    model.submit(state, key, [record], "Manifest matches")
    observe("Awaiting review")
    expect(detail).to_contain_text(record["sha256"])
    expect(detail.locator(".timeline")).to_contain_text("Missing manifest")
    save("expanded")
    model.review(state, key, True, "File hash review passed")
    observe("Passed")
    expect(detail.locator(".correction")).to_contain_text("File hash review passed")

    # A polling connection can remain healthy while an agent is stale.
    stale = model.lookup(state, "P01-B-1")
    stale["stale"] = True
    publish(state, advance=False)
    expect(page.locator(".stale")).to_have_text("Needs verification")
    page.get_by_role("button", name="Needs attention").click()
    expect(page.locator("tbody:visible")).to_have_count(2)
    page.get_by_role("button", name="All variants").click()
    expect(detail).to_be_visible()
    page.keyboard.press("/")
    expect(page.locator("#search")).to_be_focused()
    page.keyboard.type("beta")
    expect(page.locator("tbody:visible")).to_have_count(1)
    page.keyboard.press("Escape")
    expect(detail).to_be_visible()
    page.locator("#open-events").click()
    expect(page.get_by_role("dialog")).to_contain_text("File hash review passed")
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_be_hidden()
    button.click()
    page.locator('tbody[data-key="P03-A-1"] button').click()
    expect(page.locator("tbody.expanded")).to_contain_text("P01 · File verification")
    page.locator('tbody[data-key="P03-A-1"] button').click()

    for width in [1024, 941, 940, 768, 641, 640, 390, 320]:
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if width == 390:
            save("mobile")
    page.set_viewport_size({"width": 1366, "height": 840})
    button.click()
    attack = '<img src="https://example.invalid/" onerror="alert(1)">'
    stale["current"] = attack
    state["events"].append(dict(at=now(), kind="test", message=attack, key=""))
    publish(state)
    expect(page.locator('tbody[data-key="P01-B-1"] .current')).to_have_text(attack)
    expect(page.locator("img")).to_have_count(0)

    # A regressed sequence and network failure both preserve the last good snapshot.
    invalid = copy.deepcopy(state)
    invalid.update(seq=0, rows=[])
    publish(invalid, advance=False)
    expect(page.locator("#offline")).to_be_visible()
    expect(detail).to_contain_text("File hash review passed")
    publish(state)
    expect(page.locator("#offline")).to_be_hidden()
    page.context.set_offline(True)
    expect(page.locator("#connection")).to_have_text("Disconnected", timeout=8000)
    expect(detail).to_be_visible()
    page.context.set_offline(False)
    expect(page.locator("#connection")).to_have_text("Live", timeout=8000)
    expect(page.locator("#offline")).to_be_hidden()
    invalid = copy.deepcopy(state)
    invalid["id"] = "wrong-project"
    invalid["plan"]["goal"] = "This must stay hidden"
    publish(invalid)
    expect(page.locator("#offline")).to_be_visible()
    expect(page.locator("#goal")).not_to_contain_text("This must stay hidden")
    stress = copy.deepcopy(state)
    stress["plan"]["goal"] = "Multiline requirement" * 600
    stress["rows"][0]["agent"] = "agent" * 40
    stress["rows"][0]["history"] *= 12
    publish(stress)
    expect(page.locator("#offline")).to_be_hidden()
    expect(page.locator("#goal-toggle")).to_be_visible()
    page.locator("#goal-toggle").click()
    expect(page.locator("#goal-toggle")).to_have_text("Collapse goal")
    page.locator("#goal-toggle").click()
    for width in [1366, 768, 390, 320]:
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        assert detail.locator(".timeline").evaluate("(el) => el.scrollHeight > el.clientHeight")
    page.set_viewport_size({"width": 1366, "height": 840})
    stale.pop("stale")
    finish(state, folder)
    publish(state)
    expect(page.locator("#phase")).to_have_text("Delivered")
    expect(page.locator("#delivery")).to_contain_text("Integrated files match the original hashes")
    expect(page.locator("#delivery")).to_contain_text("1 / 1 reviewed")
    expect(page.locator("#tasks .state .tag", has_text=re.compile("^Selected$"))).to_have_count(3)
    expect(page.locator("#tasks .state .tag", has_text="Not selected")).to_have_count(1)
    expect(detail).to_be_visible()
    assert len([req for req in requests if req == url]) == 1
    assert all(urlsplit(req).netloc == urlsplit(url).netloc for req in requests)
    assert not errors, errors
    page.close()
    return dict(
        source="fixture",
        browser=browser.version,
        transitions=transitions,
        page_loads=1,
        polls=requests.count(url + "state"),
        errors=errors,
        checks=[
            "same row and focus",
            "history and artifacts",
            "stale with unchanged seq",
            "filter and keyboard",
            "dependency",
            "responsive width 320-1366",
            "literal untrusted markup",
            "regression rejected",
            "offline/reconnect",
            "foreign run rejected",
            "long goal and timeline",
            "selection and delivery",
        ],
    )


def exercise_resolution(browser, url, publish, folder, images=None):
    """Keep a failed review visible as history once a different candidate is selected."""
    plan = sample_plan()
    # Both names are valid task IDs. Neither is an input or selection until recorded.
    plan["tasks"][0]["id"] = "constructor"
    plan["tasks"][1]["id"] = "toString"
    plan["tasks"][2]["depends"] = ["constructor", "toString"]
    state = model.initial("resolution-fixture", plan, 3)
    model.confirm(state, plan_hash(plan), "Fixture approval")
    model.reserve(state, 3)
    winner, failed, audit, pending = state["rows"]
    for row in (winner, failed):
        key = row["key"]
        model.start(state, key, "/test/" + key)
        dest = folder / row["directory"]
        dest.mkdir(parents=True)
        (dest / "result.txt").write_text(key, encoding="utf-8")
        model.report(state, key, "Checks complete", "Submit", row["total"])
        model.submit(state, key, [artifact(dest, "result.txt")], "Check results submitted")
        model.review(state, key, True, "Initial checks complete")

    merged = quality.merge(state, folder, [winner["key"], failed["key"]], "C", "Python", "Combine checks")
    model.reserve(state, 1)
    model.start(state, merged["key"], "/test/merge")
    model.report(state, merged["key"], "Ready to submit", "Submit the merge", merged["total"])
    model.correct(state, merged["key"], "Review the merge")
    model.review(state, failed["key"], False, "Missing file hash")

    page, errors, requests, save = fixture_page(browser, images)

    def update():
        publish(state)
        expect(page.locator("#snapshot")).to_contain_text(f"#{state['seq']} · Updated")

    def group(row):
        return page.locator(f'tbody[data-key="{row["key"]}"]')

    def tab(name):
        return page.locator("#filters").get_by_role("button", name=name)

    publish(state)
    page.goto(url)
    expect(group(failed).locator(".state .tag")).to_have_text("Failed")
    expect(tab("Needs attention").locator("span")).to_have_text("2")
    expect(tab("In progress").locator("span")).to_have_text("0")
    expect(group(merged).locator(".state .tag")).to_have_text("Invalid source")
    expect(group(merged).locator(".current")).not_to_contain_text("submit")
    expect(group(merged).locator(".next")).to_contain_text("stop")
    group(merged).locator(".expand").click()
    expect(group(merged).locator(".detail")).to_contain_text("Ready to submit")
    expect(group(merged).locator(".correction")).to_contain_text("Review the merge")
    expect(group(merged).locator(".correction")).not_to_contain_text("Awaiting reply")
    expect(group(merged).locator(".correction")).not_to_contain_text("Awaiting review")
    save("invalid-source")
    merged["host_stopped"] = now()
    update()
    expect(group(merged).locator(".next")).to_contain_text("Verify and record the stop")
    model.stop(state, merged["key"], "Merge agent stop verified")
    update()
    expect(group(merged).locator(".state .tag")).to_have_text("Reassigned")
    expect(group(merged).locator(".current")).not_to_contain_text("submit")
    expect(group(merged).locator(".detail")).to_contain_text("Ready to submit")
    group(merged).locator(".expand").click()
    group(pending).locator(".expand").click()
    expect(group(pending).locator(".detail")).to_contain_text(
        "constructor · File verification, toString · Independent review"
    )
    group(pending).locator(".expand").click()
    tab("Needs attention").click()
    expect(page.locator("tbody:visible")).to_have_count(1)
    group(failed).locator(".expand").click()
    expect(group(failed).locator(".detail")).to_contain_text("Missing file hash")

    quality.select(state, folder, winner["key"], "All file hashes present")
    # Archived runs can still have the original next step on the failed row.
    failed["next"] = "Rework or reassign"
    update()
    expect(tab("Needs attention")).to_have_attribute("aria-pressed", "true")
    expect(tab("Needs attention").locator("span")).to_have_text("0")
    expect(tab("Needs attention")).to_be_focused()
    expect(page.locator("#empty")).to_be_visible()
    tab("All variants").click()
    expect(group(failed).locator(".detail")).to_be_visible()
    expect(group(failed).locator(".state")).to_contain_text("Failed")
    expect(group(failed).locator(".state")).to_contain_text("Not selected")
    expect(group(failed).locator(".next")).to_contain_text(winner["key"])
    expect(group(failed).locator(".detail")).to_contain_text("Missing file hash")
    expect(group(failed).locator(".detail")).not_to_contain_text("Rework or reassign")
    save("selection")

    # A provisional launch is not a registered worker. A takeover leaves
    # this reservation open until a controller reconciles the stop.
    expect(group(audit).locator(".state .tag")).to_have_text("Reserved")
    expect(group(audit).locator(".current")).not_to_contain_text("Waiting for native agent to start")
    audit["launch_seen"] = "a" * 16
    model.pause(state, "Switch lead session")
    update()
    expect(group(audit).locator(".state .tag")).to_have_text("Needs verification")
    expect(group(audit).locator(".agent")).to_contain_text("Unregistered")
    expect(group(audit).locator(".next")).to_contain_text("Verify and record the stop")
    expect(tab("Needs attention").locator("span")).to_have_text("1")
    model.stop(state, audit["key"], "Unregistered agent stop verified")
    model.resume(state, "Verify all work in progress")
    old = audit
    audit = quality.retry(state, old["key"], "New review round")
    model.reserve(state, 1)
    model.start(state, audit["key"], "/test/audit")
    update()
    expect(group(old).locator(".next")).not_to_contain_text("Reassign")
    expect(tab("In progress").locator("span")).to_have_text("1")
    search = page.locator("#search")
    search.fill("Needs verification")
    expect(page.locator("#empty")).to_be_visible()
    audit["stale"] = True
    publish(state, advance=False)
    expect(group(audit).locator(".stale")).to_be_visible()
    expect(group(audit).locator(".report")).to_contain_text("No report yet")
    expect(group(audit).locator(".report time")).to_have_attribute("datetime", audit["started_at"])
    expect(tab("Needs attention").locator("span")).to_have_text("1")
    audit["stale"] = False
    publish(state, advance=False)
    expect(page.locator("#empty")).to_be_visible()
    expect(search).to_be_focused()
    search.fill("")
    model.report(
        state, audit["key"], "Awaiting checks", "Waiting for the manifest", blocker="Missing checks"
    )
    model.correct(state, audit["key"], "Review the verification process")
    update()
    expect(group(audit).locator(".state .tag")).to_have_text("Correcting")
    expect(group(audit).locator(".current")).to_contain_text("Missing checks")
    expect(tab("Needs attention").locator("span")).to_have_text("1")
    expect(tab("In progress").locator("span")).to_have_text("0")
    search.fill("Agent stopped")
    audit["host_stopped"] = now()
    update()
    expect(group(audit)).to_be_visible()
    expect(group(audit).locator(".state .tag")).to_have_text("Needs verification")
    expect(group(audit).locator(".next")).to_contain_text("record the stop")
    expect(tab("Needs attention").locator("span")).to_have_text("1")
    search.fill("")
    expect(tab("In progress").locator("span")).to_have_text("0")
    model.pause(state, "Verify the stop again")
    update()
    expect(group(audit).locator(".next")).to_contain_text("Verify and record the stop")
    expect(group(audit).locator(".next")).not_to_contain_text("submit")
    save("verify-stop")
    model.stop(state, audit["key"], "Test complete, stop verified")
    update()
    expect(tab("Needs attention").locator("span")).to_have_text("1")
    model.cancel(state, "Test cancellation reason")
    update()
    expect(page.locator("#phase")).to_have_text("Cancelled")
    expect(page.locator("#issues")).to_contain_text("Test cancellation reason")
    expect(tab("Needs attention").locator("span")).to_have_text("0")
    expect(tab("Awaiting review").locator("span")).to_have_text("0")
    expect(page.locator("tbody:visible")).to_have_count(len(state["rows"]))
    expect(group(audit).locator(".next")).not_to_contain_text("Reassign")
    expect(group(audit).locator(".current")).to_contain_text("stop verified")
    group(audit).locator(".expand").click()
    expect(group(audit).locator(".correction")).to_contain_text("Review the verification process")
    expect(group(audit).locator(".correction")).to_contain_text("No reply")
    expect(group(audit).locator(".correction")).to_contain_text("Not reviewed")
    expect(group(pending).locator(".state .tag")).to_have_text("Stopped")
    expect(group(pending).locator(".current")).not_to_contain_text("Awaiting dispatch")
    expect(group(failed).locator(".detail")).to_contain_text("Missing file hash")
    save("cancel")
    assert requests.count(url) == 1
    assert all(urlsplit(req).netloc == urlsplit(url).netloc for req in requests)
    assert not errors, errors
    page.close()
    return dict(
        source="fixture",
        page_loads=1,
        polls=requests.count(url + "state"),
        errors=errors,
        checks=[
            "task IDs and inherited names",
            "invalid merge source awaiting stop",
            "correction retains unresolved blocker",
            "failed alternative archived after selection",
            "unregistered launch, takeover and retry",
            "filter count, expansion and keyboard focus",
            "first report overdue and restored with unchanged seq",
            "stopped worker pending verification",
            "cancel leaves only historical records",
        ],
    )


def exercise_exchange(browser, url, publish, folder, images=None):
    """Use explicit ledger fixtures, never count these as observed native traffic."""
    page, errors, requests, save = fixture_page(browser, images)
    state = sample()
    state.pop("messages", None)
    publish(state)
    page.goto(url, wait_until="domcontentloaded")
    expect(page.locator("#connection")).to_have_text("Live")
    expect(page.locator("#exchange")).to_be_hidden()
    expect(page.locator("#participation")).to_be_hidden()

    first, peer = "P01-A-1", "P02-A-1"
    fixture = folder / "sample.json"
    fixture.write_text('{"revision":1}', encoding="utf8")
    before = artifact(folder, fixture.name)
    attack = '<img src="/fixture" onerror="alert(1)">'
    state["participation"] = dict(minimum=8, distinct=3, peak=3, reviewed=0, fresh_needed=5)
    saved_phase = state["phase"]
    for closed in ("delivered", "cancelled"):
        state["phase"] = closed
        publish(state)
        expect(page.locator("#participation")).to_have_text(
            "Agents registered 3 · Submitted and reviewed 0 · Peak concurrency 3"
        )
    state["phase"] = saved_phase
    state["messages"] = [
        dict(
            id="M1",
            version="V1",
            sender=first,
            recipient=peer,
            kind="handoff",
            at=now(),
            text="Check the version " + attack,
            status="pending",
            files=[before],
        ),
        dict(
            id="M2",
            version="V1",
            sender=peer,
            recipient="main",
            kind="feedback",
            at=now(),
            text="Please review the upstream source",
            status="accepted",
            ack="Review started",
            ack_at=now(),
            reply_to="M1",
        ),
        dict(
            id="M3",
            version="V1",
            sender="main",
            recipient=peer,
            kind="handoff",
            at=now(),
            text="Forward the selected upstream version",
            status="void",
            source="P00-A-1",
        ),
    ]
    publish(state)
    expect(page.locator("#participation")).to_contain_text("Submitted and reviewed 0")
    expect(page.locator("#participation")).to_contain_text("Minimum 8")
    expect(page.locator("#participation")).to_contain_text("Peak concurrency 3 · Multiple batches required")
    expect(page.locator("#exchange-counts")).to_have_text(
        "Peers 1 · To lead 1 · From lead 1 · Corrections 0"
    )
    page.locator("#exchange summary").click()
    feed = page.locator("#exchange-list")
    alert = page.locator("#exchange-alert")
    pending = page.locator('tbody[data-key="P02-A-1"] .awaiting')
    expect(pending).to_have_text("Awaiting reply 1")
    expect(feed).to_contain_text("Forwarded from")
    expect(feed).to_contain_text("P00-A-1")
    expect(feed).to_contain_text("Review started")
    expect(feed).to_contain_text(attack)
    expect(feed).to_contain_text(before["sha256"])
    expect(page.locator("img")).to_have_count(0)
    page.locator('[data-channel="peer"]').click()
    expect(feed.locator("li")).to_have_count(1)
    expect(feed).to_contain_text("P01-A-1 · /test/alpha → P02-A-1 · /test/audit")
    msg = state["messages"][0]
    msg.update(status="rejected", ack="Version two required", ack_at=now())
    publish(state)
    expect(feed).to_contain_text("Rejected · Lead review needed")
    model.report(state, first, "Old version detected", "Awaiting correction", 1, artifacts=[before])
    model.correct(state, first, "Correct the version number to match the manifest")
    msg["correction"] = "C1"
    model.lookup(state, first)["corrections"][0]["message"] = msg["id"]
    publish(state)
    expect(feed).to_contain_text("Correction linked")
    expect(feed).not_to_contain_text("Rejected · Lead review needed")
    expect(feed).to_contain_text("P01-A-1 · C1")
    expect(pending).to_have_count(0)
    expect(alert).to_have_text("Open 2 · Awaiting reply 1")
    expect(page.locator('[data-channel="peer"]')).to_be_focused()
    page.locator('[data-channel="all"]').click()
    page.select_option("#receipt-filter", "open")
    expect(feed.locator("li")).to_have_count(2)
    save("exchange")
    for width in (941, 640, 390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if width == 390:
            save("exchange-mobile")
    page.set_viewport_size({"width": 1366, "height": 840})
    page.locator('[data-channel="correct"]').click()
    model.report(
        state, first, "Revising", "Submit the revision", 2, ack="Correction request received", ack_id="C1"
    )
    publish(state)
    expect(feed).to_contain_text("Correction request received")
    expect(feed).to_contain_text("Linked message")
    expect(alert).to_have_text("Open 2 · Awaiting reply 0")
    fixture.write_text('{"revision":2}', encoding="utf8")
    after = artifact(folder, fixture.name)
    model.report(state, first, "New version ready", "Verify the hash", 3)
    model.submit(state, first, [after], "Version two meets the correction request")
    publish(state)
    expect(feed).to_contain_text("Submitted · Awaiting review")
    expect(feed).to_contain_text(before["sha256"])
    expect(feed).to_contain_text(after["sha256"])
    expect(feed).to_contain_text("Version two meets the correction request")
    msg.update(status="closed", resolution="Replacement complete", resolved_at=now())
    model.review(state, first, True, "Version two passed the field checks")
    publish(state)
    expect(alert).to_have_text("All resolved")
    expect(page.locator("#exchange-empty")).to_be_visible()
    page.select_option("#receipt-filter", "done")
    expect(feed).to_contain_text("Review passed")
    expect(feed).to_contain_text("Version two passed the field checks")
    page.locator('[data-channel="all"]').click()
    query = page.locator("#exchange-query")
    query.fill("Replacement complete")
    expect(feed.locator("li")).to_have_count(1)
    expect(feed).to_contain_text("Version two required")
    invalid = copy.deepcopy(state)
    invalid["messages"][0]["files"] = [None]
    publish(invalid)
    expect(page.locator("#offline")).to_be_visible()
    expect(feed).to_contain_text("Replacement complete")
    publish(state)
    expect(page.locator("#offline")).to_be_hidden()
    expect(query).to_be_focused()
    query.fill("")
    page.select_option("#receipt-filter", "impact")
    state["messages"][2]["needs_check"] = True
    publish(state)
    expect(feed).to_contain_text("Voided · Impact review needed")
    expect(alert).to_have_text("Open 1 · Awaiting reply 0")
    assert requests.count(url) == 1
    assert all(urlsplit(req).netloc == urlsplit(url).netloc for req in requests)
    assert not errors, errors
    page.close()
    return dict(
        source="fixture",
        page_loads=1,
        polls=requests.count(url + "state"),
        errors=errors,
        checks=[
            "legacy state, multiple waves and concurrency peak",
            "peer, upward and delegated handoff",
            "receipt, rejection, resolution and filtered search",
            "correction evidence and retest",
            "unchanged focus, literal text, invalid snapshot recovery, widths 320-1366",
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="optional location for fixture screenshots and JSON")
    out = parser.parse_args().out
    images = {} if out else None
    if out:
        bootstrap.check_output(out / "fixture-browser.json")
    with tempfile.TemporaryDirectory() as folder, service() as (url, publish), sync_playwright() as p:
        browser = chromium(p)
        try:
            result = exercise(browser, url, publish, Path(folder), images)
            result["resolution"] = exercise_resolution(
                browser, url, publish, Path(folder) / "resolution", images
            )
            result["exchange"] = exercise_exchange(browser, url, publish, Path(folder), images)
        finally:
            browser.close()
    report = json.dumps(result, ensure_ascii=False, indent=2)
    print(report)
    if out:
        outputs = {out / name: data for name, data in images.items()}
        outputs[out / "fixture-browser.json"] = (report + "\n").encode("utf-8")
        bootstrap.save_evidence(outputs)


if __name__ == "__main__":
    main()
