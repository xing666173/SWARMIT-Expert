"""Read-only, version-scoped coordination projection. No clocks, I/O or host inferences."""

from __future__ import annotations

from collections import defaultdict

from . import contacts, model
from .contacts import working as _working
from .exchange import unresolved


def _relations(s, tasks, active_rows):
    """The plan describes possible collaboration. It does not establish a transfer."""
    routes = defaultdict(list)
    for key, row in active_rows.items():
        if not row.get("sources") and not row.get("previous_sources"):
            routes[row["task"]].append(key)
    enabled = {(a["key"], b["key"]): declared for a, b, declared in contacts.links(s, projected=True)}
    peers, competitions = [], []
    for tid, task in tasks.items():
        if len(routes[tid]) > 1:
            competitions.append(dict(task=tid, keys=routes[tid]))
        elif routes[tid]:
            for other in task.get("peers", ()):
                if tid >= other or len(routes[other]) != 1 or tid not in tasks[other].get("peers", ()):
                    continue
                left, right = routes[tid][0], routes[other][0]
                peers.append(dict(left=left, right=right, active=(left, right) in enabled))
    for (left, right), declared in enabled.items():
        if not declared:
            peers.append(dict(left=left, right=right, active=True, automatic=True))
    return peers, competitions


def _impact(tasks, producer):
    """List task IDs, not agents. Only an upstream dispute warrants dependency traversal."""
    children = defaultdict(list)
    for task in tasks.values():
        for parent in task.get("depends", ()):
            children[parent].append(task["id"])
    impacted = {producer}
    queue = [producer]
    while queue:
        for task in children[queue.pop()]:
            if task not in impacted:
                impacted.add(task)
                queue.append(task)
    return [tid for tid in tasks if tid in impacted]


def _edge(msg, rows):
    sender, recipient = msg["sender"], msg["recipient"]
    keys = {sender, recipient} - {"main"}
    if msg.get("source"):
        keys.add(msg["source"])
    return dict(
        id=msg["id"],
        sender=sender,
        recipient=recipient,
        direction="down" if sender == "main" else "up" if recipient == "main" else "peer",
        kind=msg.get("kind"),
        status=msg["status"],
        source=msg.get("source"),
        correction=msg.get("correction"),
        replaces=msg.get("replaces"),
        replacement=msg.get("replacement"),
        reply_to=msg.get("reply_to"),
        historical=any(key not in rows or rows[key]["status"] == "stopped" for key in keys),
        actor="",
        action="",
        affected=[],
    )


def _issue(msg, rows, messages, positions, fixes, selected, peers):
    """Do not infer a replacement or signature from matching file or route names."""
    sender, recipient = msg["sender"], msg["recipient"]
    route = (sender, recipient)
    if sender == recipient or not ({sender, recipient} - {"main"} <= rows.keys()):
        return "核实消息两端的版本与轮次"
    if "main" not in route and frozenset(route) not in peers and all(_working(rows[k]) for k in route):
        return "横向双方未处于同一协作关系，核实目录与轮次"
    if source := msg.get("source"):
        producer = rows.get(source)
        if not (
            sender == "main"
            and recipient in rows
            and producer
            and producer["status"] == "selected"
            and selected.get(producer["task"]) == source
            and rows[recipient].get("inputs", {}).get(producer["task"]) == source
            and msg.get("files")
            and producer.get("artifacts") == msg["files"]
        ):
            return "核实已选版、下游输入和交接清单，暂勿签收"
    for attr, opposite in (("replacement", "replaces"), ("replaces", "replacement")):
        if ref := msg.get(attr):
            other = messages.get(ref)
            if not (
                other
                and (positions[ref] > positions[msg["id"]]) == (attr == "replacement")
                and other is not msg
                and (msg if attr == "replacement" else other)["status"] == "rejected"
                and other["status"] in {"rejected", "pending"}
                and other.get(opposite) == msg["id"]
                and route == (other["sender"], other["recipient"])
                and other.get("kind") == msg.get("kind")
            ):
                return "核实原稿与换版记录，不沿用旧签收"
    if cid := msg.get("correction"):
        if fixes.get((sender, cid), {}).get("message") != msg["id"]:
            return "核实被拒消息与本轮纠偏编号"
    return ""


