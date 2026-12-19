"""Compact an already authorized CLI response. Never reopen a run after a write."""

from __future__ import annotations

from copy import deepcopy

from . import exchange, model
from .common import dumps, require

# Keep per-order references explicit. A merge source is never an approved input.
_REFERENCES = (
    ("requirements", "requirement_ids", "requirements", "id"),
    ("inputs", "input_keys", "manifests", "key"),
    ("sources", "source_keys", "manifests", "key"),
)
_SHAREABLE = (
    "title",
    "acceptance",
    "tool",
    "reason",
    "checks",
    "peers",
    "replaces",
    "previous_sources_for_reference_only",
)


def _reserve(output):
    orders = output.get("dispatch")
    if not orders or len(orders) < 2 or "shared" in output:
        return output
    first = orders[0]
    prefix = first["directory"].removesuffix(first["key"])
    if not prefix.endswith(("/", "\\")) or any(
        order["directory"] != prefix + order["key"]
        or order["run"] != first["run"]
        or order["version"] != first["version"]
        for order in orders
    ):
        return output
    fields = {
        name: first[name]
        for name in _SHAREABLE
        if name in first and all(name in order and order[name] == first[name] for order in orders)
    }
    shared = dict(directory_prefix=prefix, fields=fields, requirements={}, manifests={})
    compact = []
    for order in orders:
        row = {k: v for k, v in order.items() if k not in fields and k != "directory"}
        for name, refs, table, index in _REFERENCES:
            if refs in row:
                return output
            row[refs] = []
            for item in row.pop(name):
                key = item[index]
                if shared[table].setdefault(key, item) != item:
                    # Do not conceal conflicting hashes or requirements behind the same ID.
                    return output
                row[refs].append(key)
        compact.append(row)
    result = dict(output, dispatch=compact, shared=shared)
    return result if len(dumps(result).encode("utf8")) < len(dumps(output).encode("utf8")) else output


def expand_dispatch(reply):
    """Recover independent worker orders from one full or brief reserve reply, without I/O."""
    if "shared" not in reply:
        require(all("directory" in row for row in reply["dispatch"]), "派工单缺少共享表")
        return [deepcopy(row) for row in reply["dispatch"]]
    shared = reply["shared"]
    orders = []
    try:
        for row in reply["dispatch"]:
            fields = shared["fields"]
            require(not fields.keys() & row.keys(), "派工单与共享表字段冲突")
            order = fields | row
            order["directory"] = shared["directory_prefix"] + row["key"]
            for name, refs, table, index in _REFERENCES:
                ids = order.pop(refs)
                items = [shared[table][ref] for ref in ids]
                require([item[index] for item in items] == ids, "派工单共享表编号不符")
                order[name] = items
            orders.append(deepcopy(order))
    except (KeyError, TypeError) as exc:
        raise ValueError("派工单或共享表不完整") from exc
    return orders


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
    if row.get("readback"):
        result["readback"] = _fields(row["readback"], "at seq version stale")
    result.update(_fields(row, "completed help reported_by"))
    if row.get("corrections"):
        # The full before/ack/submission manifests remain available in inbox --all.
        result["corrections"] = [
            _fields(c, "id message instruction ack retest passed") for c in row["corrections"]
        ]
    return result


def _coordination(view, messages=()):
    # Keep the exact action queue, actors and downstream impact.
    # The board's full graph includes an edge for every closed message as well.
    omit = {"peers", "competitions", "edges", "corrections"}
    result = {k: v for k, v in view.items() if k not in omit}
    # Status already includes unresolved messages. Watch does not, so keep its routes.
    visible = {msg["id"]: msg for msg in messages}
    routes = []
    for edge in view.get("edges", ()):
        if not edge.get("actor") and not edge.get("affected"):
            continue
        route = _fields(edge, "id sender recipient status source correction replaces replacement affected")
        msg = visible.get(edge["id"])
        if msg and not edge.get("affected") and all(msg.get(k) == v for k, v in route.items()):
            continue
        routes.append(route)
    if routes:
        result["edges"] = routes
    return result


def project(command, output):
    """Keep command-specific payloads, including messages, instructions and recovery notices."""
    if not isinstance(output, dict):
        return output
    if command == "reserve":
        return _reserve(output)
    result = output.copy()
    messages = ()
    if command == "status" and "plan" in output and "rows" in output:
        for name in (
            "events",
            "original",
            "versions",
            "findings",
            "dispatch_permits",
            "late_stops",
            "trials",
            "evaluator_file",
        ):
            result.pop(name, None)
        if "coordination" in output and "budget" in output["plan"]:
            # Worker snapshots omit both coordination and the underlying trial ledger.
            from .budget import balance

            result.update(balance(output))
        messages = [m for m in exchange.messages(output) if exchange.unresolved(m)]
        result.update(
            brief=True,
            plan={k: v for k, v in output["plan"].items() if k in {"version"}},
            rows=[progress(row) for row in model.current(output)],
            messages=messages,
        )
    if isinstance(output.get("coordination"), dict):
        result["coordination"] = _coordination(output["coordination"], messages)
    return result
