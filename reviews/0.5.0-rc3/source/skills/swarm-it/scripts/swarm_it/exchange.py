"""Durable, addressed handoffs. Transport is deliberately separate from Codex notifications."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from . import contacts, model, quality
from .common import SwarmError, artifact, clean, now, require, safe
from .contacts import WORKING
from .store import principal

OPEN = {"pending", "rejected"}


def actor(s, owner, bound):
    require(owner and bound, "通信需要已绑定的主会话和真实线程身份")
    if owner == bound:
        return "main"
    parent = os.environ.get("CODEX_SESSION_ID")
    require(parent and principal(parent) == bound, "拒绝旧会话或未知父会话通信")
    rows = [r for r in model.current(s) if r["subject"] == owner and r["status"] in WORKING | {"paused"}]
    require(len(rows) == 1, "当前线程没有唯一有效分工")
    row = rows[0]
    require(not row.get("host_stopped") and not row.get("invalid_source"), "当前线程已停止或来源已失效")
    return row["key"]


def active(s, key):
    row = model.lookup(s, key, WORKING)
    require(not row.get("host_stopped") and not row.get("invalid_source"), "指定轮次已停止或来源已失效")
    return row


def messages(s):
    return [m for m in s.get("messages", ()) if m["version"] == s["plan"]["version"]]


def get(s, mid, statuses=None):
    for msg in messages(s):
        if msg["id"] == mid:
            require(statuses is None or msg["status"] in statuses, "消息状态已变化，请重新读取 inbox")
            return msg
    raise SwarmError("本版本没有对应消息")


def endpoints(msg):
    return {msg["sender"], msg["recipient"]} - {"main"}


def inbox(s, who, history=False):
    visible = [
        m for m in messages(s) if (who == "main" or who in endpoints(m)) and (history or unresolved(m))
    ]
    rows = [r for r in model.current(s) if who == "main" or who == r["key"]]
    pending = [
        {"key": r["key"], **c}
        for r in rows
        for c in r["corrections"]
        if history or (not c["retest"] and r["status"] in model.LIVE | {"submitted"})
    ]
    return dict(
        actor=who,
        run=s["id"],
        version=s["plan"]["version"],
        seq=s["seq"],
        phase=s["phase"],
        messages=visible,
        corrections=pending,
    )


def _record(s, sender, recipient, kind, text, files, *, source=None, reply=None, replaces=None):
    items = s.setdefault("messages", [])
    mid = "M" + str(len(items) + 1)
    msg = dict(
        id=mid,
        version=s["plan"]["version"],
        sender=sender,
        recipient=recipient,
        kind=kind,
        at=now(),
        text=clean(text, "消息", 1600),
        files=files,
        source=source,
        status="pending",
        ack="",
        ack_at=None,
        resolution="",
        resolved_at=None,
        reply_to=reply,
        replaces=replaces,
    )
    items.append(msg)
    model.event(s, "message", f"{mid} · {sender} → {recipient} · {kind} · {msg['text']}")
    return msg


def handoffs(s, row):
    """A hard dependency always uses the selected producer, never a competing draft."""
    for key in row["inputs"].values():
        src = model.lookup(s, key, {"selected"})
        msg = _record(s, "main", row["key"], "handoff", "核验已选上游 " + key, src["artifacts"], source=key)
        msg["directory"] = src["directory"]


def _snapshot(home, row, files):
    # Address snapshots by content. Never replace a stored checkpoint on rollback.
    directory = safe(home, row["directory"])
    for f in files:
        rel = "exchange/" + f["sha256"]
        dest = safe(home, rel)
        dest.parent.mkdir(exist_ok=True)
        if not dest.exists():
            fd, name = tempfile.mkstemp(prefix=".transfer-", dir=dest.parent)
            temp = Path(name)
            try:
                with os.fdopen(fd, "wb") as out, safe(directory, f["path"]).open("rb") as inp:
                    shutil.copyfileobj(inp, out)
                    out.flush()
                    os.fsync(out.fileno())
                require(artifact(dest.parent, temp.name)["sha256"] == f["sha256"], "复制期间交接原件已变化")
                require(not safe(home, rel).exists(), "交接副本已存在，请重新核对")
                os.replace(temp, dest)
            finally:
                temp.unlink(missing_ok=True)
        require(artifact(home, rel)["sha256"] == f["sha256"], "交接副本与原件不一致")
    return row["directory"]


def send(s, home, who, a):
    require(s["phase"] == "active" and s["confirmed"], "仅在已确认执行阶段发送")
    require(who == a.sender and who != a.recipient, "不能代发或自发")
    sender = active(s, who) if who != "main" else None
    if sender and a.recipient != "main":
        require(
            contacts.allowed(s, who, a.recipient),
            "仅可联系本轮目录中的在途同伴，竞争稿须隔离，上下游使用选定版交接",
        )
    elif a.recipient != "main":
        active(s, a.recipient)
    if a.reply_to:
        src = get(s, a.reply_to)
        require(
            (src["recipient"], src["sender"]) == (who, a.recipient) and src["status"] != "void",
            "只能回复本轮对方消息",
        )
    require(bool(a.file) == (a.kind == "handoff"), "交接必须附文件，普通消息不附文件")
    files = []
    if a.file:
        require(sender, "主代理通过已选上游自动交接文件")
        quality.verify_dependencies(s, home, sender)
        files = quality.files(safe(home, sender["directory"]), a.file)
    if a.replace:
        old = get(s, a.replace, {"rejected"})
        require(
            (who, a.recipient, a.kind) == (old["sender"], old["recipient"], old["kind"])
            and not old.get("source")
            and not old.get("replacement"),
            "不允许替换此消息或已换版",
        )
        if sender:
            require(
                any(c.get("message") == old["id"] and c["ack"] for c in sender["corrections"]),
                "先由主代理关联 correct --message 并由发送者回执",
            )
        if files:
            require(
                {f["path"] for f in files} == {f["path"] for f in old["files"]}, "重发须保留原文件路径集合"
            )
            require(
                sorted(f["sha256"] for f in files) != sorted(f["sha256"] for f in old["files"]),
                "重发交接须提供更新的文件",
            )
        else:
            require(clean(a.text) != old["text"], "重发内容未变化")
    msg = _record(s, who, a.recipient, a.kind, a.text, files, reply=a.reply_to, replaces=a.replace)
    if a.replace:
        old["replacement"] = msg["id"]
    if files:
        msg["directory"] = _snapshot(home, sender, files)
    return msg


def link_correction(s, key, mid):
    msg = get(s, mid, {"rejected"})
    require(msg["sender"] == key and not msg.get("correction"), "仅可纠偏一次且须指定被拒收的发送者")
    c = active(s, key)["corrections"][-1]
    msg["correction"] = c["id"]
    c["message"] = mid


def _close_chain(s, msg):
    current = msg
    while current.get("replaces"):
        current = get(s, current["replaces"], {"rejected"})
        current.update(status="closed", resolution="换版签收 · " + msg["id"], resolved_at=now())
        model.event(s, "resolution", current["id"] + " · " + current["resolution"])


def receipt(s, home, who, a):
    require(s["phase"] == "active" and s["confirmed"], "暂停期间不能签收")
    msg = get(s, a.message, {"pending"})
    require(who == msg["recipient"], "仅指定接收方可确认")
    for key in endpoints(msg):
        active(s, key)
    if len(endpoints(msg)) == 2:
        require(contacts.allowed(s, msg["sender"], who), "横向协作关系已失效，须核实双方轮次和身份")
    if a.accept is not None:
        expected = [f["sha256"] for f in msg["files"]]
        require([x.lower() for x in (a.sha256 or [])] == expected, "须按交接清单顺序提供实测 SHA-256")
        if expected:
            quality.verify(safe(home, msg["directory"]), msg["files"])
            if msg["source"]:
                quality.verify_dependencies(s, home, active(s, who))
            else:
                for digest in expected:
                    require(artifact(home, "exchange/" + digest)["sha256"] == digest, "交接副本已变化")
        status, note = "accepted", clean(a.accept, "接收验证依据")
        _close_chain(s, msg)
    else:
        require(not a.sha256, "拒收请直接提供实际差异")
        status, note = "rejected", clean(a.reject, "拒收原因")
    msg.update(status=status, ack=note, ack_at=now())
    model.event(s, "receipt", f"{msg['id']} · {who} · {status} · {note}")
    return msg


def retire(s):
    """Retain evidence across retries. A replacement cannot inherit a pending receipt."""
    live = {r["key"] for r in model.current(s) if r["status"] in model.LIVE}
    for msg in s.get("messages", ()):
        if msg["status"] in OPEN and not endpoints(msg).issubset(live):
            msg.update(status="void", resolution="原轮次停止或失效，须另行交接", resolved_at=now())
            msg["needs_check"] = bool(endpoints(msg) & live)
            model.event(s, "void", msg["id"] + " · " + msg["resolution"])
        if msg.get("needs_check") and not endpoints(msg) & live:
            msg["needs_check"] = False


def unresolved(msg):
    return msg["status"] in OPEN or msg.get("needs_check", False)


def disposition(s, mid, note):
    require(s["phase"] == "active", "只能在执行中核实停工影响")
    msg = get(s, mid, {"void"})
    require(msg.get("needs_check"), "没有待核查的停工影响")
    msg.update(needs_check=False, resolution="主代理核实停工影响 · " + clean(note), resolved_at=now())
    model.event(s, "disposition", mid + " · " + msg["resolution"])


def ensure_clear(s, key=None):
    pending = [m["id"] for m in messages(s) if unresolved(m) and (not key or key in endpoints(m))]
    require(not pending, "须先处理待回执或拒收消息 · " + "、".join(pending))
    if key:
        row = model.lookup(s, key)
        for m in messages(s):
            if m["status"] == "rejected" and m["source"]:
                source = model.lookup(s, m["source"])
                require(
                    row["task"] not in quality.affected(s, source["task"]),
                    "相关上游交接被拒收，主代理须先核实受影响范围 · " + m["id"],
                )


def verify_delivery(s, row, artifacts):
    """Files sent for peer review cannot silently change under the same name."""
    outgoing = {}
    for msg in messages(s):
        if msg["status"] == "accepted" and msg["sender"] == row["key"] and msg["files"]:
            for f in msg["files"]:
                outgoing[(msg["recipient"], f["path"].casefold())] = f["sha256"]
    submitted = {f["path"].casefold(): f["sha256"] for f in artifacts}
    for (peer, path), digest in outgoing.items():
        require(
            path not in submitted or submitted[path] == digest,
            f"终稿与 {peer} 签收的 {path} 不同，请重新交接并签收，原轮次已停止则核实后改派",
        )


def checks(s, view=None, *, worker=None):
    """Use the board's decision and actor, without exposing its graph to a worker."""
    if view is None:
        from .coordination import analyze

        view = analyze(s)
    for item in view["actions"]:
        actor, key = item["actor"], item["key"]
        # File checks, stale reports, independent reviews and retries have
        # their own supervision checks. Retain message-specific stop alerts.
        if worker and actor != worker:
            continue
        if actor == "main" and item["id"] == key:
            continue
        route = key if actor == "main" else actor
        label = "主代理" if actor == "main" else actor
        ref = "" if item["id"] == key else item["id"] + " · "
        if item["kind"] == "ack":
            ref += "纠偏回执 · "
        yield {"key": route, "action": ref + label + " · " + item["action"]}
