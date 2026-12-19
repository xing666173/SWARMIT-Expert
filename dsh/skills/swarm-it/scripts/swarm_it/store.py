"""Serialize controllers, worker reports and hook receipts across processes.

The DB commit precedes file replacement. A durable dirty bit makes interrupted
projection recoverable. Readers never consume a mixed generation.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from . import user_routes
from .common import SwarmError, atomic, digest, dumps, now, require, safe, slug
from .records import project

# Only direct maintenance calls omit the reader. An anonymous CLI passes None.
_LOCAL_OPERATOR = object()

DDL = """
CREATE TABLE IF NOT EXISTS runs (
  name TEXT PRIMARY KEY COLLATE NOCASE, body TEXT NOT NULL,
  dirty INTEGER NOT NULL, owner TEXT UNIQUE, checksum TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
  run TEXT NOT NULL, event TEXT NOT NULL, subject TEXT NOT NULL,
  at TEXT NOT NULL, seq INTEGER NOT NULL, record_hash TEXT NOT NULL,
  count INTEGER NOT NULL, PRIMARY KEY(run, event, subject)
);
CREATE TABLE IF NOT EXISTS archive (
  run TEXT NOT NULL, version TEXT NOT NULL, plan TEXT NOT NULL,
  PRIMARY KEY(run, version)
);
CREATE TABLE IF NOT EXISTS projections (
  run TEXT NOT NULL, filename TEXT NOT NULL, sha TEXT NOT NULL,
  PRIMARY KEY(run, filename)
);
"""

FAULTS = """CREATE TABLE IF NOT EXISTS hook_faults (
  run TEXT PRIMARY KEY, event TEXT NOT NULL, at TEXT NOT NULL, count INTEGER NOT NULL
)"""

# Keep the last fault and the boundary it may obscure independently. Old
# ledgers with pending four-column hook_faults remain readable without migration.
SESSION_FAULTS = """CREATE TABLE IF NOT EXISTS hook_session_faults (
  run TEXT PRIMARY KEY, compact INTEGER NOT NULL
)"""

MARKER_ACKS = """CREATE TABLE IF NOT EXISTS hook_marker_acks (
  scope TEXT PRIMARY KEY, tokens TEXT NOT NULL
)"""


def is_dsh():
    return os.environ.get("SWARM_IT_HOST") == "dsh"


def dsh_identity(host_id):
    """Namespace native identifiers so receipts never match another host."""
    require(isinstance(host_id, str) and host_id.strip() and len(host_id) <= 1024, "无效的 DSH 身份")
    return digest("swarm-it/dsh/v1\0" + host_id)


def parent_id():
    return os.environ.get("SWARM_IT_DSH_ROOT_ID" if is_dsh() else "CODEX_SESSION_ID")


def principal(session=None):
    """Keep platform IDs out of Markdown, dashboard and diagnostic output."""
    if is_dsh():
        return dsh_identity(session if session is not None else os.environ.get("SWARM_IT_DSH_AGENT_ID"))
    identity = session or os.environ.get("CODEX_THREAD_ID")
    return digest(identity) if identity else None


def _projection_exists(target):
    try:
        info = target.lstat()
    except FileNotFoundError:
        return False
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "投影文件异常或为硬链接 · " + target.name,
    )
    return True


def _projection_bytes(target):
    if not _projection_exists(target):
        return None
    return target.read_bytes()


class Store:
    def __init__(self, root, *, timeout=5, user=False):
        self.root = Path(root).resolve(strict=True)
        require(not (is_dsh() and user), "DSH 仅支持隔离项目账本")
        self.user = user
        self.base = safe(self.root, user_routes.BASE if user else ".swarm-it")
        self.db = safe(self.root, self.base.name + "/control.sqlite3")
        self.timeout = timeout

    def directory(self, name):
        return safe(self.root, self.base.name + "/runs/" + slug(name))

    def routed(self, owner):
        if is_dsh():
            return bool(owner and self.lookup(owner))
        if not owner:
            return not self.user
        try:
            if self.user and user_routes.route(self.root, owner) != self.root:
                return False
            # A legacy entrypoint may not have participated in the binding lock.
            return not user_routes.other_scope(self.root, owner, user=self.user)
        except (OSError, ValueError, sqlite3.Error):
            return False

    @contextmanager
    def connect(self, create=False):
        if create:
            self.base.mkdir(mode=0o700, exist_ok=True)
        require(create or self.db.is_file(), "项目尚未初始化")
        for suffix in ("", "-journal", "-shm", "-wal"):
            path = safe(self.root, self.base.name + "/control.sqlite3" + suffix)
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            require(
                stat.S_ISREG(info.st_mode)
                and info.st_nlink == 1
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "控制库路径异常",
            )
        conn = sqlite3.connect(self.db, timeout=self.timeout, isolation_level=None)
        try:
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA synchronous=FULL")
            if create:
                conn.executescript(DDL)
            yield conn
        finally:
            conn.close()

    def lookup(self, owner, db=None):
        if not owner or not self.db.is_file():
            return None
        if db is None:
            with self.connect() as conn:
                return self.lookup(owner, conn)
        row = db.execute("SELECT name FROM runs WHERE owner=?", (owner,)).fetchone()
        return row[0] if row else None

    def create(self, state, owner, *, recovery=None):
        if is_dsh():
            require(owner and owner == dsh_identity(parent_id()), "请在 DSH 根会话建档")
            state["host"] = "dsh"
        name = state["id"]
        path = self.directory(name)
        with self.connect(create=True) as db:
            db.execute("BEGIN IMMEDIATE")
            require(not self.lookup(owner, db), "当前会话已绑定另一任务，请先完成或显式解除")
            require(
                not path.exists() and not db.execute("SELECT 1 FROM runs WHERE name=?", (name,)).fetchone(),
                "任务目录或编号已存在",
            )
            # A failed lookup while this session was unbound cannot refer to a
            # future run. Only retire the unknown markers already present now.
            prior = self._pending(None, owner)
            self._unhandled(db, prior, acknowledge=True)
            state["seq"] = 1
            state["updated_at"] = now()
            raw = dumps(state)
            db.execute("INSERT INTO runs VALUES (?,?,1,?,?)", (name, raw, owner, digest(raw)))
            db.execute(
                "INSERT INTO archive VALUES (?,?,?)", (name, state["plan"]["version"], dumps(state["plan"]))
            )
            if self.user:
                user_routes.register(self.root, owner)
            db.commit()
            self._retire(prior)
            self._flush(db, name, state["seq"], recovery=recovery)

    def _load(self, db, name, *, expect=None):
        row = db.execute(
            "SELECT name,body,dirty,owner,checksum FROM runs WHERE name=?", (slug(name),)
        ).fetchone()
        require(row and row[0] == name, "任务不存在或大小写不匹配")
        require(digest(row[1]) == row[4], "状态校验失败，请恢复备份")
        state = json.loads(row[1])
        require(state.get("host", "codex") == ("dsh" if is_dsh() else "codex"), "任务宿主不匹配")
        require(state["id"] == name and state["schema"] == 1, "任务或存储版本不匹配")
        require(expect is None or expect == state["seq"], "状态已变化，重新核对后再操作")
        return state, row[2], row[3]

    def read(self, name, *, require_clean=False):
        if require_clean:
            return self.observed(name)[0]
        with self.connect() as db:
            return self._load(db, name)[0]

    def observed(self, name, *, verify=False):
        """Pin the run, binding, faults and hook receipts to one read transaction."""
        # A writer commits the dirty generation before publishing its files.
        # Close every read transaction before waiting so the publisher can commit.
        deadline = time.monotonic() + min(self.timeout, 0.75)
        first_owner = _LOCAL_OPERATOR
        while True:
            with self.connect() as db:
                if first_owner is not _LOCAL_OPERATOR:
                    remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                    db.execute(f"PRAGMA busy_timeout={remaining_ms}")
                db.execute("BEGIN")
                state, dirty, owner = self._load(db, name)
                if first_owner is _LOCAL_OPERATOR:
                    first_owner = owner
                require(owner == first_owner, "任务已重新绑定，请核对当前会话")
                if not dirty:
                    if verify:
                        self.verify(state, db)
                    self.overlay_fault(db, state)
                    return state, owner, self.receipts(name, db)
            remaining = deadline - time.monotonic()
            require(remaining > 0, "四份记录尚未同步，解除占用后执行 verify 再核对 status")
            time.sleep(min(0.008, remaining))

    def checked(
        self,
        name,
        *,
        recovery=None,
        expect=None,
        reader=_LOCAL_OPERATOR,
        automatic=False,
        hook_owner=None,
        hook_receipts=None,
    ):
        """Read state and projections under the same cross-process lock."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            s, dirty, bound = self._load(db, name, expect=expect)
            require(hook_owner is None or hook_owner == bound, "任务已重新绑定，请核对当前会话")
            if dirty:
                # Readers may finish a clean replay. Only an explicit check by
                # the operator may move edited notes into a conflict backup.
                operator = not automatic and (reader is _LOCAL_OPERATOR or not bound or reader == bound)
                self._publish(db, s, recovery=recovery if operator else None, allow_unreported=operator)
            hashes = self.verify(s, db)
            self.overlay_fault(db, s)
            if hook_receipts is not None:
                hook_receipts.extend(self.receipts(name, db))
            db.commit()
            return s, hashes

    def owner(self, name):
        with self.connect() as db:
            return self._load(db, name)[2]

    def _publish(self, db, s, preserve=False, *, recovery=None, allow_unreported=False):
        from .diagram import render

        path = self.directory(s["id"])
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        records = self.expected_records(s, db)
        out = records.copy()
        doc = safe(path, "plan.html")
        if s["diagram_seq"] is not None and (not doc.is_file() or s["diagram_seq"] == s["seq"] or preserve):
            out["plan.html"] = render(s["plan"], confirmed=s["confirmed"])
        backup = None
        db.execute(
            "CREATE TABLE IF NOT EXISTS projections (run TEXT NOT NULL, filename TEXT NOT NULL, sha TEXT NOT NULL, PRIMARY KEY(run,filename))"
        )
        previous = dict(db.execute("SELECT filename,sha FROM projections WHERE run=?", (s["id"],)))
        # Inspect the entire set before backing up or changing a single user file.
        changes = {}
        for filename, data in out.items():
            existing = _projection_bytes(safe(path, filename))
            if existing != data.encode("utf-8"):
                changes[filename] = existing
            db.execute(
                "INSERT OR REPLACE INTO projections VALUES(?,?,?)", (s["id"], filename, digest(data))
            )
        for filename, existing in changes.items():
            if existing is not None and (preserve or previous.get(filename) != digest(existing)):
                # An automatic hook may replay a clean interruption, but it has no
                # channel for handing a backup path back to the controller.
                require(
                    preserve or allow_unreported or recovery is not None,
                    "中断后发现外部改动，请用 verify 或 recover --preserve 核对差异备份",
                )
                if backup is None:
                    backup = safe(path, "backups/" + secrets.token_hex(8))
                    backup.mkdir(mode=0o700, parents=True, exist_ok=False)
                atomic(backup / filename, existing, expected=None)
        for filename, existing in changes.items():
            target = safe(path, filename)
            require(
                _projection_bytes(target) == existing,
                "投影文件在恢复期间发生变化，请重新核对 · " + filename,
            )
            atomic(target, out[filename], expected=existing)
        # Only the expected text is immutable within this publication. Reopen
        # all four files after replacement before declaring the generation clean.
        self._verify_records(s["id"], records)
        db.execute("UPDATE runs SET dirty=0 WHERE name=?", (s["id"],))
        if backup and recovery is not None:
            if "backup" in recovery:
                recovery.setdefault("backups", [recovery["backup"]]).append(str(backup))
            else:
                recovery["backup"] = str(backup)
        return str(backup) if backup else None

    def _flush(self, db, name, committed_seq, *, recovery=None):
        db.execute("BEGIN IMMEDIATE")
        s, dirty, _ = self._load(db, name)
        # The preceding commit released the lock. A later writer may already
        # have published our generation and committed its own under a new owner.
        if dirty and s["seq"] == committed_seq:
            self._publish(db, s, recovery=recovery)
        db.commit()

    def expected_records(self, state, db=None):
        """Keep a committed legacy generation byte-exact, including its hook digests."""
        return self._render_records(state, db, dumps(state))

    def _render_records(self, state, db, serialized):
        if r"\r" in serialized:
            if db is None:
                with self.connect() as db:
                    return self._render_records(state, db, serialized)
            # 0.1.0 discarded standalone CR. Only the four stored digests for
            # this exact revision can select the old renderer, never disk edits.
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='projections'"
            ).fetchone():
                known = dict(db.execute("SELECT filename,sha FROM projections WHERE run=?", (state["id"],)))
                legacy = project(state, legacy_cr=True)
                if all(known.get(name) == digest(data) for name, data in legacy.items()):
                    return legacy
        return project(state)

    def verify(self, state, db=None):
        return self._verify_records(state["id"], self.expected_records(state, db))

    def _verify_records(self, name, records):
        path = self.directory(name)
        hashes, errors = {}, []
        for filename, expected in records.items():
            target = safe(path, filename)
            try:
                require(
                    _projection_exists(target),
                    "投影文件缺失或为硬链接 · " + filename + "，请检查后 recover --preserve",
                )
                with target.open("r+b") as f:
                    raw = f.read()
                if raw != expected.encode("utf-8"):
                    errors.append(filename)
                hashes[filename] = digest(raw)
            except OSError:
                errors.append(filename)
        require(
            not errors,
            "四文件缺失、不可写或内容冲突："
            + "、".join(errors)
            + "。请先检查变更，再运行 recover --preserve",
        )
        return hashes

    def repair(self, name, owner, *, expect=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            s, _, bound = self._load(db, name, expect=expect)
            require(not bound or bound == owner, "只有绑定的主会话可以恢复投影")
            backup = self._publish(db, s, preserve=True)
            if self.user and bound and not self.routed(bound):
                user_routes.register(self.root, bound)
                require(self.routed(bound), "用户会话索引有冲突，检查任务根目录")
                # A lost route creates a gap. Old tool receipts cannot prove a repair.
                db.execute(
                    "DELETE FROM receipts WHERE run=? AND event IN ('PreToolUse','PostToolUse')",
                    (name,),
                )
            db.commit()
            return backup

    @contextmanager
    def edit(
        self,
        name,
        *,
        owner=None,
        worker=False,
        binding=False,
        takeover=False,
        restore=False,
        expect=None,
        recovery=None,
        defer_projection=False,
    ):
        """Unless worker, callers must be the bound controller or explicitly rebind.

        Callers perform role-specific checks on worker updates in the coordinator.
        On exceptions SQLite rolls back uncommitted rows on close.
        A controller can defer pending recovery until its checks succeed. In that
        case it gets no hashes. Hooks always need verified entry-generation bytes.
        """
        from . import model

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            s, dirty, bound = self._load(db, name, expect=expect)
            prior = {}
            # SQLite rollback cannot undo a projection already replaced on disk.
            if binding or takeover:
                require(s["phase"] not in model.TERMINAL, "已结束任务无需重新绑定")
                require(owner, "请在当前主会话中重新绑定")
                require(owner != bound, "已经绑定本会话")
                require(not bound or takeover, "存在先前绑定。确认旧主会话已停止后使用 --takeover")
                require(not self.lookup(owner, db), "目标会话已有绑定")
                prior = self._pending(None, owner)
            elif not worker:
                require(bound == owner, "请在已绑定的主会话操作，或显式执行 bind")
            elif bound != owner:
                recovery = None  # A worker report is not a controller recovery command.
            if restore:
                require(takeover, "接管恢复需要空闲的目标主线程")
            deferred = defer_projection and (restore or dirty)
            if not deferred and (restore or dirty):
                self._publish(db, s, preserve=restore, recovery=recovery)
            before = dumps(s)
            try:
                hashes = (
                    None if deferred else self._verify_records(name, self._render_records(s, db, before))
                )
            except (ValueError, OSError) as exc:
                if binding and takeover and not restore:
                    raise SwarmError(
                        "接管前核对四文件差异，确认后用 bind --takeover --preserve 并提供依据"
                    ) from exc
                raise
            version = s["plan"]["version"]
            pending = self._pending(name, bound)
            fresh = self._unhandled(db, pending, acknowledge=True)
            if fresh:
                self._record_fault(
                    db,
                    name,
                    bound,
                    "控制库不可用，回执未核实",
                    boundary=bool({"boundary", "compact"} & set(fresh.values())),
                    compact="compact" in fresh.values(),
                )
            if self.overlay_fault(db, s, pending=pending):
                db.execute("DELETE FROM hook_faults WHERE run=?", (name,))
                db.execute(SESSION_FAULTS)
                boundary = db.execute(
                    "SELECT compact FROM hook_session_faults WHERE run=?", (name,)
                ).fetchone()
                db.execute("DELETE FROM hook_session_faults WHERE run=?", (name,))
                if s["phase"] not in model.TERMINAL:
                    if boundary and (boundary[0] or s.get("compacting") or s.get("awaiting_readback")):
                        s.setdefault("compact_error", "压缩期间主会话回读失败，请重新核对完整压缩过程")
                    s["gates"]["persistent"] = "unknown"
                    reason = s["gates"]["issues"][0]
                    model.event(s, "hook_failure", reason)
                    model.pause(s, reason, self.directory(name))
            yield s, db, hashes, bound
            if prior:
                require(self.lookup(owner, db) == name, "请核对新会话的任务绑定")
                self._unhandled(db, prior, acknowledge=True)
            if deferred:
                # Only the original committed generation may reach disk before commit.
                self._publish(db, json.loads(before), preserve=restore, recovery=recovery)
            changed = dumps(s) != before
            if changed:
                s["seq"] += 1
                s["updated_at"] = now()
                if version != s["plan"]["version"]:
                    db.execute(
                        "INSERT INTO archive VALUES (?,?,?)", (name, s["plan"]["version"], dumps(s["plan"]))
                    )
                raw = dumps(s)
                db.execute(
                    "UPDATE runs SET body=?, dirty=1, checksum=? WHERE name=?", (raw, digest(raw), name)
                )
            require(
                not self._pending(name, bound).keys() - pending.keys(),
                "操作期间回读失败，暂停并核实门禁后重试",
            )
            retired = self.user and bound and self.lookup(bound, db) != name
            db.commit()
            if retired:
                self._retire_route(db, bound)
            self._retire(pending | prior)
            if changed:
                self._flush(db, name, s["seq"], recovery=recovery)

    def _retire_route(self, db, owner):
        try:
            db.execute("BEGIN IMMEDIATE")
            if not self.lookup(owner, db):
                user_routes.forget(self.root, owner)
        except (OSError, ValueError, sqlite3.Error):
            # The owner change already committed. Leftover markers cannot bind.
            pass
        finally:
            db.rollback()

    def bind(self, db, name, owner, *, preserve_receipts=False):
        require(not owner or self.lookup(owner, db) in (None, name), "目标会话已有绑定")
        if self.user:
            user_routes.register(self.root, owner)
        db.execute("UPDATE runs SET owner=? WHERE name=?", (owner, name))
        if owner is None and preserve_receipts:
            return  # A terminal run cannot be rebound. Keep its historical evidence.
        # Stop receipts are historical evidence, never authorization for a new dispatch.
        db.execute("DELETE FROM receipts WHERE run=? AND event NOT IN ('SubagentStop', 'stop')", (name,))

    def log_hook(self, db, s, hashes, event, subject, *, stamp=None):
        # Independent DSH tools can reach the bridge out of launch order.
        # Count that read but do not move the latest evidence back in time.
        if (
            stamp
            and db.execute(
                "UPDATE receipts SET count=count+1 WHERE run=? AND event=? AND subject=? AND at>?",
                (s["id"], event, subject, stamp),
            ).rowcount
        ):
            return
        db.execute(
            """INSERT INTO receipts VALUES(?,?,?,?,?,?,1)
                   ON CONFLICT(run,event,subject) DO UPDATE SET
                   at=excluded.at,seq=excluded.seq,record_hash=excluded.record_hash,count=count+1""",
            (s["id"], event, subject, stamp or now(), s["seq"], digest(dumps(hashes))),
        )

    def _fault_folder(self, owner):
        return safe(self.root, self.base.name + "/hook-failures/" + digest(owner)[:32])

    def defer_fault(self, name, owner, *, boundary, compact):
        """The ledger is busy. An empty file can only veto, never certify an event."""
        # A path failure during initial lookup must not bootstrap an unrelated project.
        info = safe(self.root, self.base.name + "/control.sqlite3").lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "控制库路径异常")
        folder = self._fault_folder(owner)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        scope = digest(name)[:32] if name else "unknown"
        mode = "compact" if boundary and compact else "boundary" if boundary else "ordinary"
        path = safe(folder, f"{scope}.{mode}.{secrets.token_hex(12)}")
        with path.open("xb") as stream:
            os.fsync(stream.fileno())

    def _pending(self, name, owner):
        if not owner:
            return {}
        folder = self._fault_folder(owner)
        try:
            names = os.listdir(folder)
        except FileNotFoundError:
            return {}
        scope = rf"(?:{digest(name)[:32]}|unknown)" if name else "unknown"
        pending = {}
        for filename in names:
            match = re.fullmatch(rf"{scope}\.(ordinary|boundary|compact)\.[0-9a-f]{{24}}", filename)
            if match:
                marker = safe(folder, filename)
                pending[marker] = match[1]
        return pending

    @staticmethod
    def _unhandled(db, pending, *, acknowledge=False):
        """Commit marker identities together with the pause, before attempting unlink."""
        if not pending:
            return {}
        if acknowledge:
            db.execute(MARKER_ACKS)
        elif not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='hook_marker_acks'"
        ).fetchone():
            return pending
        groups = {}
        fresh = {}
        for marker, mode in pending.items():
            try:
                info = marker.lstat()
            except FileNotFoundError:
                # Only a committed acknowledgement proves another writer handled it.
                info = None
            if info and not (stat.S_ISREG(info.st_mode) and info.st_size == 0 and info.st_nlink == 1):
                fresh[marker] = mode  # Never acknowledge an unexpected directory or user file.
                continue
            scope = digest(marker.parent.name + "/" + marker.name.partition(".")[0])
            groups.setdefault(scope, {})[digest(marker.name)] = marker
        for scope, current in groups.items():
            row = db.execute("SELECT tokens FROM hook_marker_acks WHERE scope=?", (scope,)).fetchone()
            seen = set(json.loads(row[0])) if row else set()
            for token in current.keys() - seen:
                marker = current[token]
                fresh[marker] = pending[marker]
            if acknowledge and current.keys() != seen:
                # Each scope was scanned in full. Retain every surviving token,
                # replacing the previous snapshot instead of accumulating history.
                db.execute(
                    "INSERT OR REPLACE INTO hook_marker_acks VALUES(?,?)", (scope, dumps(sorted(current)))
                )
        return fresh

    @staticmethod
    def _retire(pending):
        # Only remove files after the transaction that handled them commits.
        for marker in pending:
            try:
                info = marker.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_size == 0 and info.st_nlink == 1:
                    marker.unlink()
            except OSError:
                pass  # A later writer can retry without duplicating the pause.

    def log_fault(self, name, owner, event, *, boundary=False, compact=False):
        """Latch failed readback without overwriting the conflicting projections."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.lookup(owner, db) != name:
                return
            self._record_fault(db, name, owner, event, boundary=boundary, compact=compact)
            db.commit()

    @staticmethod
    def _record_fault(db, name, owner, event, *, boundary, compact):
        db.execute(FAULTS)
        db.execute(
            """INSERT INTO hook_faults VALUES(?,?,?,1)
               ON CONFLICT(run) DO UPDATE SET
               event=excluded.event,at=excluded.at,count=count+1""",
            (name, event, now()),
        )
        if boundary:
            db.execute(SESSION_FAULTS)
            db.execute(
                """INSERT INTO hook_session_faults VALUES(?,?)
                   ON CONFLICT(run) DO UPDATE SET compact=max(compact,excluded.compact)""",
                (name, compact),
            )
        db.execute(
            "DELETE FROM receipts WHERE run=? AND subject=? AND event IN ('PreToolUse','PostToolUse')",
            (name, owner),
        )

    def overlay_fault(self, db, s, *, pending=None):
        if pending is None:
            owner = db.execute("SELECT owner FROM runs WHERE name=?", (s["id"],)).fetchone()[0]
            if self._unhandled(db, self._pending(s["id"], owner)):
                s["gates"].update(hooks="blocked", issues=["控制库不可用时回读失败，请核对四文件和门禁"])
                return True
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='hook_faults'"
        ).fetchone():
            return False
        fault = db.execute("SELECT event,at,count FROM hook_faults WHERE run=?", (s["id"],)).fetchone()
        if fault:
            event, at, count = fault
            s["gates"].update(
                hooks="blocked",
                issues=[f"回读故障 {count} 次 · 最近 {event} · {at} · 核对四份记录后复核门禁"],
            )
        return bool(fault)

    def receipts(self, name, db=None):
        if db is None:
            with self.connect() as conn:
                return self.receipts(name, conn)
        return [
            dict(zip(("event", "subject", "at", "seq", "record_hash", "count"), row, strict=True))
            for row in db.execute(
                "SELECT event,subject,at,seq,record_hash,count FROM receipts WHERE run=? ORDER BY at",
                (name,),
            )
        ]

    def plans(self, name):
        with self.connect() as db:
            return [
                json.loads(r[0])
                for r in db.execute("SELECT plan FROM archive WHERE run=? ORDER BY rowid", (name,))
            ]
