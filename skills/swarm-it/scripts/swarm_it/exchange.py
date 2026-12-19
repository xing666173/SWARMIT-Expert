"""Durable, addressed handoffs. Transport is deliberately separate from Codex notifications."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from . import model, quality
from .common import SwarmError, artifact, clean, now, require, safe
from .store import principal

OPEN = {"pending", "rejected"}
WORKING = {"running", "blocked", "correcting"}


def actor(s, owner, bound):
    require(owner and bound, "Messaging requires a bound main session and a valid thread identity")
    if owner == bound:
        return "main"
    parent = os.environ.get("CODEX_SESSION_ID")
    require(
        parent and principal(parent) == bound,
        "Messages from old sessions or unknown parent sessions are rejected",
    )
    rows = [r for r in model.current(s) if r["subject"] == owner and r["status"] in WORKING | {"paused"}]
    require(len(rows) == 1, "The current thread must have exactly one active assignment")
    row = rows[0]
    require(
        not row.get("host_stopped") and not row.get("invalid_source"),
        "The current thread has stopped or its source is invalid",
    )
    return row["key"]


def active(s, key):
    row = model.lookup(s, key, WORKING)
    require(
        not row.get("host_stopped") and not row.get("invalid_source"),
        "The specified round has stopped or its source is invalid",
    )
    return row


def messages(s):
    return [m for m in s.get("messages", ()) if m["version"] == s["plan"]["version"]]


def get(s, mid, statuses=None):
    for msg in messages(s):
        if msg["id"] == mid:
            require(
                statuses is None or msg["status"] in statuses, "Message status changed. Read inbox again"
            )
            return msg
    raise SwarmError("No matching message in this version")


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
        text=clean(text, "Message", 1600),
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
        msg = _record(
            s,
            "main",
            row["key"],
            "handoff",
            "Verify the selected upstream version " + key,
            src["artifacts"],
            source=key,
        )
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
                require(
                    artifact(dest.parent, temp.name)["sha256"] == f["sha256"],
                    "The handoff source changed during copying",
                )
                require(not safe(home, rel).exists(), "The handoff copy already exists. Verify it again")
                os.replace(temp, dest)
            finally:
                temp.unlink(missing_ok=True)
        require(artifact(home, rel)["sha256"] == f["sha256"], "The handoff copy differs from the original")
    return row["directory"]


def send(s, home, who, a):
    require(
        s["phase"] == "active" and s["confirmed"], "Sending requires a confirmed plan and an active run"
    )
    require(who == a.sender and who != a.recipient, "Send only as yourself and to a different recipient")
    sender = active(s, who) if who != "main" else None
    target = active(s, a.recipient) if a.recipient != "main" else None
    if sender and target:
        require(
            target["task"] in model.task_for(s, sender["task"]).get("peers", []),
            "Both tasks must declare each other as peers in the confirmed diagram. "
            "Competing variants cannot exchange messages",
        )
    if a.reply_to:
        src = get(s, a.reply_to)
        require(
            (src["recipient"], src["sender"]) == (who, a.recipient) and src["status"] != "void",
            "Reply only to the other party's message from this round",
        )
    require(
        bool(a.file) == (a.kind == "handoff"), "Handoffs require files. Other messages cannot include files"
    )
    files = []
    if a.file:
        require(sender, "The main agent hands off selected upstream files automatically")
        quality.verify_dependencies(s, home, sender)
        files = quality.files(safe(home, sender["directory"]), a.file)
    if a.replace:
        old = get(s, a.replace, {"rejected"})
        require(
            (who, a.recipient, a.kind) == (old["sender"], old["recipient"], old["kind"])
            and not old.get("source")
            and not old.get("replacement"),
            "This message cannot be replaced or already has a replacement",
        )
        if sender:
            require(
                any(c.get("message") == old["id"] and c["ack"] for c in sender["corrections"]),
                "The main agent must link a correction with correct --message and the sender must "
                "acknowledge it first",
            )
        if files:
            require(
                {f["path"] for f in files} == {f["path"] for f in old["files"]},
                "A replacement must keep the original set of file paths",
            )
            require(
                sorted(f["sha256"] for f in files) != sorted(f["sha256"] for f in old["files"]),
                "A replacement handoff requires updated files",
            )
        else:
            require(clean(a.text) != old["text"], "Replacement content is unchanged")
    msg = _record(s, who, a.recipient, a.kind, a.text, files, reply=a.reply_to, replaces=a.replace)
    if a.replace:
        old["replacement"] = msg["id"]
    if files:
        msg["directory"] = _snapshot(home, sender, files)
    return msg


def link_correction(s, key, mid):
    msg = get(s, mid, {"rejected"})
    require(
        msg["sender"] == key and not msg.get("correction"),
        "Only one correction is allowed. Specify the sender of the rejected message",
    )
    c = active(s, key)["corrections"][-1]
    msg["correction"] = c["id"]
    c["message"] = mid


def _close_chain(s, msg):
    current = msg
    while current.get("replaces"):
        current = get(s, current["replaces"], {"rejected"})
        current.update(status="closed", resolution="Replacement accepted · " + msg["id"], resolved_at=now())
        model.event(s, "resolution", current["id"] + " · " + current["resolution"])


def receipt(s, home, who, a):
    require(s["phase"] == "active" and s["confirmed"], "Receipts cannot be recorded while paused")
    msg = get(s, a.message, {"pending"})
    require(who == msg["recipient"], "Only the designated recipient can acknowledge receipt")
    for key in endpoints(msg):
        active(s, key)
    if a.accept is not None:
        expected = [f["sha256"] for f in msg["files"]]
        require(
            [x.lower() for x in (a.sha256 or [])] == expected,
            "Supply measured SHA-256 hashes in handoff manifest order",
        )
        if expected:
            quality.verify(safe(home, msg["directory"]), msg["files"])
            if msg["source"]:
                quality.verify_dependencies(s, home, active(s, who))
            else:
                for digest in expected:
                    require(
                        artifact(home, "exchange/" + digest)["sha256"] == digest, "The handoff copy changed"
                    )
        status, note = "accepted", clean(a.accept, "Evidence of verification before acceptance")
        _close_chain(s, msg)
    else:
        require(not a.sha256, "For a rejection, describe the actual discrepancy and omit --sha256")
        status, note = "rejected", clean(a.reject, "Reason for rejection")
    msg.update(status=status, ack=note, ack_at=now())
    model.event(s, "receipt", f"{msg['id']} · {who} · {status} · {note}")
    return msg


def retire(s):
    """Retain evidence across retries. A replacement cannot inherit a pending receipt."""
    live = {r["key"] for r in model.current(s) if r["status"] in model.LIVE}
    for msg in s.get("messages", ()):
        if msg["status"] in OPEN and not endpoints(msg).issubset(live):
            msg.update(
                status="void",
                resolution="Original round stopped or invalid. A new handoff is required",
                resolved_at=now(),
            )
            msg["needs_check"] = bool(endpoints(msg) & live)
            model.event(s, "void", msg["id"] + " · " + msg["resolution"])
        if msg.get("needs_check") and not endpoints(msg) & live:
            msg["needs_check"] = False


def unresolved(msg):
    return msg["status"] in OPEN or msg.get("needs_check", False)


def disposition(s, mid, note):
    require(s["phase"] == "active", "Stop impact can only be verified during an active run")
    msg = get(s, mid, {"void"})
    require(msg.get("needs_check"), "No stop impact awaits verification")
    msg.update(
        needs_check=False,
        resolution="Main agent verified the impact of the stop · " + clean(note),
        resolved_at=now(),
    )
    model.event(s, "disposition", mid + " · " + msg["resolution"])


def ensure_clear(s, key=None):
    pending = [m["id"] for m in messages(s) if unresolved(m) and (not key or key in endpoints(m))]
    require(not pending, "Resolve pending or rejected messages first · " + ", ".join(pending))
    if key:
        row = model.lookup(s, key)
        for m in messages(s):
            if m["status"] == "rejected" and m["source"]:
                source = model.lookup(s, m["source"])
                require(
                    row["task"] not in quality.affected(s, source["task"]),
                    "A related upstream handoff was rejected. The main agent must verify its impact "
                    "first · " + m["id"],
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
            f"The final file differs from {path} accepted by {peer}. "
            "Repeat the handoff and obtain a new receipt. If the original round has stopped, "
            "verify this and reassign",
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
        label = "Main agent" if actor == "main" else actor
        ref = "" if item["id"] == key else item["id"] + " · "
        if item["kind"] == "ack":
            ref += "Correction acknowledgment · "
        yield {"key": route, "action": ref + label + " · " + item["action"]}
