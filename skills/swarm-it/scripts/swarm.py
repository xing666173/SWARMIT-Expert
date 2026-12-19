#!/usr/bin/env python3
"""SWARM_IT Codex CLI. Use Python 3.11+."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from swarm_it import __version__, hooks, user_routes


def parser():
    from swarm_it import participation

    floor = (
        f"Each confirmed version requires at least {participation.MINIMUM} distinct "
        "native subagents. Dispatch them in batches if needed."
    )
    p = argparse.ArgumentParser(description="SWARM_IT · Multi-agent task coordinator for Codex")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")
    p.add_argument("--run", help="Run ID. Defaults to the run bound to the current main session")
    p.add_argument(
        "--expect",
        type=int,
        help="Required state sequence number for writes. Reject the write if it differs",
    )
    p.add_argument(
        "--brief",
        action="store_true",
        help="Use before the subcommand for single-line JSON. The watch command and writes omit collaboration "
        "history. The status command shows only current progress and open messages",
    )
    cmds = p.add_subparsers(required=True, dest="command")

    def command(name, help, *args, flags=()):
        sub = cmds.add_parser(name, help=help, description=help)
        for field in args:
            sub.add_argument(field)
        for flag in flags:
            sub.add_argument("--" + flag, required=True)
        return sub

    command("identify", "Show the short anonymous ID for this thread")
    sub = command("discover", "Find local skills, plugins, capabilities, and alternatives", "query")
    sub.add_argument("--phase", choices=("plan", "task"), default="task")
    sub.add_argument("--search-root", type=Path, action="append")
    sub.add_argument("--limit", type=int, default=12)
    command("doctor", "Check what Codex discovered, including source, enabled state, and trust")
    command(
        "validate",
        "Validate the plan and dependencies and compute the plan fingerprint. Omit "
        f"clarifications or supply an empty list if none are needed. {floor}",
        "plan",
    )
    sub = command(
        "intake", "Create four records for a new request and defer the task diagram", flags=["goal"]
    )
    sub.add_argument("--stale-after", type=int, default=300, help="Seconds before a report is marked stale")
    sub = command(
        "init",
        "Create a run, four records, and a diagram for confirmation. "
        "Skip questions if the requirements are clear",
        "plan",
    )
    sub.add_argument(
        "--capacity",
        type=int,
        required=True,
        help="Current concurrency limit excluding the main thread. This "
        "may be below the minimum total agent count",
    )
    sub.add_argument("--stale-after", type=int, default=300, help="Seconds before a report is marked stale")
    command(
        "revise",
        "Submit a new version and preserve history. Clarifications "
        "are optional. Confirm the new diagram again",
        "plan",
        flags=["reason"],
    )
    command(
        "confirm",
        "Record explicit user confirmation of the current diagram and assignments",
        "fingerprint",
        flags=["evidence"],
    )
    sub = command("bind", "Change the session binding. Verify it before resuming", flags=["evidence"])
    sub.add_argument("--takeover", action="store_true")
    sub.add_argument(
        "--preserve",
        action="store_true",
        help="Back up conflicting generated files before takeover if "
        "the previous main session is unavailable",
    )
    command("unbind", "Unbind this session after the run ends or when no work is in progress")
    command(
        "persistent",
        "Record persistent mode based on a trusted host signal or user confirmation in this session",
        flags=["evidence"],
    ).add_argument("source", choices=("host", "user", "unknown", "off"))
    command("preflight", "Check registration, trust, readback, and board readiness before dispatch")
    command("status", "Show full status and the plan fingerprint")
    command("plans", "Show the archived design inputs for each round")
    command("receipts", "Show the latest four-file readback summary and total count for each event")
    command("verify", "Reread all four Markdown records and compare them with the expected output")
    command(
        "recover", "Back up conflicting files and rebuild the records from the transaction log"
    ).add_argument("--preserve", required=True, action="store_true")
    sub = command("board", "Start, inspect, or stop the local read-only board")
    sub.add_argument("action", choices=("serve", "start", "url", "stop"))
    sub.add_argument("--port", type=int, default=0)
    command("watch", "Check artifacts, blockers, stale reports, and scheduling suggestions for idle slots")
    command(
        "capacity", "Update the current host capacity without changing global settings", flags=["evidence"]
    ).add_argument("capacity", type=int)
    command("pause", "Ask active agents to pause at a safe checkpoint", flags=["reason"])
    command(
        "cancel",
        "Cancel and retain history after verifying that work stopped and external settings were restored",
        flags=["reason"],
    ).add_argument(
        "--stop-evidence",
        action="append",
        nargs=2,
        metavar=("KEY", "EVIDENCE"),
        help="For cancellation only, supply independent evidence of a stop for "
        "each submitted round missing a native stop receipt",
    )
    command("resume", "Recheck gates, receipts, and the current confirmed version", flags=["evidence"])
    command("finding", "Record a finding or constraint", "kind", "message")
    command(
        "config",
        "Record an external setting's original value or evidence of its restoration",
        "name",
        flags=["evidence"],
    ).add_argument("--restore", action="store_true")
    command(
        "reserve", "Create dispatch orders for as many ready candidates as available slots allow"
    ).add_argument("--slots", type=int, required=True, help="Subagent slots available for this batch")
    sub = command("start", f"Register a native agent that has started. {floor}", "key", "agent")
    sub.add_argument("--subject", help="ID returned by identify")
    sub.add_argument("--local", action="store_true", help=argparse.SUPPRESS)
    via = sub.add_mutually_exclusive_group()
    via.add_argument(
        "--via-message",
        dest="via",
        action="store_const",
        const="message",
        help="Register a message wake-up using an empty reservation only",
    )
    via.add_argument(
        "--via-followup",
        dest="via",
        action="store_const",
        const="followup",
        help="Register only with an explicit follow-up grant",
    )
    sub.add_argument(
        "--also",
        action="append",
        nargs=3,
        metavar=("KEY", "AGENT", "SUBJECT"),
        help="After collecting native IDs, repeat for other tasks to "
        "check all reservations and receipts together",
    )
    sub = command("report", "Report progress or acknowledge a pause", "key", flags=["current", "next"])
    sub.add_argument("--done", type=int)
    for field in ("blocker", "ack", "ack-id", "evidence"):
        sub.add_argument("--" + field)
    sub.add_argument("--hold", action="store_true")
    sub.add_argument("--file", action="append")
    sub = command(
        "send",
        "Log a traceable message from the current thread. Keep credentials out of the message",
        "sender",
        "recipient",
        "text",
    )
    sub.add_argument("--kind", choices=("note", "handoff", "feedback"), default="note")
    sub.add_argument("--file", action="append")
    sub.add_argument("--reply-to")
    sub.add_argument("--replace", help="ID of the rejected message to replace")
    command(
        "disposition",
        "Have the main agent verify the impact of a peer stopping work",
        "message",
        flags=["evidence"],
    )
    command(
        "inbox", "Show messages and corrections for this round. The main agent can inspect all rounds"
    ).add_argument("--all", action="store_true")
    sub = command(
        "receipt",
        "Accept or reject as the recipient. Supply a measured SHA-256 hash for each accepted file",
        "message",
    )
    verdict = sub.add_mutually_exclusive_group(required=True)
    verdict.add_argument("--accept", metavar="EVIDENCE")
    verdict.add_argument("--reject", metavar="REASON")
    sub.add_argument("--sha256", action="append")
    command(
        "correct", "Issue a correction and require acknowledgment", "key", flags=["instruction"]
    ).add_argument("--message", help="ID of the related rejected message")
    command(
        "submit",
        "Collect artifacts and hash the original files in the working directory",
        "key",
        flags=["evidence"],
    ).add_argument("--file", action="append", required=True)
    command(
        "stop",
        "Record an unexpected stop or dispatch failure verified by the main agent",
        "key",
        flags=["reason"],
    ).add_argument(
        "--not-started",
        action="store_true",
        help="Use only for an empty reservation after verifying launch failed and no "
        "agent started. Keep other start receipts in the batch",
    )
    command("audit", "Verify intermediate artifacts and checkpoints", "key", flags=["evidence"])
    sub = command("review", "Record an independent review result", "key", flags=["evidence"])
    sub.add_argument("verdict", choices=("pass", "fail"))
    sub.add_argument(
        "--also",
        action="append",
        nargs=2,
        metavar=("KEY", "EVIDENCE"),
        help="For pass only, repeat for additional passing rounds with separate evidence for each",
    )
    command(
        "retry", "Keep the failed round and create a new round for reassignment", "key", flags=["reason"]
    )
    command(
        "merge",
        "Record a merged variant and its sources. Dispatch and independent review are still required",
        flags=["variant", "tool", "reason"],
    ).add_argument("keys", nargs="+")
    sub = command("select", "Publish a single variant that passed review", "key", flags=["reason"])
    sub.add_argument(
        "--also",
        action="append",
        nargs=2,
        metavar=("KEY", "REASON"),
        help="Repeat for selected rounds in other tasks with a reason for each choice",
    )
    command(
        "integrate",
        "Recompute all selected artifact hashes and copy the files to a new integration directory",
    )
    command(
        "assemble", "Register custom integration files and reset the overall review", flags=["evidence"]
    ).add_argument("--file", action="append", required=True)
    command("accept", "Record acceptance evidence for each requirement", "requirement", flags=["evidence"])
    command(
        "rework",
        "Identify a failed task, retain passing work, and invalidate affected downstream results",
        "task",
        flags=["reason"],
    )
    command(
        "deliver",
        "Verify the four records, selected variants, final review, and restoration of temporary settings",
        flags=["evidence"],
    )
    command("hook", "Process a trusted Codex hook event from stdin. Command text is invalid")
    command("user-hook", "For user-level Codex hooks only")
    return p


def _user_callback(root, event):
    # Unbound conversations do not need the board, controller or scheduler.
    from swarm_it.runtime import callback

    return callback(root, event, user=True)


def main(argv=None):
    values = sys.argv[1:] if argv is None else argv
    if len(values) == 3 and values[0] == "--root" and values[2] == "user-hook":
        args = argparse.Namespace(root=Path(values[1]), command="user-hook")
    else:
        args = parser().parse_args(values)
    if args.command in {"hook", "user-hook"}:
        try:
            raw = sys.stdin.buffer.read(16 * 1024 * 1024 + 1)
            value = json.loads(raw.decode("utf-8-sig"))
            if args.command == "user-hook":
                value = user_routes.handle(args.root, value, _user_callback)
            else:
                from swarm_it.runtime import callback

                value = hooks.handle(args.root, value, callback)
        except Exception:
            print("Invalid SWARM_IT hook input. Check registration and readback.", file=sys.stderr)
            return 1
        print(json.dumps(value, ensure_ascii=True))
        return 0
    try:
        from swarm_it.controller import execute

        output = execute(args)
        if output is not None:
            if args.brief:
                from swarm_it.common import dumps
                from swarm_it.concise import project

                print(dumps(project(args.command, output)))
            else:
                print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
        return 2 if isinstance(output, dict) and output.get("ok") is False else 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
