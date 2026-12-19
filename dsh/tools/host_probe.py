"""Probe a real DSH CLI in a fresh home. No login or model credentials are used.

    python -B tools/host_probe.py --cli /absolute/path/to/dsh

The expected failures are the two native authentication gates. This probe
checks the installed host, including a real Cordis event and session resume.
It does not claim that the model invoked any registered tools.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


ACCOUNT_PATCH = [
    {"id": "authorization", "disabled": False},
    {"id": "deepseek-account", "disabled": False},
    {"id": "credentials", "disabled": False},
    {
        "id": "agent-default-model",
        "config": {"provider": "deepseek-account", "model": "deepseek-flash"},
    },
]

OBSERVER = r"""
import { appendFileSync } from 'node:fs'
export const inject = ['tools', 'subagents']
export function apply(ctx) {
  const observations = new URL('./observer.jsonl', import.meta.url)
  ctx.on('session/event', () => {
    const tools = ctx.tools.getAll().map(t => t.name)
    appendFileSync(observations, JSON.stringify(tools) + '\n')
  })
}
"""


def isolated_environment(base: Path) -> dict[str, str]:
    """Keep only host launcher essentials and redirect all app state."""
    allowed = {
        "COMSPEC",
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "OS",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    for name, directory in {
        "HOME": ".",
        "USERPROFILE": ".",
        "APPDATA": "data",
        "LOCALAPPDATA": "local",
        "XDG_CONFIG_HOME": "config",
        "XDG_CACHE_HOME": "cache",
        "XDG_DATA_HOME": "data",
        "TEMP": "temp",
        "TMP": "temp",
        "TMPDIR": "temp",
        "DSH_HOME": "dsh",
    }.items():
        path = base / directory
        path.mkdir(parents=True, exist_ok=True)
        env[name] = str(path)
    return env


def probe(launcher: Path, base: Path) -> dict:
    if not base.is_absolute() or any(base.iterdir()):
        raise ValueError("Choose a fresh, empty, absolute host directory")
    project = base / "project"
    project.mkdir()
    env = isolated_environment(base)

    def call(*args: str) -> tuple[int, str]:
        if launcher.suffix.lower() in (".bat", ".cmd"):
            if any(re.search(r'[&|<>^%!"\r\n]', s) for s in (str(launcher), *args)):
                raise ValueError("Unsafe argument for the Windows batch launcher")
        process = subprocess.run(
            [str(launcher), *args],
            cwd=project,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=90,
        )
        return process.returncode, process.stdout.decode("utf-8", "replace")

    status, version = call("--version")
    if status or not re.fullmatch(r"[\w.\-+ ]{1,80}", version.strip()):
        raise RuntimeError("Could not identify the DSH CLI")
    result = {"version": version.strip(), "profiles": {}, "turns": []}
    for profile in ("web", "sdk", "headless"):
        status, config = call("--profile", profile, "--dump-config")
        found = re.findall(r"^- id: ([\w-]+)", config, re.MULTILINE)
        if status or not found:
            raise RuntimeError(f"{profile} profile did not compose")
        result["profiles"][profile] = {"configured_entries_including_disabled": len(found)}

    plugin = base / "observer.mjs"
    plugin.write_text(OBSERVER, encoding="utf-8")
    patch = base / "observer.yml"
    observer = {"id": "host-probe", "name": plugin.as_uri()}
    patch.write_text(json.dumps([{"insert": [observer]}]), encoding="utf-8")
    account = base / "account.yml"
    account.write_text(json.dumps(ACCOUNT_PATCH), encoding="utf-8")
    observations = base / "observer.jsonl"
    tools = set()

    def turn(expected: str, *extra: str) -> str:
        observations.write_text("", encoding="utf-8")
        status, output = call("headless", "--patch", str(patch), *extra, "--json", "Hello")
        events = [json.loads(line) for line in output.splitlines() if line.strip()]
        phases = [e["phase"] for e in events if e.get("type") == "status"]
        sessions = [e["sessionId"] for e in events if e.get("type") == "session"]
        final = events[-1] if events else {}
        reason = final.get("reason", {})
        error = reason.get("error", {}).get("code")
        lines = observations.read_text(encoding="utf-8").splitlines()
        if (
            not status
            or not lines
            or final.get("type") != "final"
            or reason.get("kind") != "error"
            or error != expected
            or sessions != [final.get("sessionId")]
            or not sessions[0]
            or phases[:1] != ["turn_start"]
            or phases[-1:] != ["turn_end"]
        ):
            raise RuntimeError(f"Expected a native session ending in {expected}")
        for line in lines:
            tools.update(json.loads(line))
        result["turns"].append({"error": error, "events": len(lines), "phases": phases})
        return sessions[0]

    first = turn("MISSING_CREDENTIAL")
    if turn("MISSING_CREDENTIAL", "--session-id", first) != first:
        raise RuntimeError("Session ID changed on resume")
    result["session_resumed"] = True
    if turn("ACCOUNT_SIGN_IN_REQUIRED", "--patch", str(account)) == first:
        raise RuntimeError("Fresh account turn reused the earlier session")
    required = {"subagent", "list_agents", "wait_agent", "send_message"}
    if not tools.issuperset(required):
        raise RuntimeError(f"Missing host registrations: {sorted(required - tools)}")
    result["registered_tools"] = sorted(tools)
    result["model_inference"] = False
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default="dsh", help="official DSH launcher")
    args = parser.parse_args()
    executable = shutil.which(args.cli)
    if not executable:
        parser.error("DSH launcher not found. Provide its path with --cli.")
    with tempfile.TemporaryDirectory(prefix="swarm-dsh-") as tmp:
        summary = probe(Path(executable).absolute(), Path(tmp).resolve())
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
