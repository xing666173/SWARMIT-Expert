"""Standalone printable plan for review. Confirmation is a separate host event."""

from __future__ import annotations

from html import escape
from unicodedata import east_asian_width

from .model import task_levels
from .records import budget_rules, plan_hash


_CSS = """
*{box-sizing:border-box}body{margin:0;background:#f3f7f9;color:#1a3649;
font:16px/1.6 "Segoe UI","PingFang SC","Microsoft YaHei UI",system-ui,sans-serif;overflow-wrap:anywhere}
main{width:min(1120px,94%);margin:28px auto}header{background:#143344;color:white;
padding:30px 34px;border-radius:16px;border-top:6px solid #38bfa6}
header p{color:#d8e8ed;margin:0}h1,h2,h3,h4{line-height:1.35;margin:0}
h1{font-size:clamp(23px,2.6vw,31px);margin:16px 0 10px;text-wrap:balance}h2{font-size:22px;margin:30px 0 12px}
h3{font-size:19px;margin:0 0 10px}h4{font-size:16px}b{color:#086a61}
.stamp,.meta{display:flex;align-items:baseline;flex-wrap:wrap;gap:6px 20px}
.stamp{letter-spacing:.08em;color:#9be9dc;font-weight:700}.version{color:#ffe09d;letter-spacing:normal}
.meta span:first-child{font-weight:600;color:white}.meta span:last-child{font-size:15px}
aside{padding:14px 20px;background:#fff4d9;border-left:4px solid #ca8222;margin:12px 0}
section,article,figure{margin:0;background:white;border:1px solid #d8e0e0;border-radius:14px}
section,article{padding:18px 22px}ul{margin:5px 0 0;padding-left:22px}
p{margin:7px 0}small,figcaption,.muted{color:#4a656e;font-size:14px}
.req{display:grid;grid-template-columns:minmax(3em,12%) 1fr 1fr;gap:14px;padding:10px 0}
.req+.req{border-top:1px solid #d8e0e0}.req span:before{content:"验收 · ";color:#526b77}
figure{padding:14px;container-type:inline-size}.scroll{overflow:auto;overscroll-behavior-inline:contain}
.scroll:focus-visible{outline:2px solid #087d70;outline-offset:2px}
svg{display:block;margin:auto;max-width:none}svg.compact{max-width:100%}
svg .edge:hover{stroke-width:3}svg:has(.edge:hover) .edge:not(:hover){opacity:.22}
.pan{display:none;font-weight:600;color:#086a61;text-align:center;font-size:14px;text-wrap:balance}
figcaption{text-align:center;padding-top:6px;text-wrap:balance}.stage{display:flex;align-items:center;gap:16px;
color:#0a655b;font-weight:bold;margin:22px 0 10px}.stage:after{content:"";flex:1;height:1px;background:#b6cbc8}
.grid,.routes{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(395px,100%),1fr))}
.routes{grid-template-columns:repeat(auto-fit,minmax(min(205px,100%),1fr));margin-top:12px;gap:10px}
.many,.many+article:last-child{grid-column:1/-1}
.route{background:#f0f6f5;padding:14px;border-top:3px solid #30887c;border-radius:6px}
.route p{font-size:15px}.route p:last-child{margin-bottom:0}.code{font-weight:700;color:#0a645c;margin-right:8px}
.alt{font-size:14px;font-weight:700;color:#8d4b11}footer{margin:26px 0 40px;padding-top:14px;
border-top:1px solid #b6cbc8;color:#506972}
@media(max-width:640px){.req{grid-template-columns:1fr;gap:4px}header,article,section{padding:16px}
figure{padding:10px 4px}.stamp{font-size:14px;letter-spacing:.03em}.meta{font-size:15px;gap:8px}
.stamp{gap:4px 12px}main{margin-top:12px}figcaption{padding-inline:10px}}
@media print{@page{margin:13mm}body{background:white;font-size:11pt}main{width:100%;margin:0}
header{background:white;color:#162d37;padding:10px 0}.stamp,.version,header p,.meta span:first-child{color:#163d45}
.pan{display:none}figure{break-inside:avoid}
article,.route,.req,.stage,h2{break-inside:avoid}.stage,h2{break-after:avoid}.scroll{overflow:visible}
svg{max-width:100%;max-height:225mm}.grid{display:block}article{margin-bottom:8px;padding:10px 12px}
.stage,h2{margin:12px 0 6px}.route{padding:8px}.route p,.muted,small{font-size:10pt}
p{margin:4px 0}.routes{margin-top:7px}footer{margin-top:12px;padding-top:6px}}
"""


def _e(value):
    return escape(str(value), quote=True)


