"""Chromium and real HTTP. Synthetic by default, --replay PROJECT --run NAME reads a DSH run."""

from __future__ import annotations

import argparse
import copy
import json
import os
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bootstrap
from browser_board import chromium, expect, fixture_page, sample, service, sync_playwright

import swarm_it
from swarm_it import board, dsh, runtime
from swarm_it.common import safe
from swarm_it.store import Store, dsh_identity


def sqlite_projection(root):
    """Route synthetic native events through the real adapter and read-only projection."""
    state = sample()
    lead = dsh_identity("main")
    first = dsh_identity("alpha")
    state["rows"][0]["subject"] = first
    now = int(time.time() * 1000)
    env = dict(SWARM_IT_HOST="dsh", SWARM_IT_DSH_ROOT_ID="main", SWARM_IT_DSH_AGENT_ID="main")
    with patch.dict(os.environ, env), patch.dict(dsh._HOST, rootId="main", agentId="main"):
        store = Store(root)
        run = state["id"]
        store.create(state, lead)
        assert runtime.snapshot(store, run, online=True)["dsh"] is None
        sent = dict(kind="message", at=now, id="sent", peer="alpha", status="sent", body="private")
        usage = dict(kind="usage", at=now, id="turn", usage=dict(cached=500, input=850, output=21))
        dsh.events(root, run, [sent, usage, usage])
        with patch.dict(dsh._HOST, agentId="alpha"):
            received = dict(kind="message", at=now, id="recv", peer="main", status="received")
            dsh.events(root, run, [received, usage])
        public = runtime.snapshot(store, run, online=True)
        assert "dsh" not in runtime.snapshot(store, run)
        assert board.native_view(root, lead, state | {"id": "other-run"}) is None
        assert board.native_view(root, dsh_identity("other-session"), state) is None
        projection = public["dsh"]
        assert projection["message_counts"] == {"sent": 1, "received": 1}
        assert [e["status"] for e in projection["events"]] == ["sent", "received"]
        for item in projection["events"]:
            assert (item["agent"], item["target"]) == ("主代理", "P01-A-1")
            assert item["direction"] == "down"
        assert [u["role"] for u in projection["usage"]] == ["lead", "worker"]
        for item in projection["usage"]:
            assert (item["cached"], item["input"], item["output"], item["total"]) == (500, 350, 21, 871)
        raw = json.dumps(projection)
        assert all(token not in raw for token in ("private", lead[:16], first[:16]))


def exercise(browser, root, images):
    state = sample()
    state.update(host="dsh", seq=12)
    state["gates"].update(hooks="verified", persistent="user")
    lead, a, b, c = [dsh_identity(name) for name in ("main", "alpha", "beta", "audit")]
    for row, actor in zip(state["rows"][:3], (a, b, c), strict=True):
        row["subject"] = actor
    now = int(time.time() * 1000)
    events = [
        dict(kind="start", agent=lead[:16], at=now - 8000),
        dict(kind="start", agent=a[:16], at=now - 7000),
        dict(kind="message", agent=lead[:16], target=a[:16], at=now - 6000, status="sent"),
        dict(kind="tool_start", agent=a[:16], at=now - 4000, tool="read_file"),
        dict(kind="tool_end", agent=a[:16], at=now - 3000, tool="read_file", status="ok"),
        dict(kind="message", agent=a[:16], target=c[:16], at=now - 2000, status="sent", body="private"),
    ]
    counts = [
        dict(role="lead", agent=lead[:16], cached=1234, input=42, output=56, total=1332, at=now),
        dict(role="worker", agent=a[:16], cached=None, input=None, output=12, total=190, at=now),
        dict(role="worker", agent=b[:16], cached=0, input=112, output=23, total=135, at=now),
    ]
    source = dict(seq=6, events=events, usage=counts, message_counts=dict(sent=12, received=10))
    snapshot = Mock(return_value=source)
    with (
        service() as (url, publish),
        patch.object(swarm_it, "dsh", SimpleNamespace(snapshot=snapshot), create=True),
    ):

        def update():
            view = copy.deepcopy(state)
            view["dsh"] = board.native_view(root, lead, view)
            snapshot.assert_called_with(root, lead, run=state["id"])
            public = runtime.public_state(view)
            body = json.dumps(public)
            assert all(value not in body for value in ("private", lead[:16], a[:16], b[:16], c[:16]))
            publish(public, advance=False)

        update()
        page, errors, requests, save = fixture_page(browser, images)
        page.goto(url)
        feed = page.locator("#native-events")
        usage = page.locator("#native-usage")
        summary = page.locator("#native-counts")
        mode = page.locator("#native-filter")
        expect(page.locator("#host-name")).to_be_visible()
        expect(page.locator("#gates")).to_contain_text("事件插件")
        expect(summary).to_contain_text("消息事件 2 条")
        expect(summary).to_contain_text("累计发送 12 条、入箱 10 条")
        expect(feed).to_contain_text("P01-A-1 → P02-A-1")
        expect(feed).to_contain_text("横向")
        expect(feed).to_contain_text("下行")
        expect(page.locator("#net-title")).to_contain_text("账本协作关系")
        expect(feed).to_contain_text("主代理 → P01-A-1")
        expect(usage.locator(".usage")).to_have_count(3)
        expect(usage).to_contain_text("缓存输入1,234")
        expect(usage).to_contain_text("未缓存输入不可用")
        expect(usage).to_contain_text("缓存输入0")
        expect(page.locator("#exchange")).to_be_hidden()
        save("dsh-desktop")
        mode.select_option("message")
        mode.focus()
        events.append(dict(kind="message", agent=a[:16], target=c[:16], at=now, status="received"))
        source["message_counts"]["received"] += 1
        source["seq"] += 1
        update()
        expect(feed).to_contain_text("已入箱")
        expect(feed).not_to_contain_text("已读")
        expect(feed.locator("li")).to_have_count(3)
        expect(mode).to_be_focused()
        expect(page.locator("#snapshot")).to_contain_text("#12")
        expect(summary).to_contain_text("#7")
        expect(summary).to_contain_text("累计发送 12 条、入箱 11 条")
        expect(page.locator("#exchange")).to_be_hidden()
        events.append(dict(kind="message", agent=c[:16], target=lead[:16], at=now, status="sent"))
        source["message_counts"]["sent"] += 1
        source["seq"] += 1
        update()
        expect(feed).to_contain_text("上行")
        widths = [1440, 1180, 941, 940, 768, 641, 640, 390, 320]
        for width in widths:
            page.set_viewport_size({"width": width, "height": 960})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            assert feed.evaluate("node => node.scrollWidth <= node.clientWidth"), width
            if width == 390:
                save("dsh-mobile")
        page.set_viewport_size({"width": 1366, "height": 840})
        mode.select_option("tool")
        events.append(dict(kind="tool_end", agent="unknown", at=now, tool="<img src=x>", status="error"))
        source["seq"] += 1
        update()
        expect(feed).to_contain_text("<img src=x>")
        expect(feed.locator("img")).to_have_count(0)
        expect(feed).to_contain_text("未登记")
        expect(feed).to_contain_text("失败")
        snapshot.side_effect = OSError("transient")
        update()
        expect(summary).to_contain_text("暂未取得")
        expect(page.locator("#connection")).to_have_text("自动同步")
        expect(page.locator("#tasks")).to_be_visible()
        snapshot.side_effect = None
        update()
        expect(feed).to_be_visible()
        expect(mode).to_have_value("tool")
        assert not errors, errors
        assert requests.count(url) == 1 and all(item.startswith(url) for item in requests)
        page.close()
    return dict(source="synthetic DSH", chromium=True, widths=widths, same_ledger_seq=True, recovery=True)


