"""Four versioned, deterministic projections of a single run."""

from __future__ import annotations

import html
from functools import partial
from .common import dumps, digest

NAMES = ("task_plan.md", "findings.md", "progress.md", "subExcel.md")
LABEL = dict(
    pending="待派工",
    reserved="待启动",
    running="执行中",
    blocked="受阻",
    correcting="修正中",
    submitted="待复验",
    passed="已通过",
    failed="未通过",
    superseded="已改派",
    selected="已采用",
    rejected="未采用",
    paused="已暂停",
    stopped="已停止",
)


def text(value, *, legacy_cr=False):
    if isinstance(value, (list, tuple)):
        return "、".join(text(item, legacy_cr=legacy_cr) for item in value) or "—"
    if value is None or value == "":
        return "—"
    value = html.escape(str(value), quote=False).replace("\r\n", "\n")
    value = value.replace("\r", "" if legacy_cr else "\n").replace("\n", " / ")
    for mark in "\\|[]*_" + chr(96):
        value = value.replace(mark, "\\" + mark)
    return value


def plan_hash(plan):
    return digest(dumps(plan))


def project(s, *, legacy_cr=False):
    return _project(s, partial(text, legacy_cr=True) if legacy_cr else text)


def _project(s, text):
    def line(*values):
        return "| " + " | ".join(map(text, values)) + " |"

    def table(values):
        return [line(*values), "|" + "---|" * len(values)]

    p = s["plan"]
    header = [
        f"> SWARM_IT · {text(s['id'])} · {text(p['version'])} · #{s['seq']} · {s['updated_at']}",
        "> 从本任务的事务记录生成。用 swarm.py 更新，手工修改会触发冲突保护。",
        "",
    ]
    a = [
        "# 任务计划",
        "",
        *header,
        "## 初始目标",
        "",
        text(s["original"]["goal"]),
        "",
        "## 当前范围",
        "",
        text(p["goal"]),
        "",
        f"方案指纹 {plan_hash(p)} · 容量 {s['capacity'] or '待核实'} · 阶段 {text(s['phase'])}",
        "",
        f"规划方法 {text(p['planner'])}",
        "",
        *(f"- {text(item)}" for item in p.get("clarifications", [])),
        "",
        f"确认依据 {text(s.get('confirmation'))}",
        "",
        *table(["需求", "内容", "验收标准", "最终复验"]),
    ]
    for req in p["requirements"]:
        a.append(line(req["id"], req["text"], req["acceptance"], s["acceptance"].get(req["id"])))
    a += ["", *table(["任务", "内容", "需求", "依赖", "分工（轮次 / 代理）", "验收", "采用"])]
    for task in p["tasks"]:
        assigned = [
            r["key"] + " / " + (r["agent"] or "待登记")
            for r in s["rows"]
            if r["version"] == p["version"] and r["task"] == task["id"] and r["status"] != "superseded"
        ]
        a.append(
            line(
                task["id"],
                task["title"],
                task["requirements"],
                task["depends"],
                assigned,
                task["acceptance"],
                s["selected"].get(task["id"]),
            )
        )
    if any(task.get("peers") for task in p["tasks"]):
        a += ["", "## 已确认图中的横向协作范围" if s["confirmed"] else "## 待确认横向协作范围", ""]
        for task in p["tasks"]:
            if task.get("peers"):
                a.append("- " + text(task["id"]) + " ↔ " + text(task["peers"]))
    a += ["", "## 版本记录", ""]
    for item in s["versions"]:
        a.append(f"- {text(item['version'])} · {item['hash']} · {text(item['reason'])}")
    b = [
        "# 依据与发现",
        "",
        *header,
        "## 工具选择",
        "",
        *table(["任务", "方案", "工具", "选择依据", "检查点"]),
    ]
    for t in p["tasks"]:
        for v in t["variants"]:
            b.append(line(t["id"], v["id"], v["tool"], v["reason"], v["checks"]))
    b += ["", "## 观察、限制与待验证事项", ""]
    for f in s["findings"]:
        b.append(f"- {f['at']} · {text(f['kind'])} · {text(f['message'])}")
    b += ["", "## 决策与验收依据", ""]
    for ev in s["events"]:
        if ev["kind"] in {
            "review",
            "select",
            "integration",
            "rework",
            "confirm",
            "merge",
            "deliver",
            "audit",
        }:
            b.append(f"- {ev['at']} · {text(ev['key'])} · {text(ev['message'])}")
    c = [
        "# 进展与恢复",
        "",
        *header,
        "## 当前检查点",
        "",
        f"阶段 {text(s['phase'])} · 暂停原因 {text(s.get('pause_reason'))}",
        "",
        *table(["任务方案轮次", "状态", "当前工作", "下一步", "阻塞"]),
    ]
    for r in s["rows"]:
        if r["status"] not in ("rejected", "superseded"):
            c.append(line(r["key"], LABEL[r["status"]], r["current"], r["next"], r["blocker"]))
    c += ["", "## 事件历史", "", *table(["时间 (UTC)", "事件", "对象", "详情"])]
    for ev in s["events"]:
        c.append(line(ev["at"], ev["kind"], ev["key"], ev["message"]))
    d = [
        "# 子代理分工与验收",
        "",
        *header,
        *table(
            [
                "任务",
                "方案",
                "轮次",
                "需求",
                "版本",
                "代理",
                "工具",
                "依赖",
                "目录",
                "状态",
                "检查点",
                "最近回报",
                "偏差",
                "指令 / 回执 / 复验",
                "产物与指纹",
                "证据",
                "评审结论",
                "采用理由",
                "合并来源",
                "接替轮次",
                "原稿来源",
            ]
        ),
    ]
    for r in s["rows"]:
        changes = [
            (x["id"] + " · " if x.get("id") else "")
            + " / ".join((x["instruction"], x["ack"] or "未回执", x["retest"] or "未复验"))
            for x in r["corrections"]
        ]
        items = [f"{f['path']} ({f['size']} B) {f['sha256']}" for f in r["artifacts"]]
        d.append(
            line(
                r["task"],
                r["variant"],
                r["round"],
                r["requirements"],
                r["version"],
                r["agent"],
                r["tool"],
                r["depends"],
                r["directory"],
                LABEL[r["status"]],
                (f"{r['done']}/{r['total']} " if r["total"] else "") + r["current"],
                r["reported_at"],
                r["blocker"],
                changes,
                items,
                r["evidence"],
                r["review"],
                r.get("selection_reason"),
                r["sources"],
                r.get("replaces"),
                r.get("previous_sources"),
            )
        )
    if s.get("messages"):
        d += [
            "",
            "## 交接与回执",
            "",
            *table(
                [
                    "编号",
                    "版本",
                    "发送时间",
                    "来源",
                    "接收",
                    "类型",
                    "内容",
                    "答复 / 替换",
                    "交接指纹",
                    "状态",
                    "签收或拒收",
                    "回执时间",
                    "纠偏",
                    "处置",
                    "处置时间",
                ]
            ),
        ]
        for m in s["messages"]:
            d.append(
                line(
                    m["id"],
                    m["version"],
                    m["at"],
                    m["sender"] + (" 代交 " + m["source"] if m["source"] else ""),
                    m["recipient"],
                    m["kind"],
                    m["text"],
                    m.get("reply_to") or m.get("replaces"),
                    [f["path"] + " " + f["sha256"] for f in m["files"]],
                    m["status"],
                    m["ack"],
                    m["ack_at"],
                    m.get("correction"),
                    m["resolution"],
                    m["resolved_at"],
                )
            )
    return {
        filename: "\n".join(lines).rstrip() + "\n"
        for filename, lines in zip(NAMES, (a, b, c, d), strict=True)
    }
