"""DSH native events. One invocation per JSON request, no account or Codex state."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .common import digest, require, safe
from .store import Store, dsh_identity

EVENTS = ("start", "tool_start", "tool_end", "stop")
LIFECYCLE = (*EVENTS, "interrupt", "compact_start", "compact_end", "restore")
_REQUIRED = {
    "start": {"session/event", "subagent/start"},
    "stop": {"session/event", "subagent/end"},
    "tool_start": {"tools/pre-execute", "tools.guard"},
    "tool_end": {"tools/result"},
}
_HOST = {}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS native (
    seq INTEGER PRIMARY KEY,
    owner TEXT NOT NULL, run TEXT NOT NULL, uid TEXT NOT NULL,
    at INTEGER NOT NULL, kind TEXT NOT NULL, agent TEXT NOT NULL, target TEXT,
    tool TEXT, status TEXT, input INTEGER, cached INTEGER, output INTEGER,
    UNIQUE(owner, run, uid)
);
CREATE INDEX IF NOT EXISTS native_run ON native(owner, run, seq);
"""


def configure(packet):
    """The plugin derives these values from DSH, never from tool arguments."""
    root = Path(packet["cwd"])
    require(root.is_absolute() and root.is_dir(), "需要绝对工作区路径")
    root = root.resolve(strict=True)
    require(root != root.parent and root == Path.cwd().resolve(), "DSH 工作区与进程不符")
    lead, agent = packet["rootId"], packet["agentId"]
    for value in (lead, agent):
        dsh_identity(value)
        require("\0" not in value, "身份无效")
    require(packet["sessionId"] == agent, "DSH 会话不匹配")
    _HOST.clear()
    _HOST.update(packet)
    os.environ.update(SWARM_IT_HOST="dsh", SWARM_IT_DSH_ROOT_ID=lead, SWARM_IT_DSH_AGENT_ID=agent)
    return root


def reset():
    """Drop a completed request before accepting a different worker on this pipe."""
    _HOST.clear()
    for name in ("SWARM_IT_HOST", "SWARM_IT_DSH_ROOT_ID", "SWARM_IT_DSH_AGENT_ID"):
        os.environ.pop(name, None)


def inspect(root):
    registrations = set(_HOST.get("capabilities", []))
    hooks = {name: {"ok": names <= registrations} for name, names in _REQUIRED.items()}
    skill = (Path(__file__).resolve().parents[2] / "SKILL.md").is_file()
    errors = []
    if not skill or "swarm_it" not in registrations:
        errors.append("未加载 DSH 工具或缺少 SKILL.md")
    if not all(item["ok"] for item in hooks.values()):
        errors.append("DSH 原生事件注册不完整")
    if not _HOST or Path(_HOST["cwd"]).resolve() != root.resolve():
        errors.append("没有当前工作区的 DSH 插件上下文")
    capacity = _HOST.get("capacity")
    if type(capacity) is not int or capacity <= 0:
        errors.append("未确认 DSH 可用容量")
        capacity = None
    signal = _HOST.get("persistent")
    return {
        "ok": not errors,
        "host": "dsh",
        "version": _HOST.get("hostVersion"),
        "skill": skill,
        "hooks": hooks,
        "errors": errors,
        "persistent": signal if type(signal) is bool else None,
        "capacity": capacity,
        "profile": {
            "source": "dsh",
            "model": _HOST.get("model") or "unknown",
            "effort": _HOST.get("effort") or "unknown",
        },
    }


def binding(root, owner):
    """Read-only probe. Missing tables or unreadable databases fail closed."""
    path = Store(root).db
    if not path.is_file():
        return None
    require(path.stat().st_nlink == 1, "账本链接异常")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT name FROM runs WHERE owner=?", (owner,)).fetchone()
    return row[0] if row else None


def _path(root):
    name = ".swarm-it/dsh.sqlite3"
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = safe(root, name + suffix)
        if path.exists():
            require(path.is_file() and path.stat().st_nlink == 1, "DSH 事件文件异常")
    return safe(root, name)


