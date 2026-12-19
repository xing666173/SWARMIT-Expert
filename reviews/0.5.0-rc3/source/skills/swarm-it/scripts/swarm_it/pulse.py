"""Compact owner observations over one checked snapshot. No I/O, clocks or writes."""

from __future__ import annotations

import base64
import copy
import hashlib
import re
import struct

from . import coordination, exchange, model, participation
from .common import dumps

_POSITION = struct.Struct(">QQ8s")  # revision, number of events already read, observation digest
_LIMIT = 24


def _cursor(state, seq, count, observed):
    # Bind the position to this plan and its entire append-only prefix. A fork
    # can reach the same revision with a different history. This is a consistency
    # check only. The caller must authorize the read independently.
    position = _POSITION.pack(seq, count, observed)
    prefix = dumps([state["id"], state["plan"], state["events"][:count]])
    checksum = hashlib.blake2s(prefix.encode(), key=position, digest_size=12).digest()
    return "p1." + base64.urlsafe_b64encode(position + checksum).decode("ascii")


def _previous(state, since):
    if not isinstance(since, str) or len(since) != 51 or not since.startswith("p1."):
        return None
    try:
        raw = base64.b64decode(since[3:], altchars=b"-_", validate=True)
        seq, count, observed = _POSITION.unpack_from(raw)
    except (ValueError, struct.error):
        return None
    if seq > state["seq"] or count > len(state["events"]):
        return None
    if since != _cursor(state, seq, count, observed):
        return None
    return count, observed


def _fields(item, names):
    return {k: item[k] for k in names.split() if item.get(k) not in (None, "", [])}


def _brief(text):
    return text if len(text) <= 96 else text[:95] + "…"


def _pending(state, rows):
    # Only watch can verify host gates and files. An unannotated ledger can
    # establish dependency order, but cannot establish permission to dispatch.
    view = state.get("coordination") or coordination.analyze(state)
    gates = state.get("gate_issues", state["gates"]["issues"])
    if "dependency_ready" in state:
        eligible, queued = state["dependency_ready"], state["queued"]
    else:
        available, waiting = model.available(state)
        eligible = [r["key"] for r in available + waiting]
        queued = [r["key"] for r in waiting]
    ready = []
    if state["phase"] == "active" and state["confirmed"] and not gates and not state.get("diagram_issue"):
        ready = state.get("ready", [])

    # A regular watch includes the same mail instructions in checks and
    # coordination.actions. Keep the structured action, with its real actor.
    repeated = {dumps(item) for item in exchange.checks(state, view)}
    checks = [
        {k: _brief(v) if k in {"action", "detail"} else v for k, v in item.items()}
        for item in state.get("checks", ())
        if dumps(item) not in repeated
    ]
    open_ids = {m["id"] for m in exchange.messages(state) if exchange.unresolved(m)}
    stale = {a["key"] for a in view["actions"] if a["kind"] == "stale"}
    result = dict(
        ready=ready,
        dependency_ready=eligible,
        queued=queued,
        waiting={
            r["task"]: missing
            for r in rows
            if r["status"] == "pending"
            and (missing := [d for d in r["depends"] if d not in state["selected"]])
        },
        stale=[
            r["key"] for r in rows if r["status"] in model.LIVE and (r.get("stale") or r["key"] in stale)
        ],
        actions=view["actions"],
        messages=[
            _fields(edge, "id sender recipient kind status source correction replaces replacement affected")
            for edge in view["edges"]
            if edge["id"] in open_ids
        ],
        corrections=[
            _fields(c, "key id status message")
            for c in view["corrections"]
            if c["status"] not in {"passed", "failed", "retired"}
        ],
        checks=checks,
        gate_issues=[_brief(issue) for issue in gates],
        participation=state.get("participation") or participation.summary(state),
    )
    if state.get("workflow") == 2:
        from . import reading

        result["read_required"] = [
            r["key"] for r in rows if r["status"] in model.LIVE and reading.stale(state, r)
        ]
    if state.get("pause_reason"):
        result["pause"] = _brief(state["pause_reason"])
    return result


def _event(item):
    event = _fields(item, "kind key")
    if item["kind"] in {"message", "receipt", "resolution", "disposition", "void", "correct"}:
        reference = item["message"].partition(" · ")[0]
        if re.fullmatch(r"[MC][1-9][0-9]{0,17}", reference):
            event["id"] = reference
    return event


def _row(row):
    item = _fields(row, "key status done total replaces")
    if (row.get("readback") or {}).get("seq") is not None:
        item["read_seq"] = row["readback"]["seq"]
        item["read_at"] = row["readback"]["at"]
    for name in ("completed", "help", "current", "next"):
        if row.get(name) and row.get("reported_at"):
            item[name] = _brief(row[name])
    if row.get("reported_at"):
        item["reported_at"] = row["reported_at"]
    if row["status"] in model.LIVE and row.get("blocker"):
        item["blocker"] = _brief(row["blocker"])
    return item


def pulse(state, since=None):
    """Read a main-thread ledger enriched with runtime.advise and stale flags.

    The cursor carries no authority. A reset gives the current rounds without
    replaying history. A delta gives touched rounds. Keep the last open work
    until pending_changed is true. Read watch/status/inbox for full details.
    """
    rows = model.current(state)
    pending = _pending(state, rows)
    # A deadline, a damaged file or a hook fault can change outside a commit.
    observation = dumps([state["phase"], state["confirmed"], state["gates"], pending])
    observed = hashlib.blake2s(observation.encode(), digest_size=8).digest()
    events = state["events"]
    cursor = _cursor(state, state["seq"], len(events), observed)
    result = dict(
        seq=state["seq"],
        version=state["plan"]["version"],
        phase=state["phase"],
        cursor=cursor,
        changed=since != cursor,
        reset=False,
    )
    if not result["changed"]:
        return result

    previous = _previous(state, since)
    result["reset"] = previous is None
    result["pending_changed"] = previous is None or previous[1] != observed
    if result["pending_changed"]:
        result.update(pending)
    delta = [] if previous is None else events[previous[0] :]
    touched = {e["key"] for e in delta if e["key"]}
    result.update(
        rows=[_row(r) for r in rows if previous is None or r["key"] in touched],
        retired=sorted(touched.difference(r["key"] for r in rows)),
        events=[_event(e) for e in delta[-_LIMIT:]],
    )
    omitted = {}
    if len(delta) > _LIMIT:
        omitted["events"] = len(delta) - _LIMIT
    for key, value in result.items():
        if isinstance(value, list) and len(value) > _LIMIT:
            omitted[key] = len(value) - _LIMIT
            result[key] = value[:_LIMIT]
    if omitted:
        result.update(omitted=omitted, more="watch/status/inbox")
    return copy.deepcopy(result)
