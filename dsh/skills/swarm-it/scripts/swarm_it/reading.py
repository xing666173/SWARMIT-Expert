"""Read only assigned Markdown passages under the run's projection lock."""

from __future__ import annotations

from collections import Counter

from . import contacts, exchange, model
from .common import digest, dumps, now, require, safe
from .records import LABEL, NAMES, text
from .guidance import choose

PLAN, NOTES, LOG, SHEET = NAMES


def enable(s):
    # Historical generations remain byte-for-byte readable.
    s["workflow"] = 2
    for row in model.current(s):
        row["acceptance"] = model.task_for(s, row["task"])["acceptance"]


def invalidate(s, actor=None):
    if s.get("workflow") != 2:
        return
    for row in model.current(s):
        if (
            row.get("subject")
            and row.get("readback")
            and row["status"] in model.LIVE
            and (actor is None or actor == row["subject"])
        ):
            row["read_epoch"] = row.get("read_epoch", 0) + 1


def _epoch(s, row):
    return [
        row.get("read_epoch", 0),
        s.get("public_epoch", 0),
        len(row["corrections"]),
        row.get("share_epoch", 0),
        [m["id"] for m in exchange.messages(s) if m["recipient"] == row["key"]],
    ]


def worker_plan(s, row):
    """Only describe this assignment. The host fingerprint remains for the full plan."""
    plan = s["plan"]
    if s.get("workflow") != 2:
        return plan
    task = model.task_for(s, row["task"])
    variants = [v for v in task["variants"] if v["id"] == row["variant"]]
    return dict(
        version=plan["version"],
        goal=plan["goal"],
        requirements=[r for r in plan["requirements"] if r["id"] in row["requirements"]],
        tasks=[dict(task, variants=variants)],
    )


def _complete(r, row):
    if not isinstance(r, dict) or not r or not r.get("at") or type(r.get("seq")) is not int:
        return False
    if r.get("actor") != row["agent"] or r.get("key") != row["key"] or r.get("version") != row["version"]:
        return False
    if r.get("files") != list(NAMES) or not isinstance(r.get("epoch"), list) or len(r["epoch"]) != 5:
        return False
    marks = r.get("marks")
    ranges = r.get("ranges")
    return (
        isinstance(marks, dict)
        and isinstance(ranges, dict)
        and all(
            isinstance(marks.get(name), str)
            and len(marks[name]) == 64
            and isinstance(ranges.get(name), list)
            and ranges[name]
            and all(type(n) is int and n > 0 for n in ranges[name])
            for name in NAMES
        )
    )


def stale(s, row):
    if s.get("workflow") != 2 or row.get("local") or row["status"] == "reserved":
        return False
    r = row.get("readback") or {}
    return not _complete(r, row) or r["epoch"] != _epoch(s, row)


def require_read(s, row):
    require(not stale(s, row), "缺少本轮有效四文件正文回读，请本人执行 read " + row["key"] + " --delta")