def replay(browser, root, project, name, images):
    """Open a frozen copy of the two SQLite stores without executing archived code."""
    source = Store(project)
    target = Store(root)
    target.base.mkdir()
    for filename in ("control.sqlite3", "dsh.sqlite3"):
        path = safe(source.root, ".swarm-it/" + filename)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
            with closing(sqlite3.connect(target.base / filename)) as writer:
                reader.backup(writer)
    with patch.dict(os.environ, SWARM_IT_HOST="dsh"):
        state = runtime.snapshot(target, name, online=True)
    if state.get("host") != "dsh" or not state.get("dsh"):
        raise ValueError("任务无 DSH 原生数据")
    native = state["dsh"]
    events = native["events"]
    messages = [item for item in events if item["kind"] == "message"]
    with service() as (url, publish):
        publish(state, advance=False)
        page, errors, requests, _ = fixture_page(browser, images)
        page.set_viewport_size({"width": 1600, "height": 900})
        page.goto(url)
        panel = page.locator("#native")
        expect(panel).to_be_visible()
        expect(page.locator("#native-counts")).to_contain_text(f"消息事件 {len(messages)} 条")
        totals = native["message_counts"]
        expect(page.locator("#native-counts")).to_contain_text(
            f"累计发送 {totals['sent']} 条、入箱 {totals['received']} 条"
        )
        expect(page.locator("#native-usage .usage")).to_have_count(len(native["usage"]))
        expect(page.locator("#native-events li:not(.muted)")).to_have_count(len(events))
        if messages:
            page.locator("#native-filter").select_option("message")
            expect(page.locator("#native-events li")).to_have_count(len(messages))
        if images is not None:
            page.locator("#native-filter").blur()
            peers = page.locator("#native-events li").filter(has_text="横向")
            if peers.count():
                peers.first.evaluate("node => node.scrollIntoView({block:'center'})")
            page.evaluate("window.scrollTo(0, 0)")
            images["dashboard-1600x900.png"] = page.screenshot()
            images["dashboard-full.png"] = page.screenshot(full_page=True)
            images["replay-native-panel.png"] = panel.screenshot()
        assert not errors and all(item.startswith(url) for item in requests)
        page.close()
    return dict(
        source="DSH database replay",
        chromium=browser.version,
        phase=state["phase"],
        ledger_messages=len(state.get("messages", [])),
        events=Counter(item["kind"] for item in events),
        recent_messages=Counter(item["status"] for item in messages),
        messages=totals,
        usage=Counter(item["role"] for item in native["usage"]),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--run")
    args = parser.parse_args()
    if bool(args.replay) != bool(args.run):
        parser.error("--replay and --run must be used together")
    out = args.out
    images = {} if out else None
    with tempfile.TemporaryDirectory() as root, sync_playwright() as p:
        browser = chromium(p)
        try:
            if args.replay:
                report = replay(browser, Path(root), args.replay, args.run, images)
            else:
                sqlite_projection(Path(root))
                report = exercise(browser, Path(root), images)
        finally:
            browser.close()
    print(json.dumps(report))
    if out:
        bootstrap.save_evidence({out / name: data for name, data in images.items()})


if __name__ == "__main__":
    main()
