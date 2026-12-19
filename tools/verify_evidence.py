#!/usr/bin/env python3
"""Verify the bundled SWARM_IT experiment offline. Never execute archived code.

Checks internal consistency and changes relative to the reviewed record. Neither
the recorded events nor this verifier certify host trust or user authorization.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
import stat
import sys

DEFAULT = Path(__file__).resolve().parents[1] / "docs" / "evidence"
LOGS = (
    "field",
    "field-browser",
    "field-failure",
    "trace-compare",
    "trace-steer",
    "trace-resume",
    "native-interrupt",
    "native-restart",
)
# SHA-256 of the canonical English archive keyed by the eight log stems.
# See docs/test-report.md for the original digest and the translation history.
# Only update this constant after independent review of the new archive.
LOG_DIGEST = "f0b6222f2e67e36923e5619dfb0388d3f60f2adbbab493b9453e35d8ebb1777b"
WORK = {
    "P01-A-1": ("compute.py", "summary.json"),
    "P01-B-1": ("compute.py", "summary.json", "input.json", "parse_failure.txt", "rejected-input.txt"),
    "P01-C-1": ("compute.py", "summary.json"),
    "P02-A-1": ("reference.md",),
    "P03-A-1": ("checkpoint.txt",),
    "P03-A-2": ("verification.md",),
    "P03-A-3": ("verification.md",),
}
CHOSEN = {"P01": "P01-C-1", "P02": "P02-A-1", "P03": "P03-A-3"}


class EvidenceError(ValueError):
    """A required observation is absent, inconsistent, or changed."""


def require(ok, message):
    if not ok:
        raise EvidenceError(message)


def digest(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode("utf-8")).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj), "Duplicate JSON key")
    return obj


def plain(path, *, directory=False):
    info = path.lstat()
    require(
        not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "The archive contains a reparse point",
    )
    if directory:
        require(stat.S_ISDIR(info.st_mode), "Invalid archive directory")
    else:
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 1_000_000,
            "Invalid archive file or file exceeds the size limit",
        )
        return path.read_bytes()


def archive(folder, wanted):
    """Enumerate only the approved tree. No paths from unchecked JSON are opened."""
    directories = {str(p) for name in wanted for p in Path(name).parents}
    result = {}

    def scan(parent):
        plain(parent, directory=True)
        for entry in parent.iterdir():
            rel = entry.relative_to(folder)
            if str(rel) in directories:
                scan(entry)
            else:
                name = rel.as_posix()
                require(name in wanted, "Unlisted archive entry")
                result[name] = plain(entry)

    scan(folder)
    require(set(result) == wanted, "Missing archive files · " + ", ".join(sorted(wanted - result.keys())))
    return result


def moment(timestamp):
    value = datetime.fromisoformat(timestamp)
    require(value.utcoffset() is not None, "Missing time zone in event timestamp")
    return value


def timeline(events, field="at"):
    stamps = [moment(event[field]) for event in events]
    require(stamps and stamps == sorted(stamps), "Missing events or timestamps out of order")


def check_field(root, field, failure):
    require(
        field["phase"] == "delivered"
        and set(field["acceptance"]) == {"R1", "R2"}
        and digest(field["plan"]) == field["fingerprint"],
        "Unexpected field run outcome or plan fingerprint",
    )
    gates = field["gates"]
    require(
        gates["hooks"] == gates["persistent"] == "unknown" and gates["issues"],
        "The host gates must remain unverified in this isolated run",
    )
    rows = {r["key"]: r for r in field["rows"]}
    require(set(rows) == set(WORK) and len(rows) == len(field["rows"]), "Invalid work round manifest")
    final = field["integration"]
    require(
        field["selected"] == CHOSEN == final["sources"]
        and {k for k, r in rows.items() if r["status"] == "selected"} == set(CHOSEN.values()),
        "The selected variants do not match the integration sources",
    )
    require(
        rows["P01-C-1"]["sources"] == ["P01-A-1", "P01-B-1"]
        and all(rows[k]["status"] == "rejected" for k in rows["P01-C-1"]["sources"]),
        "Invalid merge sources",
    )
    require(
        rows["P03-A-2"]["replaces"] == "P03-A-1"
        and rows["P03-A-3"]["replaces"] == "P03-A-2"
        and rows["P03-A-1"]["agent"] != rows["P03-A-2"]["agent"],
        "Inconsistent interruption, reassignment or rework history",
    )
    events = field["events"]
    timeline(events)
    first, last = [e for e in events if e["kind"] == "integration"]
    rework = next(e for e in events if e["kind"] == "rework")
    require(
        moment(first["at"]) < moment(failure["at"]) <= moment(rework["at"]) < moment(last["at"])
        and events[-1]["kind"] == "deliver",
        "Unexpected order of drift and rework events",
    )
    old = re.search(r"releases/[0-9]+-[0-9a-f]{10}", first["message"])
    release = final["directory"]
    require(
        old
        and re.fullmatch(r"releases/[0-9]+-[0-9a-f]{10}", release)
        and release != old[0]
        and release in last["message"],
        "Invalid integration directory",
    )
    failed = old[0] + "/P03/verification.md"

    manifest = {}

    def register(group, directory, names):
        require(group["directory"] == directory, "Invalid working directory")
        items = group["artifacts"]
        require(
            {i["path"] for i in items} == set(names) and len(items) == len(names),
            "Invalid artifact manifest",
        )
        for item in items:
            manifest[directory + "/" + item["path"]] = item

    for key, names in WORK.items():
        register(rows[key], "work/" + key, names)
    work_count = len(manifest)
    sources = {
        task + "/" + name: "work/" + key + "/" + name for task, key in CHOSEN.items() for name in WORK[key]
    }
    register(final, release, sources)
    files = archive(root / "field", set(manifest) | {failed})
    for path, item in manifest.items():
        data = files[path]
        require(
            sha256(data).hexdigest() == item["sha256"] and len(data) == item["size"],
            "SHA-256 or size mismatch for " + path,
        )
    for target, source in sources.items():
        require(
            files[release + "/" + target] == files[source],
            "Integrated copy differs from the selected file · " + target,
        )
    before = files["work/P03-A-2/verification.md"]
    require(
        failure["path"] == "P03/verification.md"
        and failure["code"] == 1
        and "Artifact changed" in failure["error"]
        and before != files[failed]
        and sha256(before).hexdigest() == failure["before"].lower()
        and sha256(files[failed]).hexdigest() == failure["after"].lower(),
        "File drift test failed to match the rejection record and SHA-256 values",
    )
    sample = json.loads(files["work/P01-B-1/input.json"])
    require(sample == [2, 8, 2, 4], "Unexpected sample in the field run")
    for key in ("P01-A-1", "P01-B-1", "P01-C-1"):
        summary = json.loads(files["work/" + key + "/summary.json"], object_pairs_hook=unique)
        require(
            summary == dict(count=4, sum=16, mean=4, median=3),
            "The statistics disagree with the manual calculation",
        )
    return {"work_files": work_count, "release_files": len(sources), "drift_detected": True}


def check_browser(log, field):
    samples = log["samples"]
    timeline(samples, "utc")
    require(
        log["navigations"] == 1
        and not log["errors"]
        and log["responses"] == [200]
        and log["polls"] >= len(samples)
        and all(s["detail_open"] is True for s in samples),
        "Unexpected dashboard navigation, polling or detail view",
    )
    snapshots = [int(re.search(r"#([0-9]+)", s["label"])[1]) for s in samples]
    require(
        snapshots == sorted(set(snapshots)) and snapshots[-1] == field["seq"],
        "Unexpected dashboard sequence or final snapshot",
    )
    labels = {
        "reserved": "Reserved",
        "running": "Running",
        "blocked": "Blocked",
        "correcting": "Correcting",
        "submitted": "Awaiting review",
        "passed": "Passed",
        "rejected": "Not selected",
    }
    row = next(r for r in field["rows"] if r["key"] == "P01-B-1")
    timeline(row["history"])
    for s in samples:
        observed = [h for h in row["history"] if moment(h["at"]) <= moment(s["utc"])]
        require(
            observed and labels[observed[-1]["status"]] == s["status"],
            "The dashboard disagrees with the agent history",
        )
    sequence = [k for k, _ in groupby(s["status"] for s in samples)]
    phases = [k for k, _ in groupby(s["phase"] for s in samples)]
    require(
        sequence == list(labels.values())
        and phases == ["In progress", "Integrating", "In progress", "Integrating", "Delivered"],
        "Incomplete dashboard status sequence or integration and rework cycle",
    )
    return {"browser_polls": log["polls"], "browser_samples": len(samples)}


def ordered(log, label, *steps):
    """Match a subsequence in recorded order, including simultaneous timestamps."""
    records = iter(log)
    for event, qualifiers in steps:
        require(
            any(
                item["name"] == event and all(item.get(k) == v for k, v in qualifiers.items())
                for item in records
            ),
            label + " event missing or out of order · " + event,
        )


def collaboration(log, mode):
    root = log[0]["thread"]
    require(log[0]["name"] == "session", "Missing native session")
    activity = [e for e in log if e["name"] == "item/completed" and e.get("item") == "subAgentActivity"]
    require(
        all(e["thread"] == root and e["child"] != root for e in activity),
        "A native interaction belongs to the wrong thread",
    )
    children = [e["child"] for e in activity if e["activity"] == "started"]
    count = 2 if mode == "compare" else 1
    require(len(set(children)) == len(children) == count, "Unexpected number of child threads")
    intervals = []
    for child in children:
        actions = [e for e in activity if e["child"] == child]
        rounds = [e for e in log if e.get("thread") == child and e["name"].startswith("turn/")]
        expected = 2 if mode == "resume" else 1
        require(
            [(e["name"], e["status"]) for e in rounds]
            == [("turn/started", "inProgress"), ("turn/completed", "completed")] * expected,
            "Unexpected subagent turns or statuses",
        )
        times = [moment(e["at"]) for e in rounds]
        intervals.append(times[:2])
        kinds = {
            "compare": ["started", "completed"],
            "steer": ["started", "interacted", "completed"],
            "resume": ["started", "completed", "interacted", "completed"],
        }
        require(
            [a["activity"] for a in actions] == kinds[mode],
            "Unexpected subagent interaction order or target",
        )
        if mode == "steer":
            require(
                times[0] < moment(actions[1]["at"]) < times[1],
                "The interaction occurred outside the active turn",
            )
        if mode == "resume":
            require(
                times[1] < moment(actions[2]["at"]) < times[2],
                "The follow-up did not occur between turns on the same thread",
            )
    ordered(
        log,
        "Native root thread",
        ("thread/started", {"thread": root}),
        ("turn/started", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("answer", {"has_marker": True}),
    )
    if mode == "resume":
        ordered(
            log,
            "Context compaction",
            ("answer", {"has_marker": True}),
            ("turn/started", {"thread": root}),
            ("item/started", {"thread": root, "item": "contextCompaction"}),
            ("item/completed", {"thread": root, "item": "contextCompaction"}),
            ("turn/completed", {"thread": root, "status": "completed"}),
            ("turn/started", {"thread": root}),
            ("turn/completed", {"thread": root, "status": "completed"}),
            ("recall", {"has_marker": True}),
        )
    return intervals


def check_native(logs):
    for name in LOGS[3:]:
        timeline(logs[name])
    require(len({logs[k][0]["thread"] for k in LOGS[3:]}) == 5, "Native root threads must be distinct")
    intervals = collaboration(logs["trace-compare"], "compare")
    start = max(a for a, b in intervals)
    end = min(b for a, b in intervals)
    require(end > start, "The two child turns did not overlap")
    collaboration(logs["trace-steer"], "steer")
    collaboration(logs["trace-resume"], "resume")
    log = logs["native-interrupt"]
    root = log[0]["thread"]
    ordered(
        log,
        "Interruption",
        ("checkpoint", {"exact": True}),
        ("turn/started", {"thread": root}),
        ("partial-answer-observed", {}),
        ("turn/completed", {"thread": root, "status": "interrupted"}),
        ("rpc-error", {"method": "thread/resume", "code": -32600}),
        ("resume-unavailable", {}),
        ("turn/started", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("recall", {"same_thread": root, "exact": True}),
    )
    log = logs["native-restart"]
    root = log[0]["thread"]
    ordered(
        log,
        "Cold resume",
        ("created-new-test-thread", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("checkpoint", {"exact": True}),
        ("second-app-server-started", {}),
        ("resumed", {"thread": root}),
        ("turn/started", {"thread": root}),
        ("turn/completed", {"thread": root, "status": "completed"}),
        ("recall", {"exact": True}),
        ("test-thread-archived", {"thread": root}),
    )
    return {
        "overlap_ms": round((end - start).total_seconds() * 1000),
        "interaction_in_turn": True,
        "followup_and_compaction": True,
        "interrupt_recall": True,
        "interrupt_resume_rpc": -32600,
        "cold_resume_recall": True,
    }


def _verified_archive(root):
    """Keep the exact checked object for viewing, with no second disk read."""
    root = Path(root).absolute()
    try:
        plain(root, directory=True)
        logs = {name: json.loads(plain(root / (name + ".json")), object_pairs_hook=unique) for name in LOGS}
        files = check_field(root, logs["field"], logs["field-failure"])
        browser = check_browser(logs["field-browser"], logs["field"])
        native = check_native(logs)
        require(digest(logs) == LOG_DIGEST, "The log digest differs from the reviewed English archive")
        summary = {
            "ok": True,
            **files,
            **browser,
            **native,
            "scope": (
                "Offline check of the English archive. It cannot establish user authorization, "
                "event authenticity or whether new hooks fired."
            ),
        }
        return summary, logs["field"]
    except EvidenceError:
        raise
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        AttributeError,
        StopIteration,
        OverflowError,
        RecursionError,
    ) as exc:
        raise EvidenceError("Evidence is missing, unreadable or malformed · " + type(exc).__name__) from exc


def verify(root=DEFAULT):
    return _verified_archive(root)[0]


def _view(field):
    # Import only the bundled application, never anything in the evidence folder.
    scripts = Path(__file__).resolve().parents[1] / "skills" / "swarm-it" / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        from swarm_it import board, runtime
    finally:
        sys.path.pop(0)

    snapshot = runtime.public_state(field)
    date = moment(snapshot["updated_at"]).date().isoformat()
    notice = f"Archived snapshot · {date} · Historical field test only"
    snapshot["gates"]["issues"].insert(0, notice)
    with board.make_server(lambda: snapshot) as server:
        print(notice + ". Read-only local view. Press Ctrl+C to stop.")
        print(server.url, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verify archived SWARM_IT field tests, dashboard samples and Codex observations offline."
    )
    parser.add_argument("--root", type=Path, help="Evidence directory (default docs/evidence)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="Print verification results as JSON")
    mode.add_argument(
        "--view", action="store_true", help="Verify the default archive and open a read-only local view"
    )
    args = parser.parse_args(argv)
    if args.view and args.root is not None:
        parser.error("--view requires the default archive and cannot be used with --root")
    try:
        result, field = _verified_archive(args.root or DEFAULT)
    except EvidenceError as exc:
        result = {"ok": False, "error": str(exc)}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(
            "Verified {work_files} work files, {release_files} integrated files and the altered copy. "
            "The dashboard polled {browser_polls} times. Native child turns overlapped by {overlap_ms} ms.".format(
                **result
            )
        )
        print(
            "Verified mid-turn interaction, follow-up, compaction, same-thread continuation "
            "after interruption and cold resume. Explicit resume after interruption returned -32600."
        )
        print(result["scope"])
        if args.view:
            try:
                _view(field)
            except (ImportError, OSError, ValueError) as exc:
                print("Could not start the archive viewer · " + type(exc).__name__, file=sys.stderr)
                return 1
    else:
        print("Verification failed · " + result["error"], file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