def _short(value, limit):
    """Budget half-em units, including the ellipsis and broad Latin capitals."""
    text = " ".join(str(value).split())
    remaining = limit
    cut = 0
    for i, char in enumerate(text):
        remaining -= 2 if east_asian_width(char) in "WFA" or char.isupper() else 1.25
        if remaining < 0:
            return _e(text[:cut] + "…")
        if remaining >= 2:
            cut = i + 1
    return _e(text)


def _overview(tasks, levels):
    """Reserve a distinct side lane and two bends for each cross-rank edge."""
    columns = max(map(len, levels))
    rank = {key: i for i, level in enumerate(levels) for key in level}
    links = [
        (parent, child)
        for child in rank
        for parent in tasks[child].get("depends", ())
        if rank[child] > rank[parent] + 1
    ]
    narrow = columns <= 2
    stride, box = (156, 142) if narrow else (206, 184)
    area = stride * columns
    width = area + 8 + 12 * len(links)
    leaving, entering = [0] * len(levels), [0] * len(levels)
    bends = {}
    for i, (parent, child) in enumerate(links):
        start, end = rank[parent], rank[child] - 1
        bends[parent, child] = (area + 8 + 12 * i, leaving[start], entering[end])
        leaving[start] += 1
        entering[end] += 1
    top = [10]
    for first, last in zip(leaving[:-1], entering[:-1], strict=True):
        top.append(top[-1] + 108 + max(0, first + last - 1) * 10)
    height = top[-1] + 76
    positions = {
        task: (area // 2 + 4 + (2 * col - len(level) + 1) * (stride // 2), top[row])
        for row, level in enumerate(levels)
        for col, task in enumerate(level)
    }
    incoming = {}
    outgoing = {task: [] for task in tasks}
    for task in sorted(positions, key=positions.get):
        incoming[task] = sorted(
            tasks[task].get("depends", ()),
            key=lambda p: (positions[task][1] - positions[p][1], positions[p][0]),
        )
        for parent in incoming[task]:
            outgoing[parent].append(task)

    def ports(neighbors):
        return {
            (key, target): round((i - (len(values) - 1) / 2) * min(60, (box - 28) / len(values)))
            for key, values in neighbors.items()
            for i, target in enumerate(values)
        }

    ins, outs = ports(incoming), ports(outgoing)
    style = "compact" if width <= 336 else "wide"
    display_width = round(width * 1.15) if narrow else width
    parts = [
        f'<svg class="{style}" viewBox="0 0 {width} {height}" width="{display_width}" role="img" '
        'aria-label="任务依赖图，箭头指向下游，同层可并行">'
        '<defs><marker id="tip" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto">'
        '<path d="M0 0 L6 3 L0 6Z" fill="#3f7c7a"/></marker></defs>'
    ]
    for task, (center, y) in positions.items():
        for parent in incoming[task]:
            px, py = positions[parent]
            x = center + ins[task, parent]
            px += outs[parent, task]
            if (parent, task) in bends:
                lane, leave, enter = bends[parent, task]
                path = (
                    f"M{px} {py + 64} V{py + 78 + leave * 10} H{lane} V{y - 17 - enter * 10} H{x} V{y - 2}"
                )
            else:
                path = f"M{px} {py + 64} C{px} {py + 86} {x} {y - 22} {x} {y - 2}"
            # A narrow white underlay separates a crossing from a junction.
            parts.append(
                f'<path d="{path}" fill="none" stroke="#fff" stroke-width="5" pointer-events="none"/>'
                f'<path class="edge" data-from="{_e(parent)}" data-to="{_e(task)}" d="{path}" '
                'fill="none" stroke="#3f7c7a" stroke-width="1.7" marker-end="url(#tip)">'
                f"<title>{_e(parent)} → {_e(task)}</title></path>"
            )
    for task, (x, y) in positions.items():
        n = len(tasks[task]["variants"])
        title = tasks[task]["title"]
        parts.append(
            f'<g data-id="{_e(task)}" transform="translate({x} {y})" text-anchor="middle">'
            f"<title>{_e(task)} · {_e(title)}</title>"
            f'<rect x="{-box // 2}" width="{box}" height="64" rx="10" fill="#edf7f4" stroke="#75aea3"/>'
            f'<text y="23" fill="#09685d" font-size="14">{_short(task, 10 if narrow else 15)} · {n} 案</text>'
            f'<text y="47" fill="#143344" font-weight="bold" font-size="15">'
            f"{_short(title, 16 if narrow else 21)}</text></g>"
        )
    return "".join(parts) + "</svg>", display_width if style == "wide" else 0


def _card(task):
    variants = task["variants"]
    reqs = "、".join(map(_e, task["requirements"]))
    deps = "、".join(map(_e, task.get("depends", ()))) or "无"
    layout = ' class="many"' if len(variants) >= 3 else ""
    parts = [
        f'<article{layout}><h3><span class="code">{_e(task["id"])}</span>{_e(task["title"])}</h3>',
        f'<p class="muted">关联需求　{reqs}　／　依赖　{deps}</p>',
        f"<p><b>任务验收</b>　{_e(task['acceptance'])}</p>",
    ]
    if task.get("peers"):
        parts.append("<p><b>横向协作</b>　" + "、".join(map(_e, task["peers"])) + "</p>")
    if len(variants) > 1:
        parts.append('<div class="alt">同题并行 · 独立交稿，按同一标准择优或合并复验</div>')
    parts.append('<div class="routes">')
    for item in variants:
        checks = " → ".join(map(_e, item.get("checks", ()))) or "按实际阶段记录"
        parts.append(
            f'<div class="route"><h4>{_e(task["id"])}-{_e(item["id"])} · {_e(item["tool"])}</h4>'
            f"<p>{_e(item['reason'])}</p><p><small>检查点　{checks}</small></p></div>"
        )
    return "".join(parts) + "</div></article>"


def render(plan: dict, *, confirmed: bool = False) -> str:
    """Only the caller's trusted run state may supply confirmation."""
    levels = task_levels(plan["tasks"])
    tasks = {task["id"]: task for task in plan["tasks"]}
    version = _e(plan["version"])
    notice = (
        f"用户已确认 {version}。派工前仍需核对持久模式、记录、hooks 和可用名额。"
        if confirmed is True
        else f"请核对 {version} 的目标、分工、工具和验收标准。仅以用户明确确认的版本为准，生成此图不会授权派工。"
    )
    if not confirmed and not plan.get("clarifications"):
        notice = "本版无补充澄清记录。" + notice
    count = sum(len(task["variants"]) for task in tasks.values())
    graph, wide = _overview(tasks, levels)
    pan_css = f"@media screen{{@container (width < {wide}px){{.pan{{display:block}}}}}}" if wide else ""
    parts = [
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>SWARM_IT · 任务架构图 · {version}</title><style>{_CSS}{pan_css}</style></head><body><main>",
        '<header><div class="stamp"><span>SWARM_IT　/　任务架构图</span>'
        f'<span class="version">方案版本 {version}</span></div><h1>{_e(plan["goal"])}</h1>',
        f'<p class="meta"><span>{len(plan["requirements"])} 项需求　·　{len(tasks)} 项任务　·　{count} 条路线'
        f"</span><span>规划方法　{_e(plan['planner'])}</span></p></header>",
        f"<aside>{notice}</aside>",
    ]
    if budget := plan.get("budget"):
        submission, evaluation = budget_rules()
        if "final_reserve" in budget:
            final = budget["final_reserve"]
            evaluation += f" 探索 {budget['limit'] - final} 次，终评预留 {final} 次。两阶段分别计数，终评只使用选定版。"
        parts.append(
            f"<h2>评估预算 · 总限额 {_e(budget['limit'])} 次</h2><section>"
            f"<p><b>评估入口</b>　<code>{_e(budget['evaluator'])}</code></p>"
            f"<p>{_e(submission)}</p><p>{_e(evaluation)}</p></section>"
        )
    if plan.get("clarifications"):
        parts.append("<h2>澄清结果</h2><section><ul>")
        parts.extend(f"<li>{_e(s)}</li>" for s in plan["clarifications"])
        parts.append("</ul></section>")
    parts.append("<h2>需求与验收</h2><section>")
    for req in plan["requirements"]:
        parts.append(
            f'<div class="req"><b>{_e(req["id"])}</b><div>{_e(req["text"])}</div>'
            f"<span>{_e(req['acceptance'])}</span></div>"
        )
    navigation = ' role="region" aria-label="可横向浏览的依赖图" tabindex="0"' if wide else ""
    hint = '<span class="pan">可横向滑动，或聚焦图后按左右方向键。</span>' if wide else ""
    parts.extend(
        [
            f'</section><h2>依赖关系</h2><figure>{hint}<div class="scroll"{navigation}>',
            graph,
            "</div><figcaption>箭头指向下游。同层任务可并行，依赖满足且有空位即可补派，无需等待整层完成。"
            "</figcaption></figure><h2>分工与方案</h2>",
        ]
    )
    for i, level in enumerate(levels, 1):
        parts.append(f'<div class="stage">第 {i} 层　·　{len(level)} 项任务</div><div class="grid">')
        parts.extend(_card(tasks[key]) for key in level)
        parts.append("</div>")
    parts.append(
        f"<footer>SWARM_IT · {version}　每项任务仅发布一个复验通过的版本。"
        "若确认内容发生变化，更新任务图并再次确认。"
        f"<br><small>方案 SHA-256　<code>{plan_hash(plan)}</code></small></footer></main></body></html>"
    )
    return "".join(parts)
