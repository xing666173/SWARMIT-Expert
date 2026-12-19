"""Standalone printable plan for review. Confirmation is a separate host event."""

from __future__ import annotations

from html import escape
from unicodedata import east_asian_width

from .model import task_levels
from .records import plan_hash


_CSS = """
*{box-sizing:border-box}body{margin:0;background:#f3f7f9;color:#1a3649;
font:16px/1.6 "Segoe UI",system-ui,sans-serif;overflow-wrap:anywhere}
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
.req+.req{border-top:1px solid #d8e0e0}.req span:before{content:"Acceptance · ";color:#526b77}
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


def _count(n, noun):
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _short(value, limit):
    """Budget half-em units, including the ellipsis and broad Latin capitals."""
    text = " ".join(str(value).split())
    remaining = limit
    cut = 0
    for i, char in enumerate(text):
        if char in " ijlt":
            remaining -= 0.8
        elif east_asian_width(char) in "WFA" or char.isupper() or char in "mw":
            remaining -= 2
        else:
            remaining -= 1.25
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
        'aria-label="Dependencies. Arrows point downstream. Tasks on the same level can run in parallel.">'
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
            f'<text y="23" fill="#09685d" font-size="14">{_short(task, 8 if narrow else 13)} · {_count(n, "variant")}</text>'
            f'<text y="47" fill="#143344" font-weight="bold" font-size="15">'
            f"{_short(title, 16 if narrow else 21)}</text></g>"
        )
    return "".join(parts) + "</svg>", display_width if style == "wide" else 0


def _card(task):
    variants = task["variants"]
    reqs = ", ".join(map(_e, task["requirements"]))
    deps = ", ".join(map(_e, task.get("depends", ()))) or "None"
    layout = ' class="many"' if len(variants) >= 3 else ""
    parts = [
        f'<article{layout}><h3><span class="code">{_e(task["id"])}</span>{_e(task["title"])}</h3>',
        f'<p class="muted">Requirements · {reqs} / Dependencies · {deps}</p>',
        f"<p><b>Acceptance</b> · {_e(task['acceptance'])}</p>",
    ]
    if task.get("peers"):
        parts.append("<p><b>Peers</b> · " + ", ".join(map(_e, task["peers"])) + "</p>")
    if len(variants) > 1:
        parts.append(
            '<div class="alt">Parallel variants · Submit independently. Apply the same criteria to select a winner or review a merge.</div>'
        )
    parts.append('<div class="routes">')
    for item in variants:
        checks = " → ".join(map(_e, item.get("checks", ()))) or "Track progress by stage"
        parts.append(
            f'<div class="route"><h4>{_e(task["id"])}-{_e(item["id"])} · {_e(item["tool"])}</h4>'
            f"<p>{_e(item['reason'])}</p><p><small>Checkpoints · {checks}</small></p></div>"
        )
    return "".join(parts) + "</div></article>"


def render(plan: dict, *, confirmed: bool = False) -> str:
    """Only the caller's trusted run state may supply confirmation."""
    levels = task_levels(plan["tasks"])
    tasks = {task["id"]: task for task in plan["tasks"]}
    version = _e(plan["version"])
    notice = (
        f"The user confirmed {version}. Before dispatch, check persistent mode, records, hooks and available slots."
        if confirmed is True
        else f"Review the goal, assignments, tools and acceptance criteria for {version}. "
        "Dispatch requires explicit user confirmation."
    )
    if not confirmed and not plan.get("clarifications"):
        notice = "No clarifications recorded for this version. " + notice
    count = sum(len(task["variants"]) for task in tasks.values())
    graph, wide = _overview(tasks, levels)
    pan_css = f"@media screen{{@container (width < {wide}px){{.pan{{display:block}}}}}}" if wide else ""
    parts = [
        '<!doctype html><html lang="en-GB"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>SWARM_IT · Task plan · {version}</title><style>{_CSS}{pan_css}</style></head><body><main>",
        '<header><div class="stamp"><span>SWARM_IT / Task plan</span>'
        f'<span class="version">Version {version}</span></div><h1>{_e(plan["goal"])}</h1>',
        f'<p class="meta"><span>{_count(len(plan["requirements"]), "requirement")} · {_count(len(tasks), "task")} · {_count(count, "variant")}'
        f"</span><span>Planning method · {_e(plan['planner'])}</span></p></header>",
        f"<aside>{notice}</aside>",
    ]
    if plan.get("clarifications"):
        parts.append("<h2>Clarifications</h2><section><ul>")
        parts.extend(f"<li>{_e(s)}</li>" for s in plan["clarifications"])
        parts.append("</ul></section>")
    parts.append("<h2>Requirements and acceptance criteria</h2><section>")
    for req in plan["requirements"]:
        parts.append(
            f'<div class="req"><b>{_e(req["id"])}</b><div>{_e(req["text"])}</div>'
            f"<span>{_e(req['acceptance'])}</span></div>"
        )
    navigation = (
        ' role="region" aria-label="Horizontally scrollable dependency diagram" tabindex="0"'
        if wide
        else ""
    )
    hint = (
        '<span class="pan">Scroll sideways or focus the diagram and use the left and right arrow keys.</span>'
        if wide
        else ""
    )
    parts.extend(
        [
            f'</section><h2>Dependencies</h2><figure>{hint}<div class="scroll"{navigation}>',
            graph,
            "</div><figcaption>Arrows point downstream. Tasks on the same level can run in parallel. Start each task as soon as its dependencies are met and a slot is free."
            "</figcaption></figure><h2>Assignments and variants</h2>",
        ]
    )
    for i, level in enumerate(levels, 1):
        parts.append(f'<div class="stage">Level {i} · {_count(len(level), "task")}</div><div class="grid">')
        parts.extend(_card(tasks[key]) for key in level)
        parts.append("</div>")
    parts.append(
        f"<footer>SWARM_IT · {version} · Release one verified version per task. "
        "If the agreed plan changes, update this diagram and get confirmation again."
        f"<br><small>Plan SHA-256 · <code>{plan_hash(plan)}</code></small></footer></main></body></html>"
    )
    return "".join(parts)
