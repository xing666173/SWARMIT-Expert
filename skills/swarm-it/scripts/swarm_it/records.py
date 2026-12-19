"""Four versioned, deterministic projections of a single run."""

from __future__ import annotations

import html
from functools import partial
from .common import dumps, digest

NAMES = ("task_plan.md", "findings.md", "progress.md", "subExcel.md")
LABEL = dict(
    pending="Pending",
    reserved="Reserved",
    running="Running",
    blocked="Blocked",
    correcting="Correcting",
    submitted="Awaiting review",
    passed="Passed",
    failed="Failed",
    superseded="Reassigned",
    selected="Selected",
    rejected="Not selected",
    paused="Paused",
    stopped="Stopped",
)


def text(value, *, legacy_cr=False):
    if isinstance(value, (list, tuple)):
        return ", ".join(text(item, legacy_cr=legacy_cr) for item in value) or "—"
    if value is None or value == "":
        return "—"
    value = html.escape(str(value), quote=False).replace("\r\n", "\n")
    value = value.replace("\r", "" if legacy_cr else "\n").replace("\n", " / ")
    for mark in "\\|[]*_" + chr(96):
        value = value.replace(mark, "\\" + mark)
    return value


def plan_hash(plan):
    return digest(dumps(plan))


def project(s, *, legacy_cr=False):
    return _project(s, partial(text, legacy_cr=True) if legacy_cr else text)


