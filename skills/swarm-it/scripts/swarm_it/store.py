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


def principal(session=None):
    """Keep platform IDs out of Markdown, dashboard and diagnostic output."""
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
        "Invalid generated file or hard link · " + target.name,
    )
    return True


def _projection_bytes(target):
    if not _projection_exists(target):
        return None
    return target.read_bytes()


class Store:
    def __init__(self, root, *, timeout=5, user=False):
        self.root = Path(root).resolve(strict=True)
        self.user = user
        self.base = safe(self.root, user_routes.BASE if user else ".swarm-it")
        self.db = safe(self.root, self.base.name + "/control.sqlite3")
        self.timeout = timeout

    def directory(self, name):
        return safe(self.root, self.base.name + "/runs/" + slug(name))

    def routed(self, owner):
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
        require(create or self.db.is_file(), "The project has not been initialized")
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
                "Invalid control database path",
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
        name = state["id"]
        path = self.directory(name)
        with self.connect(create=True) as db:
            db.execute("BEGIN IMMEDIATE")
            require(
                not self.lookup(owner, db),
                "This session is bound to another run. Finish it or explicitly unbind it first",
            )
            require(
                not path.exists() and not db.execute("SELECT 1 FROM runs WHERE name=?", (name,)).fetchone(),
                "The run directory or ID already exists",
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
        require(row and row[0] == name, "Run not found. Check the spelling and case of the ID")
        require(digest(row[1]) == row[4], "State checksum failed. Restore a backup")
        state = json.loads(row[1])
        require(state["id"] == name and state["schema"] == 1, "Run ID or storage schema mismatch")
        require(
            expect is None or expect == state["seq"],
            "State has changed. Check the current state before retrying",
        )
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
                require(owner == first_owner, "The run was rebound. Check the current session")
                if not dirty:
                    if verify:
                        self.verify(state, db)
                    self.overlay_fault(db, state)
                    return state, owner, self.receipts(name, db)
            remaining = deadline - time.monotonic()
            require(
                remaining > 0,
                "The four records are out of sync. Release any file locks, run verify, then check status",
            )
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
            require(
                hook_owner is None or hook_owner == bound, "The run was rebound. Check the current session"
            )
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
                    "External edits detected after an interruption. Use verify or "
                    "recover --preserve to review changes and backups",
                )
                if backup is None:
                    backup = safe(path, "backups/" + secrets.token_hex(8))
                    backup.mkdir(mode=0o700, parents=True, exist_ok=False)
                atomic(backup / filename, existing, expected=None)
        for filename, existing in changes.items():
            target = safe(path, filename)
            require(
                _projection_bytes(target) == existing,
                "Generated file changed during recovery. Check it again · " + filename,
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
                    "Generated file is missing or is a hard link · "
                    + filename
                    + ". Check it before running recover --preserve",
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
            "Missing, unwritable, or conflicting records · "
            + ", ".join(errors)
            + ". Review the changes before running recover --preserve",
        )
        return hashes

    def repair(self, name, owner, *, expect=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            s, _, bound = self._load(db, name, expect=expect)
            require(
                not bound or bound == owner, "Only the bound main session can restore the generated files"
            )
            backup = self._publish(db, s, preserve=True)
            if self.user and bound and not self.routed(bound):
                user_routes.register(self.root, bound)
                require(
                    self.routed(bound), "Conflicting user session index. Check the run's root directory"
                )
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
                require(s["phase"] not in model.TERMINAL, "A completed run does not need a new binding")
                require(owner, "Rebind from the main Codex session")
                require(owner != bound, "The run is already bound to this session")
                require(
                    not bound or takeover,
                    "A previous binding exists. Confirm the previous main "
                    "session has stopped before using --takeover",
                )
                require(not self.lookup(owner, db), "The target session is already bound")
                prior = self._pending(None, owner)
            elif not worker:
                require(bound == owner, "Use the bound main session or run bind explicitly")
            elif bound != owner:
                recovery = None  # A worker report is not a controller recovery command.
            if restore:
                require(
                    takeover, "Recovery during takeover requires an idle main thread in the target session"
                )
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
                        "Review changes to all four files before takeover. Once confirmed, "
                        "run bind --takeover --preserve with evidence"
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
                    "Control database unavailable. Receipts are unverified",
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
                        s.setdefault(
                            "compact_error",
                            "Main session readback failed during compaction. Check "
                            "the entire compaction sequence again",
                        )
                    s["gates"]["persistent"] = "unknown"
                    reason = s["gates"]["issues"][0]
                    model.event(s, "hook_failure", reason)
                    model.pause(s, reason, self.directory(name))
            yield s, db, hashes, bound
            if prior:
                require(self.lookup(owner, db) == name, "Check the new session's run binding")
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
                "Readback failed during the operation. Pause and verify the gates before retrying",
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
        require(not owner or self.lookup(owner, db) in (None, name), "The target session is already bound")
        if self.user:
            user_routes.register(self.root, owner)
        db.execute("UPDATE runs SET owner=? WHERE name=?", (owner, name))
        if owner is None and preserve_receipts:
            return  # A terminal run cannot be rebound. Keep its historical evidence.
        # Stop receipts are historical evidence, never authorization for a new dispatch.
        db.execute("DELETE FROM receipts WHERE run=? AND event <> 'SubagentStop'", (name,))

    def log_hook(self, db, s, hashes, event, subject):
        db.execute(
            """INSERT INTO receipts VALUES(?,?,?,?,?,?,1)
                   ON CONFLICT(run,event,subject) DO UPDATE SET
                   at=excluded.at,seq=excluded.seq,record_hash=excluded.record_hash,count=count+1""",
            (s["id"], event, subject, now(), s["seq"], digest(dumps(hashes))),
        )

    def _fault_folder(self, owner):
        return safe(self.root, self.base.name + "/hook-failures/" + digest(owner)[:32])

    def defer_fault(self, name, owner, *, boundary, compact):
        """The ledger is busy. An empty file can only veto, never certify an event."""
        # A path failure during initial lookup must not bootstrap an unrelated project.
        info = safe(self.root, self.base.name + "/control.sqlite3").lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Invalid control database path")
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
                s["gates"].update(
                    hooks="blocked",
                    issues=[
                        "Readback failed while the control database was unavailable. "
                        "Check all four files and the gates"
                    ],
                )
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
                issues=[
                    f"Readback failures · {count} · Latest event {event} · {at} · "
                    "Check all four records, then recheck the gates"
                ],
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
