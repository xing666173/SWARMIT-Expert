"""Bounded, read-only wake-up hints for pulse. Never authorize or publish here."""

from __future__ import annotations

import sqlite3
from time import monotonic, sleep

from . import exchange, model, runtime
from .common import age, require
from .pulse import pulse

_POLL = 0.4
_PROBE = 1.0
_RECHECK = 5.0


def _token(db, name, owner):
    # A run's checksum covers seq even for changes without an appended event.
    # Other runs and routine hook receipts must not wake an idle controller.
    return db.execute(
        "SELECT checksum FROM runs WHERE name=? AND owner=? AND dirty=0", (name, owner)
    ).fetchone()


def _worker_receipts_only(state, advice):
    """Match the complete check list, never infer ownership from rendered text."""
    view = advice["coordination"]
    if any(c["status"] not in {"passed", "failed", "retired"} for c in view["corrections"]):
        return False
    ordinary = {
        (m["id"], m["recipient"])
        for m in exchange.messages(state)
        if m["status"] == "pending"
        and m["recipient"] != "main"
        and m.get("kind") in {"note", "feedback"}
        and m.get("files") == []
        and not (m.get("replaces") or m.get("correction") or m.get("source"))
    }
    return (
        bool(view["actions"])
        and all(
            a["priority"] == "normal" and a["kind"] == "receipt" and (a["id"], a["actor"]) in ordinary
            for a in view["actions"]
        )
        and advice["checks"] == list(exchange.checks(state, view))
    )


def _idle(store, db, name, owner, since):
    from .controller import diagram_issue

    db.execute("BEGIN")
    try:
        token = _token(db, name, owner)
        if not token:
            return None  # Leave rebind checks and interrupted publication to checked().
        state, _, _ = store._load(db, name)
        if state["phase"] != "active" or store.overlay_fault(db, state):
            return None
    finally:
        db.rollback()

    live = [row for row in model.current(state) if row["status"] in model.LIVE]
    home = store.directory(name)
    if not live or diagram_issue(state, home):
        return None
    # advise rechecks this generation, including projections, gates and files.
    advice = runtime.advise(state, home, store)
    if advice.get("state_changed") or advice["gate_issues"] or advice["ready"]:
        return None
    if advice["checks"] and not _worker_receipts_only(state, advice):
        return None
    if pulse({**state, **advice}, since)["changed"]:
        return None
    return token, state, live


def _unchanged(store, db, state, owner, token):
    name = state["id"]
    db.execute("BEGIN")
    try:
        return (
            _token(db, name, owner) == token
            and not store.overlay_fault(db, state)
            and runtime._current_hooks(state, owner, store.receipts(name, db))
        )
    finally:
        db.rollback()


def wait(store, name, owner, since, seconds):
    """Wait only on a current idle cursor. The caller always performs a fresh pulse."""
    require(type(seconds) in (float, int) and 0 <= seconds <= 120, "--wait 须为 0–120 秒")
    if not seconds:
        return
    require(owner, "pulse 仅限当前绑定主会话")
    require(since is not None, "--wait 需要上次 pulse 的 --since 游标")
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        with store.connect() as db:
            # Read data_version BEFORE the initial snapshot on the same connection.
            # A racing commit is then either in the snapshot or in the next probe.
            db.execute("PRAGMA busy_timeout=0")
            try:
                version = db.execute("PRAGMA data_version").fetchone()
                idle = _idle(store, db, name, owner, since)
                if not idle:
                    return
                token, state, live = idle
                probe = monotonic() + _PROBE
                # Board, files and routing can change without a DB commit.
                refresh = min(deadline, monotonic() + _RECHECK)
                while (remaining := refresh - monotonic()) > 0:
                    sleep(min(_POLL, remaining))  # No transaction held while sleeping.
                    if monotonic() >= refresh:
                        break
                    if any(runtime.is_stale(state, row) for row in live):
                        return
                    if age(state["gates"].get("persistent_at")) > runtime.FRESH_SECONDS:
                        return
                    current = db.execute("PRAGMA data_version").fetchone()
                    if current != version or monotonic() >= probe:
                        if not _unchanged(store, db, state, owner, token):
                            return
                        version = current
                        probe = monotonic() + _PROBE
            except sqlite3.OperationalError:
                # A writer may be committing. Use the controller's normal lock timeout.
                return
