"""Optional browser integration test. Uses in-memory model transitions, not native agents.

Run python tests/browser_board.py [--out .lab/browser]. Requires Playwright and
Chromium, Chrome or Edge. Never attaches to a user's browser profile.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import bootstrap
from playwright.sync_api import Error, expect, sync_playwright

import swarm
from swarm_it import controller, model, quality, reading, runtime
from swarm_it.board import make_server
from swarm_it.common import artifact, now
from swarm_it.records import NAMES, plan_hash
from swarm_it.store import Store, principal


def sample_plan():
    """Label synthetic agent identities explicitly. Avoid relying on live projects."""

    def task(code, title, deps, variants):
        return dict(
            id=code,
            title=title,
            depends=deps,
            requirements=["R1"],
            acceptance="核对输入和输出",
            variants=[
                dict(id=letter, tool=tool, reason="对照测试", checks=checks)
                for letter, tool, checks in variants
            ],
        )

    return dict(
        version="V1",
        goal="验证交付物、纠偏与复验流程",
        planner="浏览器测试夹具",
        clarifications=["不调用真实子代理"],
        requirements=[dict(id="R1", text="保留核验依据", acceptance="校验文件摘要")],
        tasks=[
            task(
                "P01",
                "文件校验",
                [],
                [
                    ("A", "Python", ["读取", "计算", "比对"]),
                    ("B", "PowerShell", []),
                ],
            ),
            task("P02", "独立复核", [], [("A", "审查", ["核实"])]),
            task("P03", "交付包", ["P01", "P02"], [("A", "归档", ["打包"])]),
        ],
    )


def sample(*, budget=None):
    plan = sample_plan()
    if budget:
        plan["budget"] = budget
    state = model.initial("browser-fixture", plan, 3)
    model.confirm(state, plan_hash(plan), "测试夹具确认")
    model.reserve(state, 3)
    for key, name in (("P01-A-1", "alpha"), ("P01-B-1", "beta"), ("P02-A-1", "audit")):
        model.start(state, key, "/test/" + name)
    model.report(state, "P01-A-1", "读取文件", "计算摘要", 1)
    model.report(state, "P01-B-1", "检查路径", "比较结果")
    model.report(state, "P02-A-1", "等待对照依据", "核对原始材料", 0, blocker="缺少签收记录")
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
            model.report(state, key, "完成验证", "提交", row["total"])
            model.submit(state, key, [artifact(dest, "result.txt")], "清单内容相符")
            model.review(state, key, True, "核对文件完成")
        if key == "P01-B-1":
            quality.select(state, home, "P01-A-1", "采用检查点完整的候选稿")
        elif row["task"] != "P01":
            quality.select(state, home, key, "文件验证通过")
    quality.integrate(state, home)
    quality.accept(state, home, "R1", "集成后的文件摘要与源材料一致")
    quality.deliver(state, home, "总体验收完成")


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

    page = browser.new_page(viewport={"width": 1366, "height": 840}, locale="zh-CN")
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
    expect(indicator).to_have_text("执行中")
    expect(row.locator("progress")).to_have_attribute("max", "3")
    expect(page.locator('tbody[data-key="P01-B-1"] progress')).to_have_count(0)
    expect(page.locator("#gates")).to_contain_text("待核实")
    expect(page.locator("#budget")).to_be_hidden()
    save("desktop")
    button.focus()
    page.keyboard.press("Enter")
    expect(detail).to_contain_text("保留核验依据")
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
    model.report(state, key, "发现不一致", "核对输入", 1, blocker="缺少清单")
    observe("受阻")
    expect(detail).to_contain_text("缺少清单")
    model.correct(state, key, "补齐清单并复验")
    model.report(state, key, "补齐清单", "校验文件", 2, ack="已收到指令")
    observe("修正中")
    expect(detail).to_contain_text("已收到指令")
    (folder / "result.txt").write_text("fixture\n", encoding="utf-8")
    record = artifact(folder, "result.txt")
    model.report(state, key, "完成核对", "提交", 3)
    model.submit(state, key, [record], "清单内容相符")
    observe("待复验")
    expect(detail).to_contain_text(record["sha256"])
    expect(detail.locator(".timeline")).to_contain_text("缺少清单")
    save("expanded")
    model.review(state, key, True, "文件摘要复核通过")
    observe("已通过")
    expect(detail.locator(".correction")).to_contain_text("文件摘要复核通过")

    # A polling connection can remain healthy while an agent is stale.
    stale = model.lookup(state, "P01-B-1")
    stale["stale"] = True
    publish(state, advance=False)
    expect(page.locator(".stale")).to_have_text("待核实")
    page.get_by_role("button", name="需关注").click()
    expect(page.locator("tbody:visible")).to_have_count(2)
    page.get_by_role("button", name="全部方案").click()
    expect(detail).to_be_visible()
    page.keyboard.press("/")
    expect(page.locator("#search")).to_be_focused()
    page.keyboard.type("beta")
    expect(page.locator("tbody:visible")).to_have_count(1)
    page.keyboard.press("Escape")
    expect(detail).to_be_visible()
    page.locator("#open-events").click()
    expect(page.get_by_role("dialog")).to_contain_text("文件摘要复核通过")
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_be_hidden()
    button.click()
    page.locator('tbody[data-key="P03-A-1"] button').click()
    expect(page.locator("tbody.expanded")).to_contain_text("P01 · 文件校验")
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
    expect(detail).to_contain_text("文件摘要复核通过")
    publish(state)
    expect(page.locator("#offline")).to_be_hidden()
    page.context.set_offline(True)
    expect(page.locator("#connection")).to_have_text("同步中断", timeout=8000)
    expect(detail).to_be_visible()
    page.context.set_offline(False)
    expect(page.locator("#connection")).to_have_text("自动同步", timeout=8000)
    expect(page.locator("#offline")).to_be_hidden()
    invalid = copy.deepcopy(state)
    invalid["id"] = "wrong-project"
    invalid["plan"]["goal"] = "不应显示"
    publish(invalid)
    expect(page.locator("#offline")).to_be_visible()
    expect(page.locator("#goal")).not_to_contain_text("不应显示")
    stress = copy.deepcopy(state)
    stress["plan"]["goal"] = "多行需求" * 600
    stress["rows"][0]["agent"] = "agent" * 40
    stress["rows"][0]["history"] *= 12
    publish(stress)
    expect(page.locator("#offline")).to_be_hidden()
    expect(page.locator("#goal-toggle")).to_be_visible()
    page.locator("#goal-toggle").click()
    expect(page.locator("#goal-toggle")).to_have_text("收起目标")
    page.locator("#goal-toggle").click()
    for width in [1366, 768, 390, 320]:
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        assert detail.locator(".timeline").evaluate("(el) => el.scrollHeight > el.clientHeight")
    page.set_viewport_size({"width": 1366, "height": 840})
    stale.pop("stale")
    finish(state, folder)
    publish(state)
    expect(page.locator("#phase")).to_have_text("已交付")
    expect(page.locator("#delivery")).to_contain_text("集成后的文件摘要与源材料一致")
    expect(page.locator("#delivery")).to_contain_text("1 / 1 项已复验")
    expect(page.locator("#tasks .state .tag", has_text="已采用")).to_have_count(3)
    expect(page.locator("#tasks .state .tag", has_text="未采用")).to_have_count(1)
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
    model.confirm(state, plan_hash(plan), "测试夹具确认")
    model.reserve(state, 3)
    winner, failed, audit, pending = state["rows"]
    for row in (winner, failed):
        key = row["key"]
        model.start(state, key, "/test/" + key)
        dest = folder / row["directory"]
        dest.mkdir(parents=True)
        (dest / "result.txt").write_text(key, encoding="utf-8")
        model.report(state, key, "完成检查", "提交", row["total"])
        model.submit(state, key, [artifact(dest, "result.txt")], "提交检查结果")
        model.review(state, key, True, "初步核对完成")

    merged = quality.merge(state, folder, [winner["key"], failed["key"]], "C", "Python", "合并检查")
    model.reserve(state, 1)
    model.start(state, merged["key"], "/test/merge")
    model.report(state, merged["key"], "准备提交", "提交合并稿", merged["total"])
    model.correct(state, merged["key"], "复核合并稿")
    model.review(state, failed["key"], False, "缺少文件摘要")

    page, errors, requests, save = fixture_page(browser, images)

    def update():
        publish(state)
        expect(page.locator("#snapshot")).to_contain_text(f"#{state['seq']}　更新于")

    def group(row):
        return page.locator(f'tbody[data-key="{row["key"]}"]')

    def tab(name):
        return page.get_by_role("button", name=name)

    publish(state)
    page.goto(url)
    expect(group(failed).locator(".state .tag")).to_have_text("未通过")
    expect(tab("需关注").locator("span")).to_have_text("2")
    expect(tab("进行中").locator("span")).to_have_text("0")
    expect(group(merged).locator(".state .tag")).to_have_text("来源失效")
    expect(group(merged).locator(".current")).not_to_contain_text("提交")
    expect(group(merged).locator(".next")).to_contain_text("停止")
    group(merged).locator(".expand").click()
    expect(group(merged).locator(".detail")).to_contain_text("准备提交")
    expect(group(merged).locator(".correction")).to_contain_text("复核合并稿")
    expect(group(merged).locator(".correction")).not_to_contain_text("待回执")
    expect(group(merged).locator(".correction")).not_to_contain_text("待复验")
    save("invalid-source")
    merged["host_stopped"] = now()
    update()
    expect(group(merged).locator(".next")).to_contain_text("核实停工")
    model.stop(state, merged["key"], "已核实合并代理停止")
    update()
    expect(group(merged).locator(".state .tag")).to_have_text("已改派")
    expect(group(merged).locator(".current")).not_to_contain_text("提交")
    expect(group(merged).locator(".detail")).to_contain_text("准备提交")
    group(merged).locator(".expand").click()
    group(pending).locator(".expand").click()
    expect(group(pending).locator(".detail")).to_contain_text("constructor · 文件校验、toString · 独立复核")
    group(pending).locator(".expand").click()
    tab("需关注").click()
    expect(page.locator("tbody:visible")).to_have_count(1)
    group(failed).locator(".expand").click()
    expect(group(failed).locator(".detail")).to_contain_text("缺少文件摘要")

    quality.select(state, folder, winner["key"], "文件摘要齐全")
    # Archived runs can still have the original next step on the failed row.
    failed["next"] = "返工或改派"
    update()
    expect(tab("需关注")).to_have_attribute("aria-pressed", "true")
    expect(tab("需关注").locator("span")).to_have_text("0")
    expect(tab("需关注")).to_be_focused()
    expect(page.locator("#empty")).to_be_visible()
    tab("全部方案").click()
    expect(group(failed).locator(".detail")).to_be_visible()
    expect(group(failed).locator(".state")).to_contain_text("未通过")
    expect(group(failed).locator(".state")).to_contain_text("未采用")
    expect(group(failed).locator(".next")).to_contain_text(winner["key"])
    expect(group(failed).locator(".detail")).to_contain_text("缺少文件摘要")
    expect(group(failed).locator(".detail")).not_to_contain_text("返工或改派")
    save("selection")

    # A provisional launch is not a registered worker. A takeover leaves
    # this reservation open until a controller reconciles the stop.
    expect(group(audit).locator(".state .tag")).to_have_text("待登记")
    expect(group(audit).locator(".current")).not_to_contain_text("等待原生代理启动")
    audit["launch_seen"] = "a" * 16
    model.pause(state, "更换主会话")
    update()
    expect(group(audit).locator(".state .tag")).to_have_text("待核实")
    expect(group(audit).locator(".agent")).to_contain_text("未登记")
    expect(group(audit).locator(".next")).to_contain_text("核实停工")
    expect(tab("需关注").locator("span")).to_have_text("1")
    model.stop(state, audit["key"], "已核实未登记代理停止")
    model.resume(state, "核实所有在途工作")
    old = audit
    audit = quality.retry(state, old["key"], "新一轮复核")
    model.reserve(state, 1)
    model.start(state, audit["key"], "/test/audit")
    update()
    expect(group(old).locator(".next")).not_to_contain_text("改派")
    expect(tab("进行中").locator("span")).to_have_text("1")
    search = page.locator("#search")
    search.fill("待核实")
    expect(page.locator("#empty")).to_be_visible()
    audit["stale"] = True
    publish(state, advance=False)
    expect(group(audit).locator(".stale")).to_be_visible()
    expect(group(audit).locator(".report")).to_contain_text("暂无回报")
    expect(group(audit).locator(".report time")).to_have_attribute("datetime", audit["started_at"])
    expect(tab("需关注").locator("span")).to_have_text("1")
    audit["stale"] = False
    publish(state, advance=False)
    expect(page.locator("#empty")).to_be_visible()
    expect(search).to_be_focused()
    search.fill("")
    model.report(state, audit["key"], "等待核查", "等待清单", blocker="待补核对项")
    model.correct(state, audit["key"], "复核校验流程")
    update()
    expect(group(audit).locator(".state .tag")).to_have_text("修正中")
    expect(group(audit).locator(".current")).to_contain_text("待补核对项")
    expect(tab("需关注").locator("span")).to_have_text("1")
    expect(tab("进行中").locator("span")).to_have_text("0")
    search.fill("代理已停止")
    audit["host_stopped"] = now()
    update()
    expect(group(audit)).to_be_visible()
    expect(group(audit).locator(".state .tag")).to_have_text("待核实")
    expect(group(audit).locator(".next")).to_contain_text("记录停止")
    expect(tab("需关注").locator("span")).to_have_text("1")
    search.fill("")
    expect(tab("进行中").locator("span")).to_have_text("0")
    model.pause(state, "再次核实停工")
    update()
    expect(group(audit).locator(".next")).to_contain_text("核实停工")
    expect(group(audit).locator(".next")).not_to_contain_text("提交")
    save("verify-stop")
    model.stop(state, audit["key"], "测试结束，已核实停止")
    update()
    expect(tab("需关注").locator("span")).to_have_text("1")
    model.cancel(state, "测试取消依据")
    update()
    expect(page.locator("#phase")).to_have_text("已取消")
    expect(page.locator("#issues")).to_contain_text("测试取消依据")
    expect(tab("需关注").locator("span")).to_have_text("0")
    expect(tab("待复验").locator("span")).to_have_text("0")
    expect(page.locator("tbody:visible")).to_have_count(len(state["rows"]))
    expect(group(audit).locator(".next")).not_to_contain_text("改派")
    expect(group(audit).locator(".current")).to_contain_text("已核实停止")
    group(audit).locator(".expand").click()
    expect(group(audit).locator(".correction")).to_contain_text("复核校验流程")
    expect(group(audit).locator(".correction")).to_contain_text("无回执")
    expect(group(audit).locator(".correction")).to_contain_text("未复验")
    expect(group(pending).locator(".state .tag")).to_have_text("已停止")
    expect(group(pending).locator(".current")).not_to_contain_text("等待分派")
    expect(group(failed).locator(".detail")).to_contain_text("缺少文件摘要")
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
    expect(page.locator("#connection")).to_have_text("自动同步")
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
            "本版已登记 3 名子代理 · 已提交并复验 0 名 · 登记在途峰值 3"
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
            text="核对版本 " + attack,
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
            text="请复核上游",
            status="accepted",
            ack="已开始复核",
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
            text="代交上游选定版本",
            status="void",
            source="P00-A-1",
        ),
    ]
    publish(state)
    expect(page.locator("#participation")).to_contain_text("已提交并复验 0 名")
    expect(page.locator("#participation")).to_contain_text("最低要求 8 名")
    expect(page.locator("#participation")).to_contain_text("登记在途峰值 3 · 单批名额不足")
    expect(page.locator("#exchange-counts")).to_have_text("横向 1 上行 1 下行 1 纠偏 0")
    expect(page.locator("#net-metrics dd").last).to_have_text("0")
    page.locator("#exchange summary").click()
    feed = page.locator("#exchange-list")
    alert = page.locator("#exchange-alert")
    pending = page.locator('tbody[data-key="P02-A-1"] .awaiting')
    expect(pending).to_have_text("待回执 1")
    expect(feed).to_contain_text("代交来源")
    expect(feed).to_contain_text("P00-A-1")
    expect(feed).to_contain_text("已开始复核")
    expect(feed).to_contain_text(attack)
    expect(feed).to_contain_text(before["sha256"])
    expect(page.locator("img")).to_have_count(0)
    page.locator('[data-channel="peer"]').click()
    expect(feed.locator("li")).to_have_count(1)
    expect(feed).to_contain_text("P01-A-1 · /test/alpha → P02-A-1 · /test/audit")
    msg = state["messages"][0]
    msg.update(status="rejected", ack="需要第二版", ack_at=now())
    publish(state)
    expect(feed).to_contain_text("拒收待主代理核查")
    model.report(state, first, "检查发现旧版", "等待更正", 1, artifacts=[before])
    model.correct(state, first, "按清单更正版本号")
    msg["correction"] = "C1"
    model.lookup(state, first)["corrections"][0]["message"] = msg["id"]
    publish(state)
    expect(feed).to_contain_text("已关联纠偏")
    expect(feed).not_to_contain_text("拒收待主代理核查")
    expect(feed).to_contain_text("P01-A-1 · C1")
    expect(pending).to_have_count(0)
    expect(alert).to_have_text("未解决 2 · 待回执 1")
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
    model.report(state, first, "正在改稿", "提交新版", 2, ack="已收到更正要求", ack_id="C1")
    publish(state)
    expect(feed).to_contain_text("已收到更正要求")
    expect(feed).to_contain_text("关联消息")
    expect(alert).to_have_text("未解决 2 · 待回执 0")
    fixture.write_text('{"revision":2}', encoding="utf8")
    after = artifact(folder, fixture.name)
    model.report(state, first, "新版已生成", "核对摘要", 3)
    model.submit(state, first, [after], "第二版与更正要求一致")
    publish(state)
    expect(feed).to_contain_text("已提交 · 待复验")
    expect(feed).to_contain_text(before["sha256"])
    expect(feed).to_contain_text(after["sha256"])
    expect(feed).to_contain_text("第二版与更正要求一致")
    msg.update(status="closed", resolution="完成换版", resolved_at=now())
    model.review(state, first, True, "复核第二版字段合格")
    publish(state)
    expect(alert).to_have_text("无待处理")
    expect(page.locator("#exchange-empty")).to_be_visible()
    page.select_option("#receipt-filter", "done")
    expect(feed).to_contain_text("复验通过")
    expect(feed).to_contain_text("复核第二版字段合格")
    page.locator('[data-channel="all"]').click()
    query = page.locator("#exchange-query")
    query.fill("完成换版")
    expect(feed.locator("li")).to_have_count(1)
    expect(feed).to_contain_text("需要第二版")
    invalid = copy.deepcopy(state)
    invalid["messages"][0]["files"] = [None]
    publish(invalid)
    expect(page.locator("#offline")).to_be_visible()
    expect(feed).to_contain_text("完成换版")
    publish(state)
    expect(page.locator("#offline")).to_be_hidden()
    expect(query).to_be_focused()
    query.fill("")
    page.select_option("#receipt-filter", "impact")
    state["messages"][2]["needs_check"] = True
    publish(state)
    expect(feed).to_contain_text("已失效 · 待核查影响")
    expect(alert).to_have_text("未解决 1 · 待回执 0")
    page.select_option("#receipt-filter", "handoff")
    expect(feed.locator("li")).to_have_count(0)
    state["messages"].append(
        dict(
            id="M4",
            version="V1",
            sender=first,
            recipient=peer,
            kind="handoff",
            at=now(),
            text="替换第一版",
            status="accepted",
            files=[after],
            replaces="M1",
            ack="签收第二版",
            ack_at=now(),
        )
    )
    publish(state)
    expect(page.locator("#net-metrics dd").last).to_have_text("1")
    expect(feed.locator("li")).to_have_count(1)
    expect(feed).to_contain_text("签收第二版")
    expect(feed).not_to_contain_text("需要第二版")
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
            "signed file handoffs exclude closed originals and ordinary receipts",
            "unchanged focus, literal text, invalid snapshot recovery, widths 320-1366",
        ],
    )


def exercise_worksheet(browser, url, publish, folder, images=None):
    """Exercise SQLite, Markdown and HTTP projections with synthetic identities and counters."""
    page, errors, requests, save = fixture_page(browser, images)
    plan = sample_plan()
    subjects = ["核对目录", "复核摘要", "检查路径", "验证编码", "比对版本"]
    tasks = []
    for i, title in enumerate(subjects, 1):
        task = copy.deepcopy(plan["tasks"][0])
        task.update(id=f"P{i:02}", title=title)
        if i < 3:
            task["variants"] = task["variants"][:1]
        tasks.append(task)
    plan["tasks"] = tasks
    plan["goal"] = "核对文件清单与验收证据（模拟看板）"
    state = model.initial("worksheet-fixture", plan, 8)
    reading.enable(state)
    model.confirm(state, plan_hash(plan), "测试夹具确认")
    rows = model.reserve(state, 8)
    for i, row in enumerate(rows, 1):
        model.start(state, row["key"], f"/fixture/agent-{i}", principal(row["key"]))
    folder.mkdir()
    store = Store(folder)
    run = state["id"]
    store.create(state, principal("main"))
    parser = swarm.parser()

    def invoke(key, cmd, *args):
        parsed = parser.parse_args(["--root", str(folder), "--run", run, cmd, key, *args])
        with patch.dict(os.environ, CODEX_THREAD_ID=key, CODEX_SESSION_ID="main"):
            return controller.execute(parsed)

    def snapshot():
        view = runtime.snapshot(store, run, online=True)
        stamp = now()
        view["usage"] = dict(cached=1280, input=64, output=32, total=1376, at=stamp)
        view["rows"][0]["usage"] = dict(cached=0, input=128, output=24, total=152, at=stamp)
        return view

    publish(runtime.snapshot(store, run, online=True), advance=False)
    page.goto(url)
    row = page.locator('tbody[data-key="P01-A-1"]')
    detail = row.locator(".detail")
    metrics = page.locator("#net-metrics dd")
    expect(metrics).to_have_text(["1", "0", "0", "0"])
    expect(page.locator("#net-links .net-peer")).to_have_count(0)
    expect(page.locator("#main-usage")).to_contain_text("宿主数据不可用")
    expect(page.locator(".read-state")).to_have_count(8)
    expect(row.locator(".read-state")).to_have_text("待阅读 0 / 4")
    page.locator('#net-nodes [data-key="P05-B-1"]').click()
    expect(page.locator("#net-contacts")).to_contain_text("暂无在途同伴")
    page.locator('#net-nodes [data-key="P01-A-1"]').click()
    expect(page.locator("#net-contacts")).to_contain_text("P02-A-1")
    expect(page.locator("#net-contacts")).not_to_contain_text("P05-B-1")
    row.locator(".expand").click()
    expect(detail.locator(".usage")).to_contain_text("宿主数据不可用")

    for item in rows:
        key = item["key"]
        read = invoke(key, "read")
        assert set(read["documents"]) == set(NAMES)
        invoke(
            key,
            "report",
            "--current",
            "核实材料",
            "--next",
            "复查清单",
            "--done",
            str(min(1, item["total"])),
            "--completed",
            "目录中 12 个文件已逐项编号",
        )
    state = snapshot()
    first = state["rows"][0]
    read = first["readback"]
    publish(state, advance=False)
    expect(page.locator(".read-state.good")).to_have_count(8)
    expect(page.locator("#main-usage dd")).to_have_text(["1,280", "64", "32", "1,376"])
    expect(detail.locator(".usage dd")).to_have_text(["0", "128", "24", "152"])
    expect(detail.locator(".reading time")).to_have_attribute("datetime", read["at"])
    for filename in NAMES:
        lines = "、".join(map(str, read["ranges"][filename]))
        expect(detail.locator(".reading")).to_contain_text(filename + " · 第 " + lines + " 行")
    expect(detail).to_contain_text(f"V1 · 快照 #{read['seq']}")
    expect(detail).to_contain_text(first["completed"])
    expect(detail).to_contain_text("子代理本人")
    attention = page.get_by_role("button", name="需关注")
    expect(attention.locator("span")).to_have_text("0")
    key = first["key"]
    with store.edit(run, owner=principal("main")) as (saved, *_):
        reading.invalidate(saved, principal(key))
    state = snapshot()
    publish(state, advance=False)
    expect(row.locator(".read-state")).to_contain_text("阅读过期")
    expect(attention.locator("span")).to_have_text("1")
    state["rows"][0]["readback"].update(stale=False, files=list(NAMES[:-1]) + [NAMES[0]])
    publish(state, advance=False)
    expect(row.locator(".read-state")).to_contain_text("待补读 3 / 4")
    expect(detail.locator(".reading")).to_contain_text("缺少记录")
    invoke(key, "read", "--delta")
    invoke(
        key,
        "report",
        "--current",
        "核对文件清单",
        "--next",
        "补齐签收依据",
        "--done",
        "2",
        "--blocker",
        "缺少签收单",
        "--help-request",
        "请核对归档批次与文件版本",
    )
    state = snapshot()
    first = state["rows"][0]
    publish(state, advance=False)
    expect(row.locator(".read-state")).to_contain_text("已读 4 / 4")
    expect(row.locator(".current")).to_contain_text(first["help"])
    expect(detail).to_contain_text("缺少签收单")
    expect(detail).to_contain_text(first["help"])
    expect(row.locator(".expand")).to_be_focused()
    save("worksheet")
    for width in (1280, 941, 641, 390, 320):
        page.set_viewport_size({"width": width, "height": 850})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if width == 390:
            save("worksheet-mobile")
    state = runtime.snapshot(store, run, online=True)
    state["rows"][1]["host_stopped"] = now()
    publish(state, advance=False)
    expect(page.locator("#net-contacts")).not_to_contain_text("P02-A-1")
    expect(metrics).to_have_text(["0", "0", "0", "0"])
    expect(page.locator("#main-usage")).to_contain_text("宿主数据不可用")
    expect(detail.locator(".usage")).to_contain_text("宿主数据不可用")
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
            "eight read records, missing, duplicate, stale and refreshed ranges",
            "contact availability without traffic, isolated candidates and stopped peer",
            "worker completion, blocker and help with retained focus",
            "thread counters distinguish unavailable and zero",
        ],
    )


def exercise_budget(browser, url, publish, images=None):
    """Project synthetic charges through the public viewer, without running an evaluator."""

    def refresh(state):
        state["seq"] += 1
        publish(runtime.public_state(copy.deepcopy(state)), advance=False)

    for split in (False, True):
        page, errors, requests, save = fixture_page(browser, images)
        rule = dict(limit=3, evaluator="fixture.py")
        if split:
            rule["final_reserve"] = 1
        state = sample(budget=rule)
        state["trials"] = [dict(tag="first", result="模拟失败")]
        refresh(state)
        page.goto(url)
        labels, amounts = page.locator("#budget dt"), page.locator("#budget dd")
        expect(page.locator("#budget")).to_be_visible()
        if not split:
            expect(labels).to_have_text(["总计"])
            expect(amounts).to_have_text(["已用 1 / 3 · 剩余 2"])
        else:
            expect(labels).to_have_text(["总计", "探索", "终评预留"])
            expect(amounts).to_have_text(
                ["已用 1 / 3 · 剩余 2", "已用 1 / 2 · 剩余 1", "已用 0 / 1 · 剩余 1"]
            )
            tag = "explore-" + "a" * 40
            state["trials"].append(dict(tag=tag, stage="explore"))
            refresh(state)
            expect(labels.last).to_have_text("未结编号")
            expect(amounts).to_have_text(
                ["已用 2 / 3 · 剩余 1", "已用 2 / 2 · 剩余 0", "已用 0 / 1 · 剩余 1", tag]
            )
            save("budget")
            for width in (941, 640, 390, 320):
                page.set_viewport_size({"width": width, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                if width == 390:
                    save("budget-mobile")
            state["trials"][-1]["result"] = "模拟恢复结算"
            state["trials"].append(dict(tag="last", stage="final", result="模拟终评"))
            refresh(state)
            expect(labels).to_have_text(["总计", "探索", "终评预留"])
            expect(page.locator("#budget")).to_be_visible()
            expect(amounts).to_have_text(
                ["已用 3 / 3 · 剩余 0", "已用 2 / 2 · 剩余 0", "已用 1 / 1 · 剩余 0"]
            )
        assert requests.count(url) == 1
        assert not errors, errors
        page.close()
    return dict(source="fixture", checks=["legacy totals, exploration, final reserve, pending and settled"])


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
            result["worksheet"] = exercise_worksheet(
                browser, url, publish, Path(folder) / "worksheet", images
            )
            result["budget"] = exercise_budget(browser, url, publish, images)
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
