"""Independent review, candidate selection and integration regression logic."""

from __future__ import annotations

import os
import secrets
import shutil

from .common import artifact, clean, now, require, safe, slug
from .model import (
    LIVE,
    REVIEWABLE,
    add_row,
    current,
    event,
    lookup,
    task_for,
    uncertain_release,
    verify_corrections,
)


def files(directory, paths):
    require(
        paths and len(set(p.replace("\\", "/").casefold() for p in paths)) == len(paths),
        "Specify distinct relative file paths",
    )
    return [artifact(directory, p) for p in paths]


def verify(directory, manifest):
    require(manifest, "Missing artifacts")
    for entry in manifest:
        require(artifact(directory, entry["path"]) == entry, "Artifact changed · " + entry["path"])


def verify_row(home, row):
    if row["status"] in {"passed", "selected", "rejected"}:
        verify_corrections(row, reviewed=True)
    verify(safe(home, row["directory"]), row["artifacts"])


def verify_dependencies(s, home, row):
    """Walk both the task DAG and merge lineage, including retained originals."""
    pending, seen = [row], set()
    while pending:
        node = pending.pop()
        require(
            node["inputs"] == {d: s["selected"].get(d) for d in node["depends"]},
            "Upstream version is no longer valid",
        )
        for keys, allowed in (
            (node["inputs"].values(), {"selected"}),
            (node["sources"], {"passed", "rejected", "selected"}),
        ):
            for key in keys:
                src = lookup(s, key, allowed)
                if key not in seen:
                    verify_row(home, src)
                    seen.add(key)
                    pending.append(src)


def blocked_inputs(s, home):
    """Keep a conflict in one output folder or input out of independent reservations."""
    blocked = {}
    for row in current(s):
        if row["status"] != "pending" or any(d not in s["selected"] for d in row["depends"]):
            continue
        candidate = dict(row, inputs={d: s["selected"][d] for d in row["depends"]})
        if uncertain_release(row, home):
            retry_hint = ". After resuming, run retry if needed" if s["phase"] == "paused" else " and retry"
            blocked[row["key"]] = (
                "The released directory contains output or cannot be verified. Confirm work has stopped, "
                "then run stop" + retry_hint
            )
            continue
        try:
            folder = safe(home, row["directory"])
            if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
                blocked[row["key"]] = (
                    "The work directory already has contents. Check their origin and preserve them"
                )
                continue
        except (ValueError, OSError):
            blocked[row["key"]] = "Work directory unavailable. Check the path and permissions"
            continue
        try:
            verify_dependencies(s, home, candidate)
        except (ValueError, OSError) as exc:
            blocked[row["key"]] = (
                "Invalid dependency. Check the upstream version or merge sources · " + str(exc)
            )
    return blocked


def retry(s, key, reason):
    old = lookup(s, key, {"failed", "stopped"})
    require(
        s["phase"] == "active" and old["task"] not in s["selected"],
        "Resume first. Use rework for tasks with a selected variant",
    )
    reason = clean(reason)
    old["status"] = "superseded"
    event(s, "retry", "Reason for reassignment · " + reason, old)
    new = add_row(
        s,
        task_for(s, old["task"]),
        dict(id=old["variant"], tool=old["tool"], checks=old["checks"], reason=old["reason"]),
        old["sources"],
    )
    new["replaces"] = key
    if old.get("previous_sources"):
        new["previous_sources"] = list(old["previous_sources"])
    event(s, "retry", "Replaces " + key + " · " + reason, new)
    return new


def merge(s, home, keys, variant, tool, reason):
    require(
        s["phase"] == "active" and len(set(keys)) == len(keys) >= 2,
        "Merging requires at least two distinct variants that passed review",
    )
    rows = [lookup(s, k, {"passed"}) for k in keys]
    task = rows[0]["task"]
    require(
        task not in s["selected"] and all(r["task"] == task for r in rows),
        "All variants must belong to the same task with no selection yet",
    )
    require(
        all(r["status"] in REVIEWABLE for r in current(s, task)),
        "Wait until all candidates have been reviewed before merging",
    )
    slug(variant)
    require(
        not any(r["variant"].lower() == variant.lower() for r in current(s, task)),
        "Use a new variant ID for the merge",
    )
    prefix = (task + "-" + variant).lower()
    require(
        not any(
            (r["task"] + "-" + r["variant"]).lower() == prefix and r["task"] != task for r in s["rows"]
        ),
        "Merge ID conflict",
    )
    for r in rows:
        verify_row(home, r)
        verify_dependencies(s, home, r)
    item = add_row(
        s,
        task_for(s, task),
        dict(id=variant, tool=clean(tool), reason=clean(reason), checks=["Merge and verify the sources"]),
        keys,
    )
    event(s, "merge", ", ".join(keys) + " · " + reason, item)
    return item


