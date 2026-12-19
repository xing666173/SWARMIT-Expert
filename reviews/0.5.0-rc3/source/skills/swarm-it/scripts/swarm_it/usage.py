"""Opt-in Codex counters and current-turn metadata. No polling or transcript export."""

from __future__ import annotations

from contextlib import closing, contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import stat

from . import hooks, participation
from .common import require, safe
from .store import principal

_TAIL_BYTES = 2 * 1024 * 1024
_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
_PROFILE_BYTES = 16 * 1024 * 1024
_MODELS = ("gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.3-astra")
_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")


def _file(home, relative, *, optional=False):
    path = safe(home, relative)
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return None
        raise
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "宿主文件非独立常规文件")
    return path


@contextmanager
def _database(home):
    name = "state_5.sqlite"
    path = _file(home, name)
    wal = _file(home, name + "-wal", optional=True)
    shm = _file(home, name + "-shm", optional=True)
    journal = _file(home, name + "-journal", optional=True)
    # A read-only connection may otherwise create missing WAL sidecars.
    require(not journal and bool(wal) == bool(shm), "宿主文件状态不明")
    uri = path.as_uri() + "?mode=ro" + ("" if wal else "&immutable=1")
    with closing(sqlite3.connect(uri, uri=True, timeout=0.15)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db


def _paths(home, root, workers):
    """Resolve only bound direct children. Drop the DB snapshot before opening logs."""
    with _database(home) as db:
        if db.execute("SELECT 1 FROM thread_spawn_edges WHERE child_thread_id=?", (root,)).fetchone():
            return {}
        query = "SELECT rollout_path FROM threads WHERE id=?"
        row = db.execute(query, (root,)).fetchone()
        if not row:
            return {}
        paths = {root: row[0]}
        if workers:
            edges = "SELECT child_thread_id FROM thread_spawn_edges WHERE parent_thread_id=?"
            for (child,) in db.execute(edges, (root,)):
                if isinstance(child, str) and child and principal(child) in workers:
                    row = db.execute(query, (child,)).fetchone()
                    if row:
                        paths[child] = row[0]
        return paths


def _counts(record):
    require(isinstance(record, dict), "用量缺失")
    values = [record.get(field) for field in _FIELDS]
    require(all(type(v) is int and 0 <= v < 2**53 for v in values), "用量数值异常")
    tokens, cached, output, total = values
    require(cached <= tokens and tokens + output == total, "用量不一致")
    return dict(cached=cached, input=tokens - cached, output=output, total=total)


@contextmanager
def _rollout(home, raw, thread):
    # Check lexical scope before probing the filesystem. safe() then checks each
    # component under home for '..', symlinks and Windows reparse points.
    if (
        os.name == "nt"
        and isinstance(raw, str)
        and raw.startswith("\\\\?\\")
        and raw[4:7].casefold() == (home.drive + "\\").casefold()
    ):
        raw = raw[4:]
    relative = Path(raw).relative_to(home)
    require(
        relative.parts[:1] == ("sessions",)
        and relative.name.startswith("rollout-")
        and relative.name.endswith(f"-{thread}.jsonl"),
        "日志越界",
    )
    path = _file(home, str(relative))
    expected = path.lstat()
    with path.open("rb") as stream:
        current = os.fstat(stream.fileno())
        require(os.path.samestat(expected, current) and current.st_nlink == 1, "宿主文件已变更")
        yield stream, current


def _read(home, raw, thread, root):
    with _rollout(home, raw, thread) as (stream, info):
        size = info.st_size
        offset = max(0, size - _TAIL_BYTES)
        stream.seek(offset)
        data = BytesIO(stream.read(size - offset))
    if offset:
        data.readline()

    seen = set()
    result = None
    # Ignore token_count events and inherited records belonging to other threads.
    for line in data:
        if b'"token_usage_record"' not in line:
            continue
        require(len(line) <= 65536, "用量事件过大")
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            if not line.endswith(b"\n"):
                break  # Last record is still being written.
            raise
        if not isinstance(event, dict) or event.get("type") != "token_usage_record":
            continue
        p = event.get("payload")
        if not isinstance(p, dict) or p.get("thread_id") != thread or p.get("session_id", root) != root:
            continue
        key = p.get("response_id")
        require(isinstance(key, str) and 0 < len(key) <= 512, "用量响应标识缺失")
        if key in seen:
            continue
        seen.add(key)
        if offset:
            # Never present a partial sum as a thread total.
            snapshot = _counts(p.get("thread_token_usage"))
            if result is None or snapshot["total"] >= result["total"]:
                result = snapshot
        else:
            current = _counts(p.get("usage"))
            result = current if result is None else {k: result[k] + v for k, v in current.items()}
    return result


def _current_path(home, thread, root):
    """Resolve just the caller. A direct child must still have a live parent edge."""
    with _database(home) as db:
        parent = "SELECT parent_thread_id, status FROM thread_spawn_edges WHERE child_thread_id=?"
        require(not db.execute(parent, (root,)).fetchone(), "主线程身份不符")
        if thread != root:
            require(db.execute("SELECT 1 FROM threads WHERE id=?", (root,)).fetchone(), "主线程缺失")
            require(db.execute(parent, (thread,)).fetchall() == [(root, "open")], "父子关系不符")
        row = db.execute("SELECT rollout_path FROM threads WHERE id=?", (thread,)).fetchone()
        require(row and isinstance(row[0], str), "当前线程缺失")
        return row[0]


def _recent_events(stream, size):
    """Walk backwards to the active turn only. Large tool outputs need no JSON decoding."""
    floor = max(0, size - _PROFILE_BYTES)
    end, carry = size, b""
    boundaries = ("task_started", "task_complete", "turn_aborted", "model_reroute")
    markers = tuple(f'"{k}"'.encode() for k in ("token_usage_record", "turn_context", *boundaries))
    while end > floor:
        start = max(floor, end - 256 * 1024)
        stream.seek(start)
        block = stream.read(end - start)
        require(len(block) == end - start and (end != size or block.endswith(b"\n")), "日志未写完")
        lines = (block + carry).split(b"\n")
        # A boundary or usage record must fit in 64 KiB. Keep one overflow
        # byte to reject oversized records without retaining e.g. image data.
        if start:
            carry = lines.pop(0)[:65537]
        for line in reversed(lines):
            if not any(marker in line for marker in markers):
                continue
            require(len(line) <= 65536, "宿主事件过大")
            record = json.loads(line)
            require(isinstance(record, dict), "宿主事件格式不明")
            kind, data = record.get("type"), record.get("payload")
            if kind not in ("turn_context", "token_usage_record", "event_msg"):
                continue
            require(isinstance(data, dict), "宿主事件内容不明")
            if kind == "event_msg":
                kind = data.get("type")
                if kind not in boundaries:
                    continue
            yield kind, data
        end = start


def _turn_profile(stream, size, thread, root):
    turn = root_turn = model = effort = None
    for kind, data in _recent_events(stream, size):
        if turn is None:
            turn = data.get("turn_id")
            root_turn = data.get("root_turn_id")
        require(
            isinstance(turn, str)
            and turn
            and data.get("turn_id") == turn
            and data.get("root_turn_id", root_turn) == root_turn
            and data.get("thread_id", thread) == thread
            and data.get("session_id", root) == root,
            "线程或轮次不符",
        )
        if kind == "task_started":
            require(model and effort, "本轮缺少可核验的上下文或用量")
            return dict(model=model, effort=effort, source="turn_context+token_usage_record")
        if kind == "token_usage_record":
            require(
                data.get("thread_id") == thread
                and data.get("session_id") == root
                and isinstance(data.get("response_id"), str)
                and data["response_id"]
                and _counts(data.get("usage"))["total"] > 0,
                "本轮用量缺失",
            )
            model = model or data.get("model")
        else:
            # In reverse order the latest context must already have a matching
            # sample. A new turn, reroute or switch cannot reuse an old response.
            require(kind == "turn_context" and model, "本轮缺少有效响应")
            effort = effort or data.get("effort")
            require(effort in _EFFORTS and data.get("effort") == effort, "推理强度不明或已变化")
        require(model in _MODELS and data.get("model") == model, "模型不明或已变化")
    raise ValueError("未找到本轮开始标记")


def profile(owner, codex_home=None):
    """Verify the host principal only. Store bindings and gates stay with the caller."""
    unknown = dict(model="unknown", effort="unknown", source="unknown")
    thread = os.environ.get("CODEX_THREAD_ID")
    root = os.environ.get("CODEX_SESSION_ID")
    if codex_home is None or not thread or not root or principal(thread) != owner:
        return unknown
    try:
        home = Path(codex_home)
        if not home.is_absolute() or home.as_posix().startswith("//") or home != hooks.codex_home():
            return unknown
        raw = _current_path(home, thread, root)
        with _rollout(home, raw, thread) as (stream, before):
            result = _turn_profile(stream, before.st_size, thread, root)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                return unknown
            return result
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error):
        return unknown


def observe(s, owner, codex_home=None):
    """The caller checks the Store binding and supplies the host home only on opt-in.

    Results use full principal hashes as internal lookup keys. Return one cumulative
    sample per native thread, across rounds, not a charge for this task. Missing
    hosts, unsupported formats and incomplete measurements are unknown, not zero.
    """
    root = os.environ.get("CODEX_THREAD_ID")
    if codex_home is None or not root or principal(root) != owner:
        return {}
    if os.environ.get("CODEX_SESSION_ID", root) != root:
        return {}
    try:
        home = Path(codex_home)
        if not home.is_absolute() or home.as_posix().startswith("//") or home != hooks.codex_home():
            return {}
        workers = {
            row["subject"]
            for row in s["rows"]
            if row["version"] == s["plan"]["version"] and participation._native(row)
        }
        paths = _paths(home, root, workers)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        return {}
    samples = {}
    for thread, raw in paths.items():
        if not isinstance(raw, str):
            continue
        try:
            result = _read(home, raw, thread, root)
        except (OSError, ValueError, RecursionError):
            continue
        if result is not None:
            samples[principal(thread)] = result
    return samples