def _project(s, text):
    def line(*values):
        return "| " + " | ".join(map(text, values)) + " |"

    def table(values):
        return [line(*values), "|" + "---|" * len(values)]

    p = s["plan"]
    header = [
        f"> SWARM_IT · {text(s['id'])} · {text(p['version'])} · #{s['seq']} · {s['updated_at']}",
        "> Generated from the transaction log for this run. Use swarm.py to "
        "update it. Manual edits trigger conflict protection.",
        "",
    ]
    a = [
        "# Task plan",
        "",
        *header,
        "## Original goal",
        "",
        text(s["original"]["goal"]),
        "",
        "## Current scope",
        "",
        text(p["goal"]),
        "",
        f"Plan fingerprint {plan_hash(p)} · Capacity "
        f"{s['capacity'] or 'Needs verification'} · Phase {text(s['phase'])}",
        "",
        f"Planning method {text(p['planner'])}",
        "",
        *(f"- {text(item)}" for item in p.get("clarifications", [])),
        "",
        f"Confirmation evidence {text(s.get('confirmation'))}",
        "",
        *table(["Requirement", "Content", "Acceptance criteria", "Final review"]),
    ]
    for req in p["requirements"]:
        a.append(line(req["id"], req["text"], req["acceptance"], s["acceptance"].get(req["id"])))
    a += [
        "",
        *table(
            [
                "Task",
                "Content",
                "Requirement",
                "Dependencies",
                "Assignments (round / agent)",
                "Acceptance",
                "Selection",
            ]
        ),
    ]
    for task in p["tasks"]:
        assigned = [
            r["key"] + " / " + (r["agent"] or "Unregistered")
            for r in s["rows"]
            if r["version"] == p["version"] and r["task"] == task["id"] and r["status"] != "superseded"
        ]
        a.append(
            line(
                task["id"],
                task["title"],
                task["requirements"],
                task["depends"],
                assigned,
                task["acceptance"],
                s["selected"].get(task["id"]),
            )
        )
    if any(task.get("peers") for task in p["tasks"]):
        a += [
            "",
            "## Peer collaboration in the confirmed diagram"
            if s["confirmed"]
            else "## Peer collaboration awaiting confirmation",
            "",
        ]
        for task in p["tasks"]:
            if task.get("peers"):
                a.append("- " + text(task["id"]) + " ↔ " + text(task["peers"]))
    a += ["", "## Version history", ""]
    for item in s["versions"]:
        a.append(f"- {text(item['version'])} · {item['hash']} · {text(item['reason'])}")
    b = [
        "# Evidence and findings",
        "",
        *header,
        "## Tool selection",
        "",
        *table(["Task", "Variant", "Tool", "Rationale", "Checkpoints"]),
    ]
    for t in p["tasks"]:
        for v in t["variants"]:
            b.append(line(t["id"], v["id"], v["tool"], v["reason"], v["checks"]))
    b += ["", "## Observations, constraints, and open questions", ""]
    for f in s["findings"]:
        b.append(f"- {f['at']} · {text(f['kind'])} · {text(f['message'])}")
    b += ["", "## Decisions and acceptance evidence", ""]
    for ev in s["events"]:
        if ev["kind"] in {
            "review",
            "select",
            "integration",
            "rework",
            "confirm",
            "merge",
            "deliver",
            "audit",
        }:
            b.append(f"- {ev['at']} · {text(ev['key'])} · {text(ev['message'])}")
    c = [
        "# Progress and recovery",
        "",
        *header,
        "## Current checkpoint",
        "",
        f"Phase {text(s['phase'])} · Reason for pause {text(s.get('pause_reason'))}",
        "",
        *table(["Task / variant / round", "Status", "Current work", "Next step", "Blocker"]),
    ]
    for r in s["rows"]:
        if r["status"] not in ("rejected", "superseded"):
            c.append(line(r["key"], LABEL[r["status"]], r["current"], r["next"], r["blocker"]))
    c += ["", "## Event history", "", *table(["Time (UTC)", "Event", "Target", "Details"])]
    for ev in s["events"]:
        c.append(line(ev["at"], ev["kind"], ev["key"], ev["message"]))
    d = [
        "# Subagent assignments and acceptance",
        "",
        *header,
        *table(
            [
                "Task",
                "Variant",
                "Round",
                "Requirement",
                "Version",
                "Agent",
                "Tool",
                "Dependencies",
                "Directory",
                "Status",
                "Checkpoints",
                "Last report",
                "Deviation",
                "Instruction / acknowledgment / retest",
                "Artifacts and hashes",
                "Evidence",
                "Review outcome",
                "Selection rationale",
                "Merge sources",
                "Replaces",
                "Original sources",
            ]
        ),
    ]
    for r in s["rows"]:
        changes = [
            (x["id"] + " · " if x.get("id") else "")
            + " / ".join((x["instruction"], x["ack"] or "No acknowledgment", x["retest"] or "Not retested"))
            for x in r["corrections"]
        ]
        items = [f"{f['path']} ({f['size']} B) {f['sha256']}" for f in r["artifacts"]]
        d.append(
            line(
                r["task"],
                r["variant"],
                r["round"],
                r["requirements"],
                r["version"],
                r["agent"],
                r["tool"],
                r["depends"],
                r["directory"],
                LABEL[r["status"]],
                (f"{r['done']}/{r['total']} " if r["total"] else "") + r["current"],
                r["reported_at"],
                r["blocker"],
                changes,
                items,
                r["evidence"],
                r["review"],
                r.get("selection_reason"),
                r["sources"],
                r.get("replaces"),
                r.get("previous_sources"),
            )
        )
    if s.get("messages"):
        d += [
            "",
            "## Handoffs and receipts",
            "",
            *table(
                [
                    "ID",
                    "Version",
                    "Sent at",
                    "Sender",
                    "Recipient",
                    "Type",
                    "Content",
                    "Reply to / replaces",
                    "Handoff hashes",
                    "Status",
                    "Acceptance or rejection",
                    "Receipt time",
                    "Correction",
                    "Resolution",
                    "Resolved at",
                ]
            ),
        ]
        for m in s["messages"]:
            d.append(
                line(
                    m["id"],
                    m["version"],
                    m["at"],
                    m["sender"] + (" on behalf of " + m["source"] if m["source"] else ""),
                    m["recipient"],
                    m["kind"],
                    m["text"],
                    m.get("reply_to") or m.get("replaces"),
                    [f["path"] + " " + f["sha256"] for f in m["files"]],
                    m["status"],
                    m["ack"],
                    m["ack_at"],
                    m.get("correction"),
                    m["resolution"],
                    m["resolved_at"],
                )
            )
    return {
        filename: "\n".join(lines).rstrip() + "\n"
        for filename, lines in zip(NAMES, (a, b, c, d), strict=True)
    }
