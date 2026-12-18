"""Compact an already authorized CLI response. Never reopen a run after a write."""

from __future__ import annotations

from . import exchange, model


def _fields(item, names):
    # Preserve zero checkpoints, False flags, and complete hashes and evidence.
    return {name: item[name] for name in names.split() if item.get(name) not in (None, "", [], {})}


def progress(row):
    """One current round, without its event log or the original assignment."""
    result = _fields(
        row,
        "key agent status done total current next reported_at stale blocker host_stopped invalid_source "
        "replaces inputs sources directory artifacts evidence submitted_by review",
    )
    if row.get("corrections"):
        # The full before/ack/submission manifests remain available in inbox --all.
        result["corrections"] = [
            _fields(c, "id message instruction ack retest passed") for c in row["corrections"]
        ]
    return result


def _coordination(view):
    # Keep the exact action queue, actors and downstream impact.
    # The board's full graph includes an edge for every closed message as well.
    omit = {"peers", "competitions", "edges", "corrections"}
    result = {k: v for k, v in view.items() if k not in omit}
    routes = [
        _fields(e, "id sender recipient status source correction replaces replacement affected")
        for e in view.get("edges", ())
        if e.get("actor") or e.get("affected")
    ]
    if routes:
        result["edges"] = routes
    return result


def project(command, output):
    """Keep command-specific payloads, including messages, instructions and recovery notices."""
    if not isinstance(output, dict):
        return output
    result = output.copy()
    if command == "status" and "plan" in output and "rows" in output:
        for name in ("events", "original", "versions", "findings", "dispatch_permits", "late_stops"):
            result.pop(name, None)
        result.update(
            brief=True,
            plan={k: v for k, v in output["plan"].items() if k in {"version"}},
            rows=[progress(row) for row in model.current(output)],
            messages=[m for m in exchange.messages(output) if exchange.unresolved(m)],
        )
    if isinstance(output.get("coordination"), dict):
        result["coordination"] = _coordination(output["coordination"])
    return result
