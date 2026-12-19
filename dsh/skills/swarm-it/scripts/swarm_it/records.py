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


def budget_rules():
    # participation imports model, which needs plan_hash while loading.
    from .participation import MINIMUM

    return (
        f"至少 {MINIMUM} 名不同原生子代理须按当前确认版本各自提交稿件。主代理可按需增派。",
        "逐份独立复验后，仅主代理可评估本版复验通过的稿件。评估前扣除 1 次额度，失败也计入已用次数。改版沿用剩余额度。",
    )


def project(s, *, legacy_cr=False):
    docs = _project(s, partial(text, legacy_cr=True) if legacy_cr else text)
    if s.get("workflow") == 2:
        from .reading import append_sections

        append_sections(s, docs)
    return docs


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
    ]
    budget = p.get("budget")
    if budget:
        trials = s.get("trials", [])
        used, limit = len(trials), budget["limit"]
        balance = f"总限额 {limit} 次 · 已用 {used} 次 · 剩余 {limit - used} 次"
        if "final_reserve" in budget:
            from .budget import balance as trial_balance

            parts = trial_balance(s)["budget"]
            for stage, label in (("explore", "探索"), ("final", "终评")):
                amounts = parts[stage]
                balance += f" · {label}已用 {amounts['used']}/{amounts['limit']}（余 {amounts['left']}）"
        a += [
            "## 评估预算",
            "",
            f"评估入口 {text(budget['evaluator'])}",
            "",
            balance,
            "",
            *budget_rules(),
            "",
            "## 需求与验收",
            "",
        ]
    a += table(["需求", "内容", "验收标准", "最终复验"])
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
    if budget:
        c += ["", "## 评估扣费记录", "", balance, ""]
        if trials:
            c += table(
                [
                    "编号",
                    "版本",
                    "任务方案轮次",
                    *(["阶段"] if "final_reserve" in budget else []),
                    "扣费时间 (UTC)",
                    "产物",
                    "SHA-256",
                    "结果",
                    "回填时间 (UTC)",
                ]
            )
            for trial in trials:
                c.append(
                    line(
                        trial["tag"],
                        trial["version"],
                        trial["key"],
                        *(
                            ["终评" if trial.get("stage") == "final" else "探索"]
                            if "final_reserve" in budget
                            else []
                        ),
                        trial["at"],
                        trial["path"],
                        trial["sha256"],
                        trial.get("result", "待回填"),
                        trial.get("settled_at"),
                    )
                )
        else:
            c.append("尚未扣费。")
    c += ["", "## 事件历史", "", *table(["时间 (UTC)", "事件", "对象", "详情"])]
    for ev in s["events"]:
        c.append(line(ev["at"], ev["kind"], ev["key"], ev["message"]))
    d = ["# 子代理分工与验收", "", *header]
    if s.get("workflow") == 2:
        d += _worksheet(s, table, line)
    else:
        d += _legacy_rows(s["rows"], table, line)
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


def _worksheet(s, table, line):
    """Full controller ledger. Workers receive only the separately scoped sections."""
    from .contacts import working
    from .reading import stale

    rows = s["rows"]
    if not rows:
        return ["尚未分工。"]

    roles = {"worker": "子代理本人", "main": "主代理"}
    work = table(
        [
            "任务方案轮次",
            "代理",
            "状态",
            "检查点",
            "当前工作",
            "已完成及说明",
            "下一步",
            "最近回报 (UTC)",
            "回报人",
        ]
    )
    issues = table(["任务方案轮次", "状态", "阻塞原因", "求助"])
    assignments = table(
        [
            "任务方案轮次",
            "版本",
            "具体分工",
            "需求范围",
            "依赖",
            "工具",
            "工作目录",
            "验收条件",
            "全部检查点",
        ]
    )
    reads = table(
        ["任务方案轮次", "读取人", "读取版本", "记录序号", "读取时间 (UTC)", "文件及行号", "待办"]
    )
    results = table(["任务方案轮次", "提交人", "产物与指纹", "证据", "独立复验", "采用理由"])
    sources = table(["任务方案轮次", "上游采用版", "合并来源", "接替轮次", "原稿来源"])
    corrections = table(
        ["任务方案轮次", "编号", "指令", "本人回执", "修正证据", "复验依据", "复验结论", "复验时间 (UTC)"]
    )
    history = table(["任务方案轮次", "时间 (UTC)", "当时状态", "记录"])
    for r in rows:
        key = r["key"]
        work.append(
            line(
                key,
                r["agent"],
                LABEL[r["status"]],
                f"{r['done']}/{r['total']}" if r["total"] else "按阶段",
                r["current"],
                r.get("completed"),
                r["next"],
                r["reported_at"],
                roles.get(r.get("submitted_by") or r.get("reported_by")),
            )
        )
        if r["blocker"] or r.get("help"):
            issues.append(line(key, LABEL[r["status"]], r["blocker"], r.get("help")))
        assignments.append(
            line(
                key,
                r["version"],
                [r["title"], r["reason"]],
                r["requirements"],
                r["depends"],
                r["tool"],
                r["directory"],
                r["acceptance"],
                [f"{i}. {v}" for i, v in enumerate(r["checks"], 1)],
            )
        )
        read = r.get("readback") or {}
        ranges = [
            name + " " + ",".join(map(str, read.get("ranges", {}).get(name, ())))
            for name in read.get("files", ())
        ]
        todo = None
        if working(r) and stale(s, r):
            todo = "需重读" if read else "待首次读取"
        reads.append(
            line(key, read.get("actor"), read.get("version"), read.get("seq"), read.get("at"), ranges, todo)
        )
        if r["artifacts"] or r["evidence"] or r["review"]:
            items = [f"{f['path']} ({f['size']} B) {f['sha256']}" for f in r["artifacts"]]
            results.append(
                line(
                    key,
                    roles.get(r.get("submitted_by")),
                    items,
                    r["evidence"],
                    r["review"],
                    r.get("selection_reason"),
                )
            )
        if r["inputs"] or r["sources"] or r.get("replaces") or r.get("previous_sources"):
            sources.append(
                line(
                    key,
                    [r["inputs"][d] for d in r["depends"] if d in r["inputs"]],
                    r["sources"],
                    r.get("replaces"),
                    r.get("previous_sources"),
                )
            )
        for change in r["corrections"]:
            corrections.append(
                line(
                    key,
                    change["id"],
                    change["instruction"],
                    change["ack"] or "未回执",
                    change.get("evidence"),
                    change["retest"],
                    {True: "通过", False: "未通过"}.get(change.get("passed"), "未复验"),
                    change.get("retested_at"),
                )
            )
        for entry in r["history"]:
            history.append(line(key, entry["at"], LABEL[entry["status"]], entry["message"]))

    sections = ["> 子代理用 report 和 submit 更新本人记录，主代理核验产物并记录结论。", ""]
    for title, content in (
        ("工作进展", work),
        ("阻塞与求助", issues),
        ("主代理分工与验收条件", assignments),
        ("最近一次主动读取", reads),
        ("产物、提交与独立复验", results),
        ("来源与接替", sources),
        ("纠偏与复验", corrections),
        ("各轮次历史", history),
    ):
        if len(content) > 2:
            sections.extend([f"## {title}", "", *content, ""])
    return sections[:-1]


def _legacy_rows(rows, table, line):
    """Keep committed generation hashes valid for runs created before workflow 2."""
    d = table(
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
    )
    for r in rows:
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
    return d