def snapshot(root, owner, *, run=None):
    """Scope by native root AND run so rebinding cannot mix old usage."""
    root = Path(root)
    path = _path(root)
    if not owner or not path.is_file():
        return None
    if run is None:
        run = binding(root, owner)
    if not run:
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        params = (owner, run)
        seq = db.execute("SELECT max(seq) FROM native WHERE owner=? AND run=?", params).fetchone()[0]
        if not seq:
            return None
        events = db.execute(
            "SELECT at,kind,agent,target,tool,status FROM native WHERE owner=? AND run=? "
            "AND kind != 'usage' ORDER BY seq DESC LIMIT 200",
            params,
        ).fetchall()
        # The visible feed is bounded. Keep whole-run message counts in the same transaction.
        counts = db.execute(
            """SELECT count(CASE WHEN status='sent' THEN 1 END) AS sent,
                      count(CASE WHEN status='received' THEN 1 END) AS received
               FROM native WHERE owner=? AND run=? AND kind='message'""",
            params,
        ).fetchone()
        usage = []
        for row in db.execute(
            """SELECT agent, max(at) AS at,
              CASE WHEN count(input)=count(*) THEN sum(input) END AS total_in,
              CASE WHEN count(cached)=count(*) THEN sum(cached) END AS cached,
              CASE WHEN count(output)=count(*) THEN sum(output) END AS output
            FROM native WHERE owner=? AND run=? AND kind='usage' GROUP BY agent""",
            params,
        ):
            item = dict(row)
            value, cached, output = item.pop("total_in"), item["cached"], item["output"]
            item["role"] = "lead" if item["agent"] == owner[:16] else "worker"
            item["input"] = value - cached if None not in (value, cached) else None
            item["total"] = value + output if None not in (value, output) else None
            usage.append(item)
        return dict(
            seq=seq,
            events=[dict(row) for row in reversed(events)],
            message_counts=dict(counts),
            usage=usage,
        )


def _message_allowed(root, run, owner, actor, peer):
    if not peer:
        return False
    destination = dsh_identity(peer)
    if destination == actor:
        return False
    # Parent and child need a channel for initial identity exchange and urgent stops.
    # The plugin resolves both IDs in this host's agent tree.
    if owner in (actor, destination):
        return True
    from . import contacts, exchange, reading, model

    state, bound, _ = Store(root).observed(run, verify=True)
    if bound != owner:
        return False
    key = exchange.actor(state, actor, bound)
    target = exchange.actor(state, destination, bound)
    reading.require_read(state, model.lookup(state, key))
    return contacts.allowed(state, key, target)


def _consume(db, root, run, event):
    from . import runtime

    lead, sender = _HOST["rootId"], _HOST["agentId"]
    owner, actor = dsh_identity(lead), dsh_identity(sender)
    kind = event["kind"]
    require(kind in (*LIFECYCLE, "usage", "message"), "未知的原生事件")
    uid = event["id"]
    require(isinstance(uid, str) and 0 < len(uid) <= 4096, "事件缺少唯一标识")
    uid = digest(actor + "\0" + kind + "\0" + uid)
    at = event["at"]
    require(type(at) is int and 0 < at < 10**15, "事件时间无效")
    tool = event.get("tool")
    status = event.get("status")
    peer = event.get("peer")
    for value in (tool, status):
        require(value is None or isinstance(value, str) and len(value) <= 256, "事件字段无效")
    source, target = actor[:16], dsh_identity(peer)[:16] if peer else None
    if kind == "message" and status == "received" and target:
        source, target = target, source
    usage = event.get("usage", {}) if kind == "usage" else {}
    counts = [usage.get(name) for name in ("input", "cached", "output")]
    require(all(n is None or type(n) is int and 0 <= n < 2**48 for n in counts), "用量格式错误")
    if None not in counts[:2]:
        require(counts[0] >= counts[1], "缓存数大于输入数")
    inserted = db.execute(
        """INSERT INTO native(owner,run,uid,at,kind,agent,target,tool,status,input,cached,output)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(owner,run,uid) DO NOTHING""",
        (owner, run, uid, at, kind, source, target, tool, status, *counts),
    )
    if not inserted.rowcount:
        if kind == "tool_start":
            return {"deny": "重复的受管工具事件，重新核对状态"}
        return {}
    if event.get("source") == "activation" and kind == "tool_start" and tool == "swarm_it":
        return {}
    result = {}
    if kind in LIFECYCLE:
        result = (
            runtime.dsh_event(
                root,
                {
                    "root_id": lead,
                    "agent_id": sender,
                    "event": kind,
                    "tool_name": tool,
                    "at": at,
                    "uid": uid,
                    "run": run,
                    "tool_input": event.get("tool_input"),
                    "source": event.get("source"),
                    "trigger": event.get("trigger"),
                },
            )
            or {}
        )
    if kind == "tool_start" and tool == "send_message":
        if not _message_allowed(root, run, owner, actor, peer):
            result["deny"] = "没有有效的协作关系，请检查 contacts、本人回读和轮次"
    if result.get("deny"):
        db.execute("UPDATE native SET status='denied' WHERE seq=?", (inserted.lastrowid,))
    return result


def events(root, run, entries):
    require(isinstance(entries, list) and 0 < len(entries) <= 1024, "原生事件批次无效")
    response = {"active": True, "allow": True}
    with closing(sqlite3.connect(_path(root), timeout=8)) as db:
        db.executescript(_SCHEMA)
        for event in entries:
            with db:
                result = _consume(db, root, run, event)
            if result.get("deny"):
                response.update(allow=False, reason=result["deny"])
            if result.get("warning") or result.get("context"):
                response["context"] = result.get("warning") or result["context"]
    return response