def select(s, home, key, reason):
    reason = clean(reason, "Comparison result using the same criteria")
    row = lookup(s, key, {"passed"})
    task = row["task"]
    require(
        s["phase"] == "active" and task not in s["selected"],
        "A variant has already been selected or the run is inactive",
    )
    pool = current(s, task)
    require(all(r["status"] in REVIEWABLE for r in pool), "Some candidates still need review")
    for r in pool:
        if r["status"] == "passed":
            verify_row(home, r)
            verify_dependencies(s, home, r)
    for r in pool:
        if r["status"] == "passed" and r is not row:
            r.update(status="rejected", next="Retain the original")
            event(s, "reject", "Selected instead · " + key, r)
        elif r["status"] == "failed":
            r["next"] = "Selected " + key + ". Keep failure evidence for this variant"
            event(s, "reject", r["next"], r)
    s["selected"][task] = key
    row.update(status="selected", next="Use only this version downstream", selection_reason=reason)
    event(s, "select", reason, row)


def affected(s, task):
    task_for(s, task)
    result = {task}
    while True:
        extra = {t["id"] for t in s["plan"]["tasks"] if result.intersection(t["depends"])} - result
        if not extra:
            return result
        result.update(extra)


def rework(s, task, reason, home=None):
    require(
        s["phase"] in {"active", "integrating"} and task in s["selected"],
        "Specify a task with a selected variant",
    )
    scope = affected(s, task)
    targets = [r for r in current(s) if r["task"] in scope]
    busy = [r["key"] for r in targets if r["status"] in LIVE or uncertain_release(r, home)]
    require(not busy, "Ask affected agents to stop at a checkpoint and run stop first · " + ", ".join(busy))
    reason = clean(reason, "Evidence of the failure requiring rework")
    event(s, "rework", task + " · " + reason + " · Invalidated tasks · " + ", ".join(sorted(scope)))
    for t in s["plan"]["tasks"]:
        tid = t["id"]
        if tid not in scope:
            continue
        chosen = s["selected"].pop(tid, None)
        rows = current(s, tid)
        for r in rows:
            r["status"] = "superseded"
            event(s, "invalidate", "Verification required again · " + reason, r)
        # A second upstream failure may reach a route already being rechecked.
        # Keep that route, not every variant from the original plan. Unselected
        # merges need fresh source reviews before they can be proposed again.
        routes = [lookup(s, chosen)] if chosen else [r for r in rows if not r["sources"]]
        for old in routes:
            new = add_row(
                s, t, dict(id=old["variant"], tool=old["tool"], reason=old["reason"], checks=old["checks"])
            )
            new["replaces"] = old["key"]
            new["previous_sources"] = list(old["sources"] or old.get("previous_sources", []))
            origin = "Previously selected " if chosen else "Replaces "
            event(s, "rework", origin + old["key"] + " · " + reason, new)
    if s["integration"]:
        event(s, "archive", "Retained failed integration directory " + s["integration"]["directory"])
    s.update(integration=None, acceptance={}, phase="active")


def verify_selected(s, home):
    require(len(s["selected"]) == len(s["plan"]["tasks"]), "Some tasks still need a selected variant")
    for t in s["plan"]["tasks"]:
        r = lookup(s, s["selected"][t["id"]], {"selected"})
        require(
            t["id"] == r["task"] and all(c["ack"] and c["retest"] for c in r["corrections"]),
            "Corrections remain unresolved",
        )
        verify_row(home, r)
        verify_dependencies(s, home, r)