def _message_step(msg, rows, fixes):
    sender, recipient = msg["sender"], msg["recipient"]
    if any(not _working(rows[key]) for key in {sender, recipient} - {"main"}):
        return "main", "stop", "先核实两端在途状态与来源，不能代签"
    if msg["status"] == "pending":
        text = "逐份实算指纹并核实内容后签收或拒收" if msg.get("files") else "核实内容后签收或拒收"
        return recipient, "receipt", text
    if msg.get("replacement"):
        return None
    if msg.get("source"):
        return "main", "source", "排查消费环境和已选来源，核实受影响分工后再决定改派或返工"
    if sender == "main":
        return "main", "replace", "修订主代理原消息并换版重发"
    if not msg.get("correction"):
        return "main", "correct", "核对被拒原件和需求，向发送方下发关联纠偏"
    fix = fixes[sender, msg["correction"]]
    if not fix.get("ack"):
        return None  # Ordered acknowledgements belong to the correction queue.
    return sender, "replace", "按要求修正并实测，关联被拒消息换版重发"


def _correction_status(row, fix, messages, verified):
    """Acknowledgement, peer acceptance, submission and independent review are distinct."""
    if row["status"] in {"stopped", "superseded"}:
        return "retired"
    if fix.get("version", row["version"]) != row["version"] or fix.get("key", row["key"]) != row["key"]:
        return "conflict"
    if mid := fix.get("message"):
        msg = messages.get(mid)
        if not msg or msg["sender"] != row["key"] or msg.get("correction") != fix.get("id"):
            return "conflict"
    if fix.get("retest"):
        if fix.get("passed") is False:
            return "failed"
        if fix.get("passed") is not True:
            return "unverified"
        if row["key"] not in verified:
            try:
                model.verify_corrections(row, reviewed=True)
            except (ValueError, KeyError, TypeError):
                verified[row["key"]] = False
            else:
                verified[row["key"]] = True
        return "passed" if verified[row["key"]] else "conflict"
    if row["status"] == "submitted":
        return "review"
    if not fix.get("ack"):
        return "ack"
    if mid and messages[mid]["status"] == "rejected":
        return "handoff"
    return "rework"


