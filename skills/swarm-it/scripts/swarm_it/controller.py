"""The single write boundary for all model-driven commands."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import board, codex, discovery, hooks, model, quality, runtime, user_routes
from . import exchange, participation
from .common import SwarmError, clean, now, require, safe
from .records import plan_hash
from .store import Store, principal

GATED = {
    "reserve",
    "start",
    "retry",
    "merge",
    "select",
    "integrate",
    "assemble",
    "accept",
    "deliver",
    "resume",
    "rework",
}
REPORTS = {"report", "submit", "send", "receipt"}


def read_plan(path):
    def unique(pairs):
        out = {}
        for field, value in pairs:
            require(field not in out, "Duplicate JSON field in plan · " + field)
            out[field] = value
        return out

    return model.validate(json.loads(Path(path).read_text("utf-8-sig"), object_pairs_hook=unique))


def diagram_issue(s, home):
    """Never offer a stale review page as the current plan during handoff."""
    if s["diagram_seq"] is None:
        return None
    from .diagram import render

    try:
        page = safe(home, "plan.html")
        expected = render(s["plan"], confirmed=s["confirmed"]).encode("utf-8")
        if page.is_file() and page.stat().st_nlink == 1 and page.read_bytes() == expected:
            return None
    except (OSError, ValueError):
        pass
    return (
        "plan.html is missing, unreadable or inconsistent with the plan. "
        "Inspect the differences before running recover --preserve"
    )


def _same_generation(store, s):
    """Recheck after reading the page outside the writer transaction."""
    try:
        return store.read(s["id"])["seq"] == s["seq"]
    except (OSError, ValueError, sqlite3.Error):
        return None


def summary(s, home, store):
    result = {
        "id": s["id"],
        "phase": s["phase"],
        "version": s["plan"]["version"],
        "seq": s["seq"],
        "confirmed": s["confirmed"],
        "fingerprint": plan_hash(s["plan"]),
        "directory": str(home),
        "diagram": str(home / "plan.html") if s["diagram_seq"] is not None else None,
    }
    if s["diagram_seq"] is None:
        return result
    issue = diagram_issue(s, home)
    current = _same_generation(store, s)
    # The command committed. Keep its version and never replay it or link
    # the caller to a newer plan using this command's old fingerprint.
    if current is None:
        result.update(
            diagram=None,
            diagram_issue="Operation committed. Cannot verify the latest sequence number. Run verify",
        )
    elif not current:
        result.update(
            diagram=None,
            state_changed=True,
            notice="Operation committed. The plan may have changed. Run status and verify again",
        )
    elif issue:
        result.update(diagram=None, diagram_issue=issue)
    return result


def brief(s, home, row):
    folder = safe(home, row["directory"])
    folder.mkdir(parents=True, exist_ok=True)
    require(
        not any(folder.iterdir()),
        "New rounds require an empty work directory. Preserve existing artifacts and check the directory",
    )
    quality.verify_dependencies(s, home, row)

    def source(key):
        src = model.lookup(s, key)
        return {"key": key, "directory": str(safe(home, src["directory"])), "files": src["artifacts"]}

    return {
        "key": row["key"],
        "run": s["id"],
        "version": row["version"],
        "title": row["title"],
        "requirements": [q for q in s["plan"]["requirements"] if q["id"] in row["requirements"]],
        "acceptance": model.task_for(s, row["task"])["acceptance"],
        "tool": row["tool"],
        "reason": row["reason"],
        "checks": row["checks"],
        "directory": str(folder),
        "fork_turns": "none",
        "peers": model.task_for(s, row["task"]).get("peers", []),
        "inputs": [source(k) for k in row["inputs"].values()],
        "sources": [source(k) for k in row["sources"]],
        "replaces": row.get("replaces"),
        "previous_sources_for_reference_only": row.get("previous_sources", []),
    }


def edit_action(a, store, home, s, db, bound, owner):
    cmd = a.command
    if cmd in {"revise", "unbind", "cancel"} and s["phase"] not in model.TERMINAL:
        # Archiving a submission or dropping the owner must not lose track of
        # an active worker. Manual evidence is accepted for cancellation only.
        unresolved = [r["key"] for r in model.current(s) if model.uncertain_release(r, home)]
        require(
            not unresolved,
            "The directory changed after the reservation was released. "
            "Verify work has stopped and run stop · " + ", ".join(unresolved),
        )
        pending = {
            r["key"]: r
            for r in runtime.missing_stops(s, store.receipts(s["id"], db), allow_interrupted=True)
        }
        if cmd == "cancel":
            for key, note in a.stop_evidence or []:
                require(key in pending, "Stop evidence must match a round with a missing receipt · " + key)
                row = pending.pop(key)
                require(
                    row["status"] not in model.LIVE,
                    "Verify each active assignment has stopped and run stop",
                )
                model.event(
                    s, "cancel_check", "Stop verification for cancellation only · " + clean(note), row
                )
        require(
            not pending,
            "Waiting for native SubagentStop. Verify work has stopped first · " + ", ".join(pending),
        )
    if cmd == "bind":
        store.bind(db, s["id"], owner)
        # A repeated pause reason is a no-op, a new binding is a new generation.
        model.event(s, "bind", "Bound · " + clean(a.evidence))
        s["gates"].update(persistent="unknown", hooks="unknown", readback_from=s["seq"] + 1)
        s.pop("compact_trigger_seq", None)
        if gap := runtime.compact_gap(s):
            model.event(
                s,
                "unconfirmed",
                "Previous session compaction unverified · " + gap + " · Resuming from a new session",
            )
            for flag in ("compacting", "compact_trigger", "compact_error", "awaiting_readback"):
                s.pop(flag, None)
        model.pause(s, "Bound · " + clean(a.evidence), home)
        return
    if cmd == "unbind":
        require(
            not runtime.compact_gap(s) or s["phase"] in model.TERMINAL,
            "Compaction checkpoint still open. Supply the missing receipts or let a new main session "
            "take over",
        )
        require(
            not any(r["status"] in model.LIVE for r in model.current(s)),
            "Confirm that all agents have stopped",
        )
        if s["phase"] not in model.TERMINAL:
            if bound:
                model.event(s, "unbind", "Unbound the main session")
                s["gates"].update(persistent="unknown", hooks="unknown")
            model.pause(s, "Manually unbound")
        store.bind(db, s["id"], None, preserve_receipts=s["phase"] in model.TERMINAL)
        return
    require(s["phase"] not in model.TERMINAL, "Run closed. Start a separate run")
    if cmd == "revise":
        model.revise(s, read_plan(a.plan), a.reason)
    elif cmd == "confirm":
        if s["phase"] == "paused" and s.get("previous_phase") == "draft":
            raise SwarmError(
                "Draft paused. Check the four records and the task diagram, "
                "then run resume for this version"
            )
        require(s["phase"] == "draft", "Run revise first to generate a complete diagram for confirmation")
        require(
            s["diagram_seq"] is not None and not diagram_issue(s, home),
            "The confirmation diagram differs from the current plan. Check it before recovery",
        )
        participation.check_plan(s["plan"])
        model.confirm(s, a.fingerprint, a.evidence)
    elif cmd == "persistent":
        require(owner, "The active Codex main session must verify persistent mode")
        runtime.persistent(s, a.source, a.evidence, home)
    elif cmd == "pause":
        model.pause(s, a.reason, home)
    elif cmd == "cancel":
        model.cancel(s, a.reason)
    elif cmd == "resume":
        model.resume(s, a.evidence)
    elif cmd == "capacity":
        require(a.capacity >= 1, "Enter the actual maximum concurrency")
        s["capacity"] = a.capacity
        runtime.release_excess(s, home)
        model.event(s, "capacity", str(a.capacity) + " · " + clean(a.evidence))
    elif cmd == "finding":
        s["findings"].append(dict(at=now(), kind=a.kind, message=clean(a.message)))
        model.event(s, "finding", a.kind + " · " + a.message)
    elif cmd == "config":
        item = clean(a.name, "Temporary setting name", 120)
        if a.restore:
            require(
                item in s["temporary"] and not s["temporary"][item].get("restored"),
                "No matching setting awaits restoration",
            )
            s["temporary"][item]["restored"] = clean(a.evidence)
        else:
            require(item not in s["temporary"], "Use a distinct ID for each change")
            s["temporary"][item] = {"original": clean(a.evidence)}
        model.event(
            s, "config", item + (" · Restored · " if a.restore else " · Original value · ") + a.evidence
        )
    elif cmd == "reserve":
        participation.check_plan(s["plan"])
        blocked = quality.blocked_inputs(s, home)
        result = model.reserve(s, a.slots, exclude=blocked)
        if blocked and not result:
            raise SwarmError(" · ".join(k + " " + v for k, v in blocked.items()))
        return {"dispatch": [brief(s, home, r) for r in result], "blocked": blocked}
    elif cmd == "start":
        if a.local:
            require(
                not participation.MINIMUM,
                "Formal plans require native subagents. The main agent cannot take their independent "
                "assignments",
            )
        if a.also:
            require(
                not a.via,
                "Specify a follow-up method for one registration only. It cannot be combined with --also",
            )
            require(
                not a.local and a.subject,
                "Batch registration requires native agents and an identify token for each entry",
            )
            runtime.bind_batch(store, s, db, [(a.key, a.agent, a.subject), *a.also])
        else:
            quality.verify_dependencies(s, home, model.lookup(s, a.key, {"reserved"}))
            runtime.bind_agent(store, s, db, a.key, a.agent, a.subject, a.local, via=a.via)
        participation.check_start(s)
        for key in [a.key, *(item[0] for item in a.also or [])]:
            if not a.local:
                exchange.handoffs(s, model.lookup(s, key))
    elif cmd in {"send", "receipt"}:
        actor = exchange.actor(s, owner, bound)
        method = exchange.send if cmd == "send" else exchange.receipt
        return {"message": method(s, home, actor, a)}
    elif cmd in REPORTS:
        row = model.lookup(s, a.key)
        require(
            owner and owner in (bound, row["subject"]),
            "Only the bound main session or this round's assigned subagent may report",
        )
        if owner != bound:
            parent = os.environ.get("CODEX_SESSION_ID")
            require(
                bound and parent and principal(parent) == bound,
                "Report from an old main session or an unknown parent. "
                "The current main agent must check progress and start a new round if needed",
            )
        if cmd == "report" and a.ack is not None and not row.get("local"):
            require(
                owner == row["subject"] and owner != bound,
                "Only the bound subagent may acknowledge a correction",
            )
        if cmd == "submit":
            if participation.MINIMUM and owner == bound:
                raise SwarmError(
                    "The native subagent for this round must submit its own work. If it has stopped, "
                    "preserve the originals, verify the stop and start a new round."
                )
            exchange.ensure_clear(s, row["key"])
        if cmd != "report" or not a.hold:
            quality.verify_dependencies(s, home, row)
        artifacts = quality.files(safe(home, row["directory"]), a.file) if a.file else None
        if cmd == "report":
            model.report(
                s,
                a.key,
                a.current,
                a.next,
                a.done,
                a.blocker,
                a.ack,
                a.evidence,
                a.hold,
                artifacts,
                a.ack_id,
            )
        else:
            exchange.verify_delivery(s, row, artifacts)
            model.submit(s, a.key, artifacts, a.evidence)
            row["submitted_by"] = "worker" if owner != bound else "main"
    elif cmd == "disposition":
        exchange.disposition(s, a.message, a.evidence)
    elif cmd == "correct":
        cid = model.correct(s, a.key, a.instruction)
        if a.message:
            exchange.link_correction(s, a.key, a.message)
        return {"key": a.key, "ack_id": cid}
    elif cmd == "stop":
        if a.not_started:
            runtime.reconcile_unstarted(s, a.key, home)
        model.stop(s, a.key, a.reason, home)
        runtime.release_excess(s, home)
    elif cmd == "review":
        extras = getattr(a, "also", None) or []
        require(
            not extras or a.verdict == "pass",
            "Batch review requires every entry to pass. Record failures separately",
        )
        for key, evidence in [(a.key, a.evidence), *extras]:
            row = model.lookup(s, key)
            if a.verdict == "pass":
                exchange.ensure_clear(s, key)
                quality.verify_dependencies(s, home, row)
                quality.verify_row(home, row)
            model.review(s, key, a.verdict == "pass", evidence, home)
    elif cmd == "audit":
        row = model.lookup(
            s, a.key, {"running", "blocked", "correcting", "paused", "submitted", "passed", "selected"}
        )
        quality.verify_dependencies(s, home, row)
        quality.verify_row(home, row)
        row["evidence"].append("Main agent verification · " + clean(a.evidence))
        model.event(s, "audit", a.evidence, row)
    elif cmd == "retry":
        return {"key": quality.retry(s, a.key, a.reason)["key"]}
    elif cmd == "merge":
        return {"key": quality.merge(s, home, a.keys, a.variant, a.tool, a.reason)["key"]}
    elif cmd == "select":
        for key, reason in [(a.key, a.reason), *(getattr(a, "also", None) or [])]:
            quality.select(s, home, key, reason)
    elif cmd == "integrate":
        participation.check_result(s)
        exchange.ensure_clear(s)
        return quality.integrate(s, home)
    elif cmd == "assemble":
        quality.assembled(s, home, a.file, a.evidence)
    elif cmd == "accept":
        quality.accept(s, home, a.requirement, a.evidence)
    elif cmd == "rework":
        quality.rework(s, a.task, a.reason, home)
    elif cmd == "deliver":
        participation.check_result(s)
        exchange.ensure_clear(s)
        return quality.deliver(s, home, a.evidence)
    else:
        raise SwarmError("Unsupported operation")


def execute(a):
    store = Store(a.root, user=hooks.installed_user())
    owner = principal()
    if owner and a.command in {"init", "intake", "bind"}:
        with user_routes.binding_lock(store.root, owner):
            return _execute(a, store, owner)
    return _execute(a, store, owner)


def _execute(a, store, owner):
    cmd = a.command
    parent = os.environ.get("CODEX_SESSION_ID")
    child = parent and owner and principal(parent) != owner
    if child:
        require(
            cmd in REPORTS
            or cmd
            in {
                "inbox",
                "discover",
                "doctor",
                "validate",
                "identify",
                "status",
                "verify",
                "watch",
                "receipts",
                "plans",
            },
            "Subthreads may only view tasks and report on assigned rounds. "
            "Use the main session for control operations",
        )
    if cmd == "identify":
        require(owner, "CODEX_THREAD_ID was not detected")
        return {"subject": owner[:16]}
    if cmd == "discover":
        return discovery.discover(store.root, a.query, phase=a.phase, roots=a.search_root, limit=a.limit)
    if cmd == "doctor":
        if store.user:
            return codex.inspect(store.root, user_home=hooks.codex_home())
        return codex.inspect(store.root)
    if cmd == "validate":
        p = read_plan(a.plan)
        participation.check_plan(p)
        return {"version": p["version"], "fingerprint": plan_hash(p)}
    recovery = {}
    if cmd in {"init", "intake", "bind"}:
        require(
            not user_routes.other_scope(store.root, owner, user=store.user),
            "This session is bound to a run in another scope. "
            "Unbind safely there or start a new conversation",
        )
    if store.user and cmd in {"init", "intake", "bind"}:
        require(owner, "Bind the user installation from the target Codex conversation")
        cwd = Path.cwd().resolve(strict=True)
        require(
            store.root == cwd,
            "Create the run in the current session's working directory without changing directories",
        )
        require(
            store.root != hooks.codex_home() and store.root.parent != store.root,
            "User runs cannot use the configuration directory or a drive root",
        )
        found = user_routes.route(cwd, owner)
        if found and found != store.root:
            require(
                not Store(found, user=True).lookup(owner),
                "This session already has a run in a parent directory. Return to the original root",
            )
    if cmd in {"init", "intake"}:
        require(a.run, "Use --run to specify the run ID when creating a run")
        if cmd == "intake":
            s = model.intake(a.run, a.goal, a.stale_after)
        else:
            s = model.initial(a.run, read_plan(a.plan), a.capacity, a.stale_after)
        store.create(s, owner, recovery=recovery)
        return summary(s, store.directory(a.run), store) | recovery
    name = a.run or store.lookup(owner)
    require(name, "No run is bound to this thread. Specify --run")
    home = store.directory(name)
    if cmd == "board":

        @contextmanager
        def guard():
            # Check the requested version before waiting and again at the marker change.
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                _, _, bound = store._load(db, name, expect=a.expect)
                require(
                    not owner or bound in (None, owner), "Use the bound main session to manage the board"
                )
                yield
                db.commit()

        if a.action != "url":
            with guard():
                pass
        return board.command(
            store,
            name,
            a.action,
            a.port,
            lambda: runtime.snapshot(store, name, online=True),
            guard=guard,
            expect=a.expect,
        )
    if cmd == "inbox":
        s, bound, _ = store.observed(name, verify=True)
        require(a.expect is None or s["seq"] == a.expect, "Message sequence number changed")
        return exchange.inbox(s, exchange.actor(s, owner, bound), a.all)
    if cmd == "status":
        if child:
            return runtime.snapshot(store, name, worker=owner)
        return runtime.snapshot(store, name)
    if child and cmd in {"plans", "receipts"}:
        s, bound, recs = store.observed(name, verify=True)
        exchange.actor(s, owner, bound)
        if cmd == "plans":
            return [s["plan"]]  # Keep the common requirements and original fingerprint.
        return [dict(r, subject=r["subject"][:16]) for r in recs if r["subject"] == owner]
    if cmd == "plans":
        return store.plans(name)
    if cmd == "recover":
        return {"backup": store.repair(name, owner, expect=a.expect), "restored": True}
    if cmd in {"watch", "verify"}:
        # The page must be read before the final revision check. A newer
        # writer can legitimately replace it after checked() releases its lock.
        for attempt in range(2):
            s, hashes = store.checked(
                name,
                recovery=recovery,
                expect=a.expect,
                reader=owner,
                automatic=bool(child),
                hook_owner=principal(parent) if child and cmd == "watch" else None,
            )
            issue = diagram_issue(s, home)
            if cmd == "verify":
                current = _same_generation(store, s)
                if current is None:
                    return {
                        "ok": False,
                        "seq": s["seq"],
                        "verified": {},
                        "error": "Cannot verify the latest sequence number. Run verify again",
                    } | recovery
                if current:
                    result = {"verified": hashes, "seq": s["seq"]}
                else:
                    result = {
                        "ok": False,
                        "seq": s["seq"],
                        "verified": {},
                        "state_changed": True,
                        "error": "State changed. Run verify again",
                    }
            else:
                # checked() pinned the expected parent under the same lock as this revision.
                worker = exchange.actor(s, owner, principal(parent)) if child else None
                result = runtime.advise(s, home, store, worker=worker)
            if result.get("state_changed"):
                if attempt or a.expect is not None or recovery:
                    return result | recovery
                continue
            if issue:
                result["diagram_issue"] = issue
                if cmd == "watch":
                    result["checks"].append({"action": issue})
            return result | recovery
    if cmd == "receipts":
        return [dict(r, subject=r["subject"][:16]) for r in store.receipts(name)]
    if cmd in GATED or cmd == "preflight":
        reg, url = runtime.registration(store, name)
    denied = None
    output = None
    binding = cmd == "bind"
    restore = binding and a.preserve
    if restore:
        require(a.takeover and owner, "Recovery by takeover requires --takeover and supporting evidence")
    if binding:
        clean("Bound · " + clean(a.evidence))
    with store.edit(
        name,
        owner=owner,
        worker=cmd in REPORTS,
        binding=binding,
        takeover=binding and a.takeover,
        restore=restore,
        expect=a.expect,
        recovery=recovery,
        defer_projection=True,
    ) as (s, db, _, bound):
        if cmd == "preflight" or cmd in GATED:
            require(s["phase"] not in model.TERMINAL, "Run closed")
            # A board stop or restart can finish after registration and before
            # this transaction. Compare the marker under the same guard as stop.
            if not board.same_viewer(home, url):
                url = None
            result = runtime.preflight(store, s, db, bound, reg, url, final=cmd == "deliver")
            if cmd == "preflight":
                output = result
            elif not result["ok"] and not (cmd == "resume" and not s["confirmed"]):
                denied = result
        if cmd != "preflight" and denied is None:
            output = edit_action(a, store, home, s, db, bound, owner)
            if cmd in {"stop", "retry", "cancel", "revise", "rework", "review"}:
                exchange.retire(s)
    if denied:
        message = "Dispatch and merging paused · " + " · ".join(denied["issues"])
        if "backup" in recovery:
            message += " · Check backups for differences · " + ", ".join(
                recovery.get("backups", [recovery["backup"]])
            )
        raise SwarmError(message)
    if cmd in {"revise", "confirm", "bind"}:
        output = summary(s, home, store)
    if output is None:
        # The transaction already verified the reporting subject and its parent.
        # A submitter is no longer active and therefore cannot re-resolve as an actor.
        worker = a.key if cmd in {"report", "submit"} and owner != bound else None
        output = runtime.advise(s, home, store, worker=worker)
    return output | recovery