def integrate(s, home):
    require(s["phase"] == "active", "Integration requires an active run")
    verify_selected(s, home)
    suffix = secrets.token_hex(5)
    folder = "releases/" + str(s["seq"] + 1) + "-" + suffix
    dest = safe(home, folder)
    dest.mkdir(parents=True, exist_ok=False)
    manifest = []
    for task, key in sorted(s["selected"].items()):
        row = lookup(s, key)
        for item in row["artifacts"]:
            src = safe(safe(home, row["directory"]), item["path"])
            relative = task + "/" + item["path"]
            out = safe(dest, relative)
            out.parent.mkdir(parents=True, exist_ok=True)
            with src.open("rb") as fin, out.open("xb") as fout:
                shutil.copyfileobj(fin, fout)
                fout.flush()
                os.fsync(fout.fileno())
            new = artifact(dest, relative)
            require(new["sha256"] == item["sha256"], "Artifact changed during copying")
            manifest.append(new)
    s.update(
        integration={
            "directory": folder,
            "artifacts": manifest,
            "sources": dict(s["selected"]),
            "at": now(),
        },
        phase="integrating",
        acceptance={},
    )
    event(
        s, "integration", "Selected variants integrated · " + folder + " · " + str(len(manifest)) + " files"
    )
    return s["integration"]


def _check_custom_inventory(directory, manifest):
    """Only the reserved custom delivery folder is closed to undeclared files."""
    root = safe(directory, "_final")
    if not root.exists() and not manifest:
        return
    require(root.is_dir(), "Invalid custom delivery directory")
    expected = {os.path.normcase(item["path"]) for item in manifest}
    pending = [root]
    while pending:
        for member in pending.pop().iterdir():
            relative = member.relative_to(directory).as_posix()
            path = safe(directory, relative)
            if path.is_dir():
                pending.append(path)
            else:
                key = os.path.normcase(relative)
                require(
                    key in expected,
                    "Unregistered file in the custom directory. Check it, "
                    "then register all files or move it out · " + relative,
                )
                expected.remove(key)
    require(not expected, "The custom delivery directory is missing registered files")


def assembled(s, home, paths, note):
    """Seal a custom assembled deliverable while retaining all original inputs."""
    require(s["phase"] == "integrating" and s["integration"], "Integrate first")
    verify_selected(s, home)
    integ = s["integration"]
    directory = safe(home, integ["directory"])
    verify(directory, integ["artifacts"])
    manifest = files(directory, paths)
    require(
        all(f["path"].startswith("_final/") for f in manifest),
        "Place custom deliverables under _final/ in the current integration directory",
    )
    note = clean(note)
    _check_custom_inventory(directory, manifest)
    integ["assembled"] = manifest
    s["acceptance"] = {}
    event(s, "integration", "Registered custom delivery and reset final review · " + note)
    for item in manifest:
        path = integ["directory"] + "/" + item["path"]
        event(s, "integration", f"Custom artifact · {path} · {item['size']} B · SHA-256 {item['sha256']}")


def verify_release_files(s, home):
    """Read-only integrity check, also usable after the task has closed."""
    data = s["integration"]
    require(
        data["sources"] == s["selected"], "The integrated sources no longer match the selected variants"
    )
    directory = safe(home, data["directory"])
    for k in ["artifacts", "assembled"]:
        if data.get(k):
            verify(directory, data[k])
    _check_custom_inventory(directory, data.get("assembled", []))


def verify_integration(s, home):
    require(s["phase"] == "integrating" and s["integration"], "The run is not in the integration phase")
    verify_selected(s, home)
    verify_release_files(s, home)


def accept(s, home, req, note):
    verify_integration(s, home)
    require(req in {x["id"] for x in s["plan"]["requirements"]}, "Unknown requirement")
    s["acceptance"][req] = clean(note, "Evidence for this requirement")
    event(s, "accept", req + " · " + note)


def deliver(s, home, note):
    verify_integration(s, home)
    require(
        set(s["acceptance"]) == {x["id"] for x in s["plan"]["requirements"]},
        "Some requirements still need review",
    )
    require(
        all(x.get("restored") for x in s["temporary"].values()),
        "Some temporary settings still need to be restored",
    )
    require(all(r["status"] in REVIEWABLE for r in current(s)), "Some tasks remain unresolved")
    note = clean(note)
    s["phase"] = "delivered"
    event(s, "deliver", "Final review passed · " + note)
    return s["integration"]