def _parts(s):
    """Return exact text and allowed audience for each projected line. Never parse user delimiters."""
    items = {name: [] for name in NAMES}

    def add(file, target, label, value):
        items[file].append((target, f"- {label} · {text(value)}"))

    plan = s["plan"]
    current = model.current(s)
    add(PLAN, None, "任务与版本", [s["id"], plan["version"], plan["goal"]])
    if "budget" in plan:
        add(PLAN, None, "评估限额仅限主代理使用", plan["budget"]["limit"])
        if "final_reserve" in plan["budget"]:
            add(PLAN, None, "终评预留", plan["budget"]["final_reserve"])
    for entry in plan["requirements"]:
        add(
            PLAN,
            tuple(r["key"] for r in current if entry["id"] in r["requirements"]),
            "需求与验收 " + entry["id"],
            [entry["text"], entry["acceptance"]],
        )
    public = [
        q["message"] for q in s["findings"] if q["kind"] == "public" and q.get("version") == plan["version"]
    ]
    add(NOTES, None, "公共发现", public or "暂无公开条目")
    counts = Counter(LABEL[r["status"]] for r in current)
    add(LOG, None, "全局进度", [s["phase"], *(f"{k} {v}" for k, v in sorted(counts.items()))])
    network = contacts.directories(s)
    for row in current:
        k = row["key"]
        own = (k,)
        peers = network.get(k, [])
        add(SHEET, own, k + " 分工", [row["title"], row["reason"], row["tool"]])
        add(
            SHEET,
            own,
            k + " 边界与验收",
            [row["depends"], row["inputs"], row["checks"], row.get("acceptance")],
        )
        add(
            SHEET,
            own,
            k + " 当前工作",
            [row["current"], row.get("completed"), row["next"], row["blocker"], row.get("help")],
        )
        if row.get("subject"):
            add(
                SHEET,
                own,
                k + " 可联系",
                [f"{p['key']} {p['title']} {p['status']}" for p in peers] or "暂无",
            )
            for sender, facts in row.get("received_notes", {}).items():
                add(NOTES, own, k + " 相关同伴 " + sender, facts)
        for c in row["corrections"]:
            if not c.get("retest"):
                add(LOG, own, k + " 纠偏", [c.get("id"), c["instruction"], c.get("ack")])
        incoming = [m["id"] for m in exchange.messages(s) if m["recipient"] == k and exchange.unresolved(m)]
        if incoming:
            add(LOG, own, k + " 请用 inbox 核对", incoming)
    return items


def append_sections(s, docs):
    for filename, parts in _parts(s).items():
        docs[filename] += "\n## 按分工授权的工作摘要\n\n" + "".join(line + "\n" for _, line in parts)


def read(s, home, actor, row, *, delta, profile=None):
    """The caller authenticates the native actor and owns Store.edit's write lock."""
    require(s.get("workflow") == 2, "旧任务无分区正文，请保持原入口并在新任务启用")
    require(row["subject"] == actor and actor and not row.get("local"), "须由本轮原生子代理本人回读")
    require(s["phase"] == "active" and row["status"] in exchange.WORKING, "当前未在执行")
    old = row.get("readback") or {}
    epoch = _epoch(s, row)
    full = not delta or not _complete(old, row) or old["epoch"][0] != epoch[0]
    ranges, marks, output = {}, {}, {}
    for filename, parts in _parts(s).items():
        # Check the exact suffix by position. Never match marker-like text from a worker.
        raw = safe(home, filename).read_bytes().decode("utf8")
        lines = raw.removesuffix("\n").split("\n")
        first = len(lines) - len(parts)
        require(
            first > 0 and lines[first:] == [line for _, line in parts],
            "回读正文已变更，请由主代理检查 " + filename,
        )
        selected = [
            first + i for i, (allowed, _) in enumerate(parts) if allowed is None or row["key"] in allowed
        ]
        body = "\n".join(lines[i] for i in selected)
        require(body, "缺少授权正文 " + filename)
        ranges[filename] = [i + 1 for i in selected]
        marks[filename] = digest(body)
        if full or old.get("marks", {}).get(filename) != marks[filename]:
            output[filename] = body
    changed = bool(output or stale(s, row))
    if changed:
        ack = dict(
            actor=row["agent"],
            key=row["key"],
            version=row["version"],
            seq=s["seq"],
            at=now(),
            ranges=ranges,
            files=list(NAMES),
            marks=marks,
            epoch=epoch,
        )
        row["readback"] = ack
        row.setdefault("reads", []).append({k: v for k, v in ack.items() if k not in {"marks", "epoch"}})
        model.event(s, "read", f"{row['agent']} · {row['version']} · #{s['seq']} · " + dumps(ranges), row)
    return dict(
        run=s["id"],
        key=row["key"],
        version=row["version"],
        read_seq=s["seq"],
        changed=changed,
        documents=output,
        **(
            choose(
                profile,
                "worker",
                metered="budget" in s["plan"],
                competition=len(model.task_for(s, row["task"])["variants"]) > 1,
            )
            if full
            else {}
        ),
        **({"ranges": ranges} if changed else {}),
    )
