"""Route user hooks by workspace and Codex's shared parent session identifier."""

from __future__ import annotations

import os
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import stat

from . import hooks
from .common import digest, require, safe

BASE = ".swarm-it-user"


@contextmanager
def binding_lock(root, owner):
    """Cover the other-ledger check through commit. Neither ledger need exist yet."""
    busy = "A session binding is in progress in this workspace. Check the entry point before retrying"
    if os.name != "nt":
        import fcntl
        import time

        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            deadline = time.monotonic() + 5
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    require(time.monotonic() < deadline, busy)
                    time.sleep(0.02)
            yield
        finally:
            os.close(fd)
        return

    import ctypes
    from ctypes import wintypes

    # Both installed entrypoints use the resolved workspace, irrespective of
    # which skill or ledger is present. No stale lock file after process exit.
    name = "Local\\SWARM_IT.bind." + digest(os.path.normcase(str(root)) + "\0" + owner)
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    api.CreateMutexW.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    api.WaitForSingleObject.restype = wintypes.DWORD
    api.ReleaseMutex.argtypes = api.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = api.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # WAIT_ABANDONED also grants ownership. Recheck both ledgers in either case.
        result = api.WaitForSingleObject(handle, 5000)
        if result == 0xFFFFFFFF:
            raise ctypes.WinError(ctypes.get_last_error())
        require(result in (0, 0x80), busy)
        try:
            yield
        finally:
            api.ReleaseMutex(handle)
    finally:
        api.CloseHandle(handle)


def _index(root, owner, folder):
    # A non-secret, empty index. Never read paths from a project-controlled marker.
    scope = "\0".join(os.path.normcase(str(p)) for p in (hooks.codex_home(), root))
    return safe(root, BASE + "/" + folder + "/" + digest(scope + "\0" + owner))


def _regular(path):
    info = path.lstat()
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_size == 0
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _indexes(root, owner):
    # A second sentinel distinguishes a missing index from an unrelated session.
    return _index(root, owner, "bindings"), _index(root, owner, "sessions")


def register(root, owner):
    """Publish before commit. A marker alone cannot authorize an event."""
    if not owner:
        return
    for marker in _indexes(root, owner):
        marker.parent.mkdir(mode=0o700, exist_ok=True)
        try:
            with marker.open("xb"):
                pass
        except FileExistsError:
            require(_regular(marker), "Invalid session index. Binding paused")


def forget(root, owner):
    """Called after commit, under a new write lock and a fresh ownership check."""
    for marker in _indexes(root, owner):
        try:
            if _regular(marker):
                marker.unlink()
        except FileNotFoundError:
            continue


def bound(root, owner, *, user):
    """Probe just the other ledger's owner with no SQLite creation or recovery."""
    base = BASE if user else ".swarm-it"
    path = safe(root, base + "/control.sqlite3")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Invalid control database path")
    for suffix in ("-journal", "-wal", "-shm"):
        safe(root, base + "/control.sqlite3" + suffix)
    with path.open("rb") as stream:
        header = stream.read(20)
        require(
            header[:16] == b"SQLite format 3\0" and header[18:] == b"\x01\x01",
            "Invalid format in the other run database",
        )
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        return db.execute("SELECT 1 FROM runs WHERE owner=?", (owner,)).fetchone() is not None


def other_scope(root, owner, *, user):
    if not owner:
        return False
    if user:
        # Legacy project hooks can also receive events under the project root.
        return any(
            bound(p, owner, user=False)
            for p in (root, *root.parents)
            if p == root or (p / ".codex/hooks.json").is_file()
        )
    return any(bound(p, owner, user=True) for p in candidates(root, owner))


def _indexed(cwd, owner):
    for root in (cwd, *cwd.parents):
        try:
            (root / BASE).lstat()
        except OSError:
            continue
        checks = []
        for folder in ("bindings", "sessions"):
            try:
                checks.append(_regular(_index(root, owner, folder)))
            except (OSError, ValueError):
                # A valid counterpart still identifies a damaged binding.
                continue
        if checks:
            yield root, checks == [True, True]


def candidates(cwd, owner):
    for root, valid in _indexed(cwd, owner):
        require(valid, "The current session index is corrupt")
        yield root


def route(cwd, owner):
    found = list(candidates(cwd, owner))
    if len(found) > 1:
        # Includes historical markers after takeover or unbind.
        found = [p for p in found if bound(p, owner, user=True)]
    require(len(found) <= 1, "This session has multiple user bindings. Check the run directory first")
    return found[0] if found else None


def _latch(cwd, owner, event):
    """Fail closed on both sides of a nested conflict even after one root goes away."""
    from .store import Store

    for root, _ in _indexed(cwd, owner):
        try:
            if not bound(root, owner, user=True):
                continue
            current = Store(root, user=True, timeout=0.2)
            name = current.lookup(owner)
            if name:
                current.log_fault(name, owner, event, boundary=True, compact=event == "PostCompact")
        except (OSError, ValueError, sqlite3.Error):
            continue


def _explicit(payload, home):
    # When duplicate names suppress implicit injection, an explicit leading
    # command can still select the exact trusted user skill. Do not echo the prompt.
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or prompt.split(maxsplit=1)[:1] != ["$swarm-it"]:
        return {}
    skill = hooks.user_entry(home).parent.parent / "SKILL.md"
    return hooks._response(
        "UserPromptSubmit",
        context="The user explicitly requested $swarm-it. Keep the current entry point if the run is "
        "bound, a path was selected, or the skill instructions are loaded. "
        f"Otherwise, read the entire user skill at {skill} and follow its instructions. "
        "Resolve scripts/swarm.py from the selected directory. Keep this session's working "
        "directory and use a single entry point and run database.",
    )


def handle(home, payload, callback):
    """Unbound sessions are silent except for explicit $swarm-it requests."""
    home = Path(home).resolve(strict=True)
    if not hooks.installed_user() or home != hooks.codex_home():
        raise ValueError("The user hook installation does not match CODEX_HOME")
    if not isinstance(payload, dict):
        return {}
    name = payload.get("hook_event_name")
    session = payload.get("session_id")
    raw = payload.get("cwd")
    if not (
        name in hooks.EVENTS
        and isinstance(session, str)
        and session.isprintable()
        and 0 < len(session) <= 512
        and isinstance(raw, str)
        and raw
    ):
        return {}
    cwd = Path.cwd()
    # Never follow a hook payload into another directory or a network share.
    if os.name == "nt" and raw.startswith("\\\\?\\"):
        raw = raw[4:]
    if Path(raw) != cwd or str(cwd).startswith(("\\\\", "//")):
        return {}
    try:
        owner = digest(session)
        root = route(cwd.resolve(strict=True), owner)
        if root and other_scope(root, owner, user=True):
            raise ValueError("The project installation has already bound this session")
    except (ValueError, OSError, sqlite3.Error):
        _latch(cwd, owner, name)
        return hooks.failure(name, payload.get("tool_name"))
    if root is None:
        return _explicit(payload, home) if name == "UserPromptSubmit" else {}
    return hooks.handle(root, dict(payload, cwd=str(cwd)), callback)
