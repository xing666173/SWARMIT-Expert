"""Read-only discovery via an independent local Codex app-server connection."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from . import __version__, hooks


class ProtocolError(Exception):
    """Fixed, safe diagnostic text. Never log raw RPC replies or stderr."""


def _exchange(proc, root: Path) -> tuple[dict, dict, dict]:
    """Send requests sequentially. Never start a turn or accept a server request."""

    def send(message):
        proc.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        proc.stdin.flush()

    def request(number, method, params):
        send({"id": number, "method": method, "params": params})
        for _ in range(256):
            line = proc.stdout.readline(16 * 1024 * 1024)
            if not line.endswith(b"\n"):
                raise ProtocolError("Codex returned an incomplete JSON line")
            body = json.loads(line)
            if not isinstance(body, dict):
                raise ProtocolError("Malformed Codex RPC message")
            if "method" in body and "id" not in body:
                continue  # Notification unrelated to this request.
            if (
                "method" in body
                or type(body.get("id")) is not int
                or body["id"] != number
                or "error" in body
                or not isinstance(body.get("result"), dict)
            ):
                raise ProtocolError(f"Codex {method} failed. Check the version and permissions")
            return body["result"]
        raise ProtocolError("Codex did not return a matching RPC response in time")

    hello = request(
        1,
        "initialize",
        {
            "clientInfo": {"name": "swarm_it_check", "version": __version__},
            "capabilities": {"experimentalApi": False},
        },
    )
    send({"method": "initialized", "params": {}})
    scope = {"cwds": [str(root)]}
    configured = request(2, "hooks/list", scope)
    skills = request(3, "skills/list", {**scope, "forceReload": True})
    return hello, configured, skills


def _query(root: Path, executable, timeout: float) -> tuple[dict, dict, dict]:
    """Bound the entire exchange, including a server that never sends a line."""
    program = shutil.which(os.fspath(executable))
    if not program:
        raise ProtocolError("Could not find the local Codex CLI")
    binary = Path(program).resolve(strict=True)
    if binary.is_relative_to(root) or (os.name == "nt" and binary.suffix.lower() != ".exe"):
        raise ProtocolError("Use a trusted Codex executable outside the project directory")
    result = []
    with subprocess.Popen(
        [str(binary), "app-server", "--stdio"],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:

        def communicate():
            try:
                result.append(_exchange(proc, root))
            except Exception as exc:
                result.append(exc)

        worker = threading.Thread(target=communicate, daemon=True)
        worker.start()
        try:
            worker.join(timeout)
            if worker.is_alive():
                raise ProtocolError("Codex discovery timed out. Check app-server")
            proc.stdin.close()
            if isinstance(result[0], Exception):
                raise result[0]
            return result[0]
        finally:
            # The child is our dedicated server. Never attach to or shut down
            # the desktop's shared daemon.
            if worker.is_alive() or not proc.stdin.closed:
                proc.kill()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
            worker.join(1)


def _same_path(raw, expected: Path) -> bool:
    """Compare local paths without opening arbitrary paths supplied by RPC."""
    if not isinstance(raw, str) or not raw:
        return False
    return os.path.normcase(os.path.normpath(raw)) == os.path.normcase(str(expected))


def _entry(reply: dict, root: Path, key: str) -> dict:
    items = reply.get("data")
    if not isinstance(items, list) or len(items) != 1:
        raise ProtocolError(f"Could not determine the project scope for {key}/list")
    entry = items[0]
    if not isinstance(entry, dict) or not _same_path(entry.get("cwd"), root):
        raise ProtocolError(f"The project directory returned by {key}/list does not match")
    if not isinstance(entry.get(key), list) or not isinstance(entry.get("errors"), list):
        raise ProtocolError(f"{key}/list returned an incomplete response")
    return entry


def _hook_status(root: Path, event: str, group: dict, catalog: list, *, user_home=None) -> dict:
    """Match the normalized Windows or POSIX command and exact project source."""
    expected = group["hooks"][0]
    wire_event = event[0].lower() + event[1:]
    candidates = [
        row
        for row in catalog
        if row.get("statusMessage") == expected["statusMessage"]
        or (row.get("eventName") == wire_event and row.get("command") == expected["command"])
    ]
    row = candidates[0] if len(candidates) == 1 else {}
    digest = row.get("currentHash")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        digest = None
    source = row.get("source")
    trust = row.get("trustStatus")
    location = (user_home if user_home is not None else root / ".codex") / "hooks.json"
    matches = bool(
        row.get("eventName") == wire_event
        and _same_path(row.get("sourcePath"), location)
        and source == ("user" if user_home is not None else "project")
        and row.get("isManaged") is False
        and row.get("handlerType") == "command"
        and row.get("async") is False
        and row.get("command") == expected.get("commandWindows", expected["command"])
        and row.get("statusMessage") == expected["statusMessage"]
        and row.get("timeoutSec") == expected["timeout"]
        and row.get("matcher") == group.get("matcher")
        and row.get("additionalContextLimit") is None
        and digest
    )
    enabled = row.get("enabled") is True
    return {
        "ok": matches and enabled and trust == "trusted",
        "matches": matches,
        "enabled": enabled,
        "hash": digest,
        "count": len(candidates),
        "trust": trust if trust in ("trusted", "managed", "untrusted", "modified") else "unknown",
        "source": source if source in ("project", "user", "system", "plugin") else "unknown",
    }


def _other_scope(row, root, user_home):
    """Only tolerate an explicitly enabled, path-identifiable other scope."""
    if row.get("enabled") is not True or row.get("pluginId") is not None:
        return False
    other = row.get("path")
    if user_home is not None:
        return row.get("scope") == "repo" and any(
            _same_path(other, base / ".agents/skills/swarm-it/SKILL.md") for base in (root, *root.parents)
        )
    return row.get("scope") == "user" and _same_path(other, hooks.codex_home() / "skills/swarm-it/SKILL.md")


def inspect(root, script=None, python=None, *, executable="codex", timeout=20, user_home=None) -> dict:
    """Inspect registration and trust. Invocation and readback require separate receipts."""
    errors = []
    report = {
        "ok": False,
        "skill": False,
        "hooks": {},
        "errors": errors,
        "version": None,
        "warnings": 0,
    }
    try:
        root = Path(root).resolve(strict=True)
        if user_home is not None:
            user_home = Path(user_home).resolve(strict=True)
            if user_home != hooks.codex_home():
                raise ProtocolError("Use the current session's CODEX_HOME to check the user installation")
            expected = hooks.user_config(user_home, script, python)
            script = hooks.user_entry(user_home)
        else:
            script = hooks.entrypoint(root, script)
            expected = hooks.config(root, script, python)
        report["scope"] = "user" if user_home is not None else "repo"
        hello, configured, skills = _query(root, executable, timeout)
        # The leading product may be the host (e.g. Codex Desktop). The final
        # parenthesized client version belongs to this probe, not the runtime.
        user_agent = hello.get("userAgent")
        version = re.match(
            r"^[^/()\r\n]{1,128}/([0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.+-]+)?)(?=\s|$)",
            user_agent if isinstance(user_agent, str) else "",
        )
        report["version"] = version.group(1) if version else None
        layer = _entry(configured, root, "hooks")
        skill_layer = _entry(skills, root, "skills")
        if layer["errors"]:
            errors.append("Codex encountered errors while loading the hook configuration")
        skill_path = script.parent.parent / "SKILL.md"
        load_errors = sum(
            _same_path(error.get("path"), skill_path)
            for error in skill_layer["errors"]
            if isinstance(error, dict)
        )
        report["warnings"] = len(layer.get("warnings", [])) + len(skill_layer["errors"]) - load_errors
        # Only an explicit false rules out a competing installation.
        targets = [
            row
            for row in skill_layer["skills"]
            if row.get("name") == "swarm-it" and row.get("enabled") is not False
        ]
        others = [row for row in targets if _other_scope(row, root, user_home)]
        if others:
            report["other_scope"] = len(others)
            report["warnings"] += len(others)
            targets = [row for row in targets if row not in others]
        report["skill"] = (
            not load_errors
            and len(targets) == 1
            and targets[0].get("enabled") is True
            and targets[0].get("scope") == report["scope"]
            and _same_path(targets[0].get("path"), skill_path)
            and targets[0].get("pluginId") is None
        )
        if load_errors:
            errors.append("skills/list reported a load error for this installation of swarm-it")
        elif not report["skill"]:
            errors.append(
                "skills/list could not identify a single enabled copy of swarm-it in the requested scope"
            )
        for event, groups in expected["hooks"].items():
            status = _hook_status(root, event, groups[0], layer["hooks"], user_home=user_home)
            report["hooks"][event] = status
        if not all(record["ok"] for record in report["hooks"].values()):
            errors.append(
                "In Codex Hooks settings, check each hook's scope, command, enabled state, and trust status"
            )
        report["ok"] = not errors
    except ProtocolError as exc:
        errors.append(str(exc))
    except Exception:
        # No raw server errors or command strings in the dashboard or state.
        errors.append(
            "Could not verify the installation directory, script integrity, or Codex RPC metadata"
        )
    return report
