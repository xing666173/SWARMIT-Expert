#!/usr/bin/env python3
"""Read-only regression check of Codex discovery and a SWARM_IT run's receipts.

No turns, synthetic events, trust edits, state repair, or preflight mutations.
The installed target's Python code is never imported.
"""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "swarm-it" / "scripts"))

from swarm_it import codex, hooks, model, records, user_routes
from swarm_it.common import SwarmError, age, digest, dumps, require, safe, slug
from swarm_it.runtime import compact_gap, missing_stops, missing_tools, relevant_receipt
from swarm_it.store import Store, principal


@contextmanager
def _reader(store):
    """Pin the ledger while reading projections. Never load a write connection."""
    require(
        store.db.is_file() and store.db.stat().st_nlink == 1,
        "No standalone run database found. Initialize a run in the target project first",
    )
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = safe(store.root, f"{store.base.name}/{store.db.name}{suffix}")
        require(
            not sidecar.exists(),
            "The run database is being written or a journal needs recovery. Wait for writes to finish and retry",
        )
    # Even mode=ro may create -wal and -shm files. SWARM_IT uses rollback
    # journaling, identified by the database header's write/read versions.
    with store.db.open("rb") as source:
        require(
            source.read(20)[18:20] == b"\x01\x01",
            "Unexpected journal format. Check the original run database",
        )
    with closing(sqlite3.connect(store.db.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


def _read_ledger(root: Path, run, *, user=False):
    store = Store(root, user=user)
    with _reader(store) as db:
        name = slug(run) if run else store.lookup(principal(), db)
        require(name, "This thread has no binding. Specify --run <run-id>")
        state, dirty, owner = store._load(db, name)
        if store.overlay_fault(db, state):
            raise SwarmError(
                "An unresolved hook readback failure remains. Verify and recover all four records before retrying"
            )
        receipts = store.receipts(name, db)
        expected = store.expected_records(state, db)
        directory = store.directory(name)
        files = {}
        for filename in records.NAMES:
            try:
                target = safe(directory, filename)
                valid = target.is_file() and target.stat().st_nlink == 1
                raw = target.read_bytes() if valid else None
                files[filename] = digest(raw) if raw == expected[filename].encode("utf-8") else None
            except (OSError, ValueError):
                files[filename] = None
        return state, dirty, owner, receipts, files


def local(root: Path, run=None, *, user=False) -> dict:
    """Read existing state and summarize it without echoing IDs, prompts or paths."""
    state, dirty, owner, receipts, files = _read_ledger(root, run, user=user)
    errors, pending = [], []
    if user and owner:
        workspace = Path(root).resolve(strict=True)
        if user_routes.other_scope(workspace, owner, user=True):
            errors.append(
                "The main session is also bound to the project installation. Check both entry points and resolve the conflict safely"
            )
        try:
            routed = user_routes.route(workspace, owner)
        except ValueError:
            errors.append(
                "The user session index has a conflict or is corrupt. Check bindings in the working directory and its parents"
            )
            routed = None
        if routed != workspace:
            errors.append(
                "The user session index is missing or invalid. Check the original working directory and CODEX_HOME. In the bound main thread, run "
                "--run <run-id> recover --preserve and recheck the receipts"
            )
    if dirty:
        errors.append(
            "Projection writes are incomplete. Preserve the files and investigate the interruption before using recover --preserve if needed"
        )
    if not all(files.values()):
        errors.append(
            "One or more of the four records are missing, linked incorrectly or inconsistent. Save the differences before using recover --preserve if needed"
        )
    history_only = not owner and state["phase"] in model.TERMINAL
    if history_only:
        pending.append(
            "The run ended and its binding was removed. Historical receipts cannot identify main and child threads. Use them for reference only"
        )
    elif not owner:
        errors.append("The run has no main session binding. Check bind in the corresponding Codex session")
    elif principal() != owner:
        pending.append(
            "This terminal cannot confirm the main thread's identity. Check identify in the bound Codex main session"
        )
    if gap := compact_gap(state):
        errors.append(gap)
    current = digest(dumps(files)) if not dirty and all(files.values()) else None
    missing = set(missing_tools(state, receipts, owner)) if owner else set()
    events = {}
    for event in hooks.EVENTS:
        rows = [r for r in receipts if r["event"] == event]
        main = [r for r in rows if owner and r["subject"] == owner]
        children = [r for r in rows if owner and r["subject"] != owner]
        # Child tool observations cannot satisfy a parent's recent tool check.
        relevant = [r for r in rows if relevant_receipt(r, owner)]
        verified = False
        for r in rows:
            valid = (
                type(r["count"]) is int
                and r["count"] > 0
                and type(r["seq"]) is int
                and 1 <= r["seq"] <= state["seq"]
                and re.fullmatch("[0-9a-f]{64}", r["record_hash"])
                and re.fullmatch("[0-9a-f]{64}", r["subject"])
                and age(r["at"]) != float("inf")
            )
            if not valid:
                errors.append(f"Invalid {event} receipt fields. Check the run database and system clock")
            if current and r["seq"] == state["seq"]:
                if r["record_hash"] != current:
                    errors.append(
                        f"Conflicting digests for the four records at the same sequence number for {event}"
                    )
                elif valid and r in relevant:
                    verified = True
        latest = max(relevant if owner else rows, key=lambda r: (r["seq"], r["at"]), default=None)
        if not latest:
            evidence = "Not observed" if not rows else "No receipt for expected thread"
        elif not owner:
            evidence = "Historical receipt (unknown attribution)"
        elif verified:
            evidence = "Current readback"
        elif latest["seq"] < state["seq"]:
            evidence = "Historical readback"
        else:
            evidence = "Unverified"
        if event in missing:
            pending.append(
                f"No recent main-thread {event} in this session. Run verify normally in the bound session and recheck"
            )
        events[event] = {
            "evidence": evidence,
            "main": sum(r["count"] for r in main),
            "child": sum(r["count"] for r in children),
            "unattributed": 0 if owner else sum(r["count"] for r in rows),
            "seq": latest["seq"] if latest else None,
            "at": latest["at"] if latest else None,
        }
    if not history_only and any(not item["seq"] for item in events.values()):
        pending.append(
            "Some events lack receipts for the expected thread. Recheck after the corresponding actions occur naturally. No need to trigger a permission request"
        )
    post = events["PostCompact"]["seq"]
    if owner and post and not compact_gap(state) and state.get("compact_trigger_seq") != post:
        pending.append("Missing matching triggers before and after this compaction. Check the host events")
    # bind retains historical SubagentStop evidence. It cannot stand in for
    # another worker, a later start, or new work on a previously idle worker.
    starts = {r["subject"]: r for r in receipts if r["event"] == "SubagentStart"}
    stops = {r["subject"]: r for r in receipts if r["event"] == "SubagentStop"}
    waiting = {
        who
        for who, start in starts.items()
        if not (stop := stops.get(who))
        or stop["seq"] < start["seq"]
        or (stop["at"], stop["seq"]) <= (start["at"], start["seq"])
    }
    if waiting:
        pending.append(
            f"Child threads missing matching stop receipts: {len(waiting)}. Check after they finish normally. Earlier stop records do not count"
        )
    for row in missing_stops(state, receipts):
        # Only the individual IDs have a 48-character limit.
        key = f"{slug(row['task'])}-{slug(row['variant'])}-{int(row['round'])}"
        pending.append(
            f"{key} has no stop receipt since dispatch for this round. Check the native thread status"
        )
    if not history_only and not any(item["evidence"] == "Current readback" for item in events.values()):
        pending.append(
            "No receipt matches the current sequence number of the four records. After a state change, wait for the next normal readback"
        )
    return {
        "run": state["id"],
        "seq": state["seq"],
        "phase": slug(state["phase"]),
        "confirmed": bool(state["confirmed"]),
        "bound": bool(owner),
        "files": {k: v is not None for k, v in files.items()},
        "events": events,
        "errors": errors,
        "pending": pending,
    }


def check(root, run=None, *, user=False) -> dict:
    """Use discovery, not the state-changing preflight command."""
    root = Path(root).resolve(strict=True)
    registration = codex.inspect(root, user_home=hooks.codex_home()) if user else codex.inspect(root)
    errors = list(registration["errors"])
    ledger = None
    pending = []
    try:
        ledger = local(root, run, user=user)
        errors.extend(ledger["errors"])
        pending.extend(ledger["pending"])
    except (KeyError, OSError, TypeError, sqlite3.Error, OverflowError, ValueError) as exc:
        # Database contents and error messages from SQLite may be user-controlled.
        errors.append(
            str(exc)
            if isinstance(exc, SwarmError)
            else "Read-only verification failed. Check the run database, run ID and software version"
        )
    if not registration["ok"]:
        errors.append(
            "The host has not confirmed user registration and trust. Check CODEX_HOME and policy, then ask the user to review Hooks in desktop settings"
            if user
            else "The host has not confirmed full registration and trust. Check the project path and personal or organizational policy, then ask the user to review /hooks"
        )
    return {
        "code": 2 if errors else 3 if pending else 0,
        **({"scope": "user"} if user else {}),
        "registration": registration,
        "ledger": ledger,
        "errors": errors,
        "pending": pending,
        "boundary": "Local receipts let you check the records. Use the Codex UI or native hook/completed logs to confirm the source and model readback.",
    }


def render(report):
    reg = report["registration"]
    ledger = report["ledger"]
    label = {0: "All events observed", 2: "Blocked", 3: "Pending observation"}[report["code"]]
    print(f"SWARM_IT host verification · {label}")
    scope = "user" if report.get("scope") == "user" else "project"
    print(
        f"Codex CLI {reg['version'] or 'unknown'} · {scope} skill {'discovered' if reg['skill'] else 'unverified'}"
    )
    if ledger:
        print(f"Run {ledger['run']} · sequence {ledger['seq']} · phase {ledger['phase']}")
        print("  ".join(f"{name} {'matches' if ok else 'invalid'}" for name, ok in ledger["files"].items()))
    print(
        "Event | Registration | Readback | Main / child / unattributed counts | Sequence | Latest receipt UTC"
    )
    for event in hooks.EVENTS:
        status = reg["hooks"].get(event, {})
        if status.get("ok"):
            installation = "trusted"
        elif not status.get("count"):
            installation = "not found" if status else "unverified"
        elif status["count"] > 1:
            installation = "duplicate"
        elif not status.get("enabled"):
            installation = "disabled"
        elif not status.get("matches"):
            installation = "definition or source mismatch"
        else:
            installation = {"untrusted": "untrusted", "modified": "changed"}.get(
                status["trust"], "pending verification"
            )
        row = ledger["events"][event] if ledger else None
        detail = (
            (
                f"{row['evidence']} | {row['main']} / {row['child']} / {row['unattributed']} | "
                f"{row['seq'] or '—'} | {row['at'] or '—'}"
            )
            if row
            else "unreadable"
        )
        print(f"{event} | {installation} | {detail}")
    for problem in report["errors"]:
        print("Blocked ·", problem)
    for note in report["pending"]:
        print("Pending ·", note)
    print(report["boundary"])


def main():
    parser = argparse.ArgumentParser(
        description="Check actual Codex registrations and existing receipts in read-only mode without starting a session or simulating events"
    )
    parser.add_argument("--root", type=Path, required=True, help="Working directory for the run")
    parser.add_argument(
        "--user",
        action="store_true",
        help="Check the user installation and .swarm-it-user records in the working directory",
    )
    parser.add_argument(
        "--run", help="Existing run ID. Defaults to the run bound to the current main thread"
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON results")
    args = parser.parse_args()
    try:
        report = check(args.root, args.run, user=args.user)
    except (OSError, ValueError):
        parser.error(
            "Check the working directory and CODEX_HOME"
            if args.user
            else "Cannot read the target project directory"
        )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        render(report)
    return report["code"]


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
