#!/usr/bin/env python3
"""Exercise an isolated, unapproved task using the installed CLI, never a simulated positive grant."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
SKILL = ".agents/skills/swarm-it"
NAME = "smoke"
RECORDS = {"task_plan.md", "progress.md", "findings.md", "subExcel.md"}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(*args, expected=0):
    process = subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-X", "utf8", *map(str, args)],
        cwd=REPO,
        capture_output=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if process.returncode != expected:
        raise RuntimeError(f"{Path(args[0]).name} returned {process.returncode}, expected {expected}")
    return (process.stdout or process.stderr).decode("utf-8")


def board_state(url):
    match = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/([A-Za-z0-9_-]{32})/", url)
    check(match, "Unexpected viewer URL")
    client = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=4)
    try:
        client.request("GET", "/" + match[2] + "/state")
        response = client.getresponse()
        check(response.status == 200, "Viewer returned an error")
        state = json.loads(response.read())
        check(state["id"] == NAME, "Viewer displayed another run")
        return state
    finally:
        client.close()


def exercise(project, with_host):
    installed = project / SKILL
    script = installed / "scripts" / "swarm.py"
    install = [REPO / "install.py", "--root", project]

    def cli(*args, expected=0):
        return json.loads(run(script, "--root", project, "--run", NAME, *args, expected=expected))

    result = {
        "at": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "system": platform.system(),
        "host_probe": with_host,
        "scope": "Temporary unapproved project. Real CLI, files and loopback HTTP. No model turns or trust changes.",
    }
    run(*install)
    check(not any(project.iterdir()), "Preview wrote files")
    run(*install, "--apply")
    handlers = json.loads((project / ".codex/hooks.json").read_bytes())["hooks"]
    check(len(handlers) == 12 and script.is_file(), "Installation incomplete")
    result["installed_handlers"] = len(handlers)
    task = cli(
        "intake",
        "--goal",
        "Verify message time differences for three samples and retain the inputs for recalculation",
    )
    check(task["phase"] == "intake" and task["diagram"] is None, "Unexpected intake state")
    home = Path(task["directory"])
    verified = cli("verify")["verified"]
    check(set(verified) == RECORDS, "Missing projections at intake")
    started = cli("board", "start")
    try:
        before = board_state(started["url"])
        check(before["phase"] == "intake" and not before["rows"], "Wrong intake snapshot")
        cli("finding", "clarification", "Keep duplicate values")
        draft = cli(
            "revise",
            installed / "assets/plan.eight.json",
            "--reason",
            "Verified the samples and recalculation method",
        )
        page = Path(draft["diagram"]).read_bytes()
        check(draft["fingerprint"].encode() in page and not draft["confirmed"], "Invalid confirmation flow")
        record_hashes = cli("verify")["verified"]
        for name in RECORDS:
            actual = hashlib.sha256((home / name).read_bytes()).hexdigest()
            check(actual == record_hashes[name] and actual != verified[name], "Stale or mismatched " + name)
        after = board_state(started["url"])
        check(
            after["phase"] == "draft" and after["seq"] > before["seq"] and len(after["rows"]) == 8,
            "Snapshot did not follow plan update",
        )
        result.update(
            projected=sorted(verified),
            plan=draft["fingerprint"],
            viewer_phases=[before["phase"], after["phase"]],
            rows=len(after["rows"]),
        )
        watch = cli("watch")
        check(
            len(watch["dependency_ready"]) == 7 and watch["ready"] == [], "Unapproved task ready to start"
        )
        if with_host:
            # Preflight obtains the same read-only catalog as doctor and must
            # also reject the unapproved plan even if this host is permissive.
            gate = cli("preflight", expected=2)
            reg = gate["registration"]
            check(reg["skill"] and not gate["ok"], "Expected project skill discovery and a closed gate")
            check(
                not gate["receipts"] and "The user has not confirmed the current plan" in gate["issues"],
                "Missing gate evidence",
            )
            result["registration"] = reg
            result["gate_issues"] = gate["issues"]
            result["not_observed"] = gate["not_observed"]
            denied = cli("reserve", "--slots", 3, expected=2)
            check(
                "Dispatch and merging paused" in denied.get("error", ""), "Reservation did not fail safely"
            )
            check(all(r["status"] == "pending" for r in cli("status")["rows"]), "Denied work was reserved")
            result["denied_reservation"] = True
        cli("cancel", "--reason", "Completed the isolated installation test")
        last = board_state(started["url"])
        check(last["phase"] == "cancelled" and not last["confirmed"], "Cancellation not reflected")
        result["viewer_phases"].append(last["phase"])
        cli("unbind")
    finally:
        check(cli("board", "stop")["stopped"], "Viewer failed to stop")
    run(*install, "--uninstall", "--apply")
    check(not installed.exists() and not (project / ".codex/hooks.json").exists(), "Incomplete uninstall")
    result["records_retained"] = all((home / f).is_file() for f in RECORDS)
    check(result["records_retained"], "Records missing after uninstall")
    result["ok"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--with-host", action="store_true", help="Read Codex catalogs and check refusal to dispatch"
    )
    parser.add_argument(
        "--output", type=Path, help="Optional new UTF-8 JSON file. Existing files are preserved."
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="swarm-it-") as temp:
        result = exercise(Path(temp).resolve(), args.with_host)
    data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as target:
            target.write(data)
    print(data, end="")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