def analyze(s):
    """Project an owner's detached snapshot. Never use this as a dispatch or approval gate."""
    version = s["plan"]["version"]
    tasks = {t["id"]: t for t in s["plan"]["tasks"]}
    rows = {r["key"]: r for r in model.current(s)}
    messages = {m["id"]: m for m in s.get("messages", ()) if m["version"] == version}
    positions = {mid: index for index, mid in enumerate(messages)}
    fixes = {
        (r["key"], c.get("id") or f"C{i}"): c
        for r in s["rows"]
        if r["version"] == version
        for i, c in enumerate(r.get("corrections", ()), 1)
    }
    active = s["phase"] == "active" and bool(s.get("confirmed"))
    paused = s["phase"] == "paused"
    peers, competitions = _relations(s, tasks, rows)
    pairs = {frozenset((p["left"], p["right"])) for p in peers}
    edges, actions, corrections = [], [], []
    counts = dict(peer=0, up=0, down=0, source=0, open=0, corrections=len(fixes), stale=0)
    affected, waiting = set(), set()
    impacts, verified = {}, {}

    def add(ref, key, actor, kind, text, *, item=None):
        priority = "normal" if kind in {"receipt", "review", "rework"} else "urgent"
        if item is not None:
            item.update(actor=actor, action=text)
        actions.append(dict(id=ref, key=key, actor=actor, kind=kind, priority=priority, action=text))

    for mid, msg in messages.items():
        edge = _edge(msg, rows)
        edges.append(edge)
        counts[edge["direction"]] += 1
        counts["source"] += bool(edge["source"])
        if not unresolved(msg):
            continue
        counts["open"] += 1
        waiting.update((msg["sender"], msg["recipient"]))
        if not active:
            continue
        key = msg["sender"] if msg["sender"] != "main" else msg["recipient"]
        if msg.get("needs_check"):
            add(mid, key, "main", "disposition", "核实停工影响，必要时重新交接并记录处置", item=edge)
        elif issue := _issue(msg, rows, messages, positions, fixes, s.get("selected", {}), pairs):
            add(mid, key, "main", "conflict", issue, item=edge)
        elif step := _message_step(msg, rows, fixes):
            if step[1] == "source":
                producer = rows[msg["source"]]["task"]
                if producer not in impacts:
                    impacts[producer] = _impact(tasks, producer)
                    affected.update(impacts[producer])
                edge["affected"] = impacts[producer]
            if step[1] == "stop" and any(
                ep in rows
                and rows[ep]["status"] in model.LIVE
                and not _working(rows[ep])
                and (rows[ep].get("host_stopped") or rows[ep].get("invalid_source"))
                for ep in (msg["sender"], msg["recipient"])
            ):
                # The row below carries a single stop check even with many open messages.
                edge.update(actor=step[0], action=step[2])
            else:
                add(mid, key, *step, item=edge)

    next_ack, reworking = set(), {}
    for (key, cid), fix in fixes.items():
        row = rows.get(key)
        status = _correction_status(row, fix, messages, verified) if row else "retired"
        item = dict(id=cid, key=key, message=fix.get("message"), status=status, actor="", action="")
        corrections.append(item)
        if not active or not row:
            continue
        if status == "conflict":
            add(cid, key, "main", "conflict", "对照轮次、原件与复验依据核实纠偏记录", item=item)
        elif status == "review":
            item.update(actor="main", action="独立复验本轮提交的修订稿")
        elif _working(row):
            if status == "ack":
                if key not in next_ack:
                    add(cid, key, key, "ack", "按指令顺序本人回执，保留修正前证据", item=item)
                    next_ack.add(key)
                    if mid := item["message"]:
                        edge = edges[positions[mid]]
                        if not edge["actor"]:
                            edge.update(actor=key, action=item["action"])
                else:
                    item["status"] = "queued"
            elif (
                status == "rework"
                and key not in waiting
                and row["task"] not in affected
                and not row.get("blocker")
            ):
                reworking.setdefault(key, []).append(item)

    for key, row in rows.items():
        status = row["status"]
        if status in model.LIVE and row.get("stale"):
            counts["stale"] += 1
        if not (active or paused):
            continue
        if status in model.LIVE:
            if row.get("host_stopped") or row.get("invalid_source"):
                add(key, key, "main", "stop", "核实停工与受影响范围，保留现场和证据")
            elif paused:
                if status == "reserved":
                    add(key, key, "main", "stop", "核实未登记代理已停止，再登记停工")
                elif status != "paused":
                    add(key, key, key, "hold", "在安全检查点暂停并回报")
            elif row.get("stale"):
                add(key, key, "main", "stale", "回报待核实，检查实际产物和原生状态后追问")
            elif row.get("blocker"):
                add(key, key, "main", "blocker", "核对阻塞原因与影响范围，解除依赖或核实改派条件")
            elif key in reworking and key not in next_ack:
                text = "修正后复测并提交新文件指纹与证据"
                for item in reworking[key]:
                    item.update(actor=key, action=text)
                add(key, key, key, "rework", text)
        elif active and status == "submitted":
            add(key, key, "main", "review", "核对本轮提交文件、纠偏记录和测试证据，独立复验")
        elif active and status in {"failed", "stopped"} and row["task"] not in s["selected"]:
            add(key, key, "main", "retry", "核查停止或失败依据，比较其余方案或改派")

    actions.sort(key=lambda a: a["priority"] != "urgent")
    return dict(
        version=version,
        seq=s["seq"],
        counts=counts,
        edges=edges,
        actions=actions,
        corrections=corrections,
        peers=peers,
        competitions=competitions,
    )
