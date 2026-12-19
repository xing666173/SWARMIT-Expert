"""Project hook definitions and the Codex stdin/stdout boundary.

Only the coordinator callback may modify the ledger. Neither generated hooks
nor the installer ever grant trust, make permission decisions, or replay raw
tool output into a developer message.
"""

from __future__ import annotations

import copy
import hashlib
import os
from pathlib import Path
import re
import shlex
import sys
from typing import Callable

from . import tool_guard

EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PermissionRequest",
    "PostToolUse",
    "PreCompact",
    "PostCompact",
    "SubagentStart",
    "SubagentStop",
    "Stop",
    "Interrupt",
    "SessionEnd",
)
FULL_CONTEXT_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "SubagentStart"})
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
CONTEXT_EVENTS = FULL_CONTEXT_EVENTS | TOOL_EVENTS
PREFIX = "SWARM_IT / "
USER_PREFIX = "SWARM_IT User / "
# Codex flat_tool_name concatenates the namespace and function with no
# separator. Match only known spellings, never an arbitrary MCP suffix.
_DISPATCH = frozenset(
    {
        "Agent",
        "spawn_agent",
        "resume_agent",
        "followup_task",
        "collaborationspawn_agent",
        "collaborationfollowup_task",
        "multi_agent_v1resume_agent",
    }
)
_FAULT = "SWARM_IT 无法核实当前记录。暂停派工与合并，检查项目状态和 hooks。"


def entrypoint(root: Path, script=None) -> Path:
    if script is not None:
        return Path(script).absolute()
    return Path(root).resolve() / ".agents" / "skills" / "swarm-it" / "scripts" / "swarm.py"


def codex_home() -> Path:
    raw = os.environ.get("CODEX_HOME")
    home = Path(raw).expanduser() if raw else Path.home() / ".codex"
    if not home.is_absolute():
        raise ValueError("CODEX_HOME 需要绝对路径")
    return home.resolve()


def user_entry(home: Path) -> Path:
    return home / "skills" / "swarm-it" / "scripts" / "swarm.py"


def installed_user() -> bool:
    """Scope follows the executing package, never the presence of project files."""
    entry = Path(__file__).resolve().parents[1] / "swarm.py"
    if entry == user_entry(codex_home()):
        return True
    home = entry.parents[3]
    if entry == user_entry(home) and (home / ".swarm-it/install-user/manifest.json").is_file():
        raise ValueError("入口与当前 CODEX_HOME 不匹配，请在原用户环境运行")
    return False


def _digest(directory: Path) -> str:
    """Mirror the short verification program below. Include all script assets."""
    manifest = []
    for item in directory.rglob("*"):
        if item.is_symlink() or item.resolve() != item:
            raise ValueError("scripts 不支持符号链接或目录联接")
        relative = item.relative_to(directory)
        if item.is_file() and "__pycache__" not in relative.parts:
            manifest.append((relative.as_posix(), hashlib.sha256(item.read_bytes()).hexdigest()))
    return hashlib.sha256(repr(sorted(manifest)).encode()).hexdigest()


# A project hook's trust hash covers the command, not the referenced script.
# Verify before importing project code. Keep the verifier in the reviewed
# command itself, with no input-derived Python source. Use an impossible cache
# path under the entrypoint file to prevent loading stale __pycache__ files.
_GUARD = (
    "import sys,runpy;from hashlib import sha256;from pathlib import Path;"
    "_,script,stamp,*args=sys.argv;p=Path(script);d=p.parent;files=list(d.rglob('*'));"
    "valid=p.is_file() and p.resolve()==p and all(not f.is_symlink() and f.resolve()==f for f in files);"
    "valid or sys.exit('SWARM_IT invalid script path');"
    "rows=sorted((f.relative_to(d).as_posix(),sha256(f.read_bytes()).hexdigest()) "
    "for f in files if f.is_file() and '__pycache__' not in f.relative_to(d).parts);"
    "sha256(repr(rows).encode()).hexdigest()==stamp or sys.exit('SWARM_IT script integrity failed');"
    "sys.pycache_prefix=str(p/'no-cache');sys.argv=[script,*args];"
    "runpy.run_path(script,run_name='__main__')"
)


def _command(args: list[str]) -> str:
    if any(any(ord(c) < 32 for c in arg) for arg in args):
        raise ValueError("hook 路径不能包含控制字符")
    if os.name != "nt":
        return shlex.join(args)
    # Codex's Windows PowerShell -Command transport. Avoid interpolated code
    # and paths with ambiguous quote or cmd.exe expansion characters.
    if any(any(c in arg for c in '"“”„‟%!') for arg in args):
        raise ValueError("Windows hook 路径含不支持的引号或环境变量展开字符")

    def quote(arg):
        return '"' + arg.replace(chr(96), chr(96) * 2).replace("$", chr(96) + "$") + '"'

    return "& " + " ".join(quote(arg) for arg in args)


def config(root, script=None, python=None, *, source=None) -> dict:
    """Generate this host's synchronous command handlers for hooks.json."""
    root = Path(root).resolve(strict=True)
    script = entrypoint(root, script)
    return _config(root, script, python, source, PREFIX, "hook")


def user_config(home, script=None, python=None, *, source=None) -> dict:
    """Pin the user code and home. No workspace is selected at install time."""
    home = Path(home).resolve(strict=True)
    entry = user_entry(home)
    if script is not None and Path(script).absolute() != entry:
        raise ValueError("用户脚本必须位于指定 CODEX_HOME 的 skills/swarm-it 内")
    return _config(home, entry, python, source, USER_PREFIX, "user-hook")


def _config(root, script, python, source, prefix, action):
    # Installation previews hash the package before any destination is written.
    entry = Path(source).absolute() if source is not None else script
    if not entry.is_file() or entry.is_symlink() or entry.resolve() != entry:
        raise ValueError("找不到安装目录中的独立 swarm.py")
    exe = Path(python or sys.executable).absolute()
    if not exe.is_file():
        raise ValueError("无法定位 Python 解释器")
    command = _command(
        [
            str(exe),
            "-I",
            "-B",
            "-S",
            "-X",
            "utf8",
            "-c",
            _GUARD,
            str(script),
            _digest(entry.parent),
            "--root",
            str(root),
            action,
        ]
    )
    return {
        "hooks": {
            event: [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": command,
                            "timeout": 3 if event in {"Interrupt", "SessionEnd"} else 10,
                            "statusMessage": prefix + event,
                        }
                    ]
                }
            ]
            for event in EVENTS
        }
    }


def merge(existing: dict, generated: dict) -> dict:
    """Append only missing groups. Refuse ambiguous or changed definitions."""
    if not isinstance(existing, dict) or not isinstance(existing.get("hooks", {}), dict):
        raise ValueError("已有 hooks.json 顶层结构无效")
    result = copy.deepcopy(existing)
    table = result.setdefault("hooks", {})
    for event, groups in table.items():
        if not isinstance(groups, list):
            raise ValueError("已有 hook 事件必须为数组")
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise ValueError("已有 hook 分组结构无效")
            for handler in group["hooks"]:
                if not isinstance(handler, dict):
                    raise ValueError("已有 hook 处理器结构无效")
                if str(handler.get("statusMessage", "")).startswith((PREFIX, USER_PREFIX)):
                    if group not in generated["hooks"].get(event, []) or groups.count(group) != 1:
                        raise ValueError("已有 SWARM_IT hook 已变化或重复，请复核后再安装")
    for event, groups in generated["hooks"].items():
        current = table.setdefault(event, [])
        for group in groups:
            if group not in current:
                current.append(copy.deepcopy(group))
    return result


def is_dispatch(tool: str | None) -> bool:
    """Recognize both namespaced and plain Codex dispatch calls."""
    return isinstance(tool, str) and tool.replace("::", ".").split(".")[-1] in _DISPATCH


def mail_alerts(state, keys, *, main):
    """Return only message identifiers. Visibility does not imply a receipt."""
    targets = {"main"} if main else keys
    alerts = {}
    if not targets:
        return alerts
    for item in state.get("messages", []):
        if item["version"] != state["plan"]["version"]:
            continue
        mid = item["id"]
        if not isinstance(mid, str) or not re.fullmatch(r"M[1-9][0-9]{0,17}", mid):
            continue
        if item["status"] == "pending":
            if item["recipient"] in targets:
                field = "inbox"
            elif main or item["sender"] in targets:
                field = "awaiting_receipt"
            else:
                continue
        elif item.get("needs_check") and main:
            field = "disposition"
        elif (
            item["status"] == "rejected"
            and not item.get("replacement")
            and (main or item["sender"] in targets)
        ):
            field = "rejected"
        else:
            continue
        alerts.setdefault(field, []).append(mid)
    return alerts


def _response(name: str, *, context="", warning="", deny="") -> dict:
    result = {}
    if deny and name == "PreToolUse":
        result["hookSpecificOutput"] = {
            "hookEventName": name,
            "permissionDecision": "deny",
            "permissionDecisionReason": deny[:512],
        }
    elif deny and name == "PreCompact":
        result.update({"continue": False, "stopReason": deny[:512]})
    elif context and name in CONTEXT_EVENTS:
        result["hookSpecificOutput"] = {
            "hookEventName": name,
            "additionalContext": context[:4096],
        }
    # Stop/SubagentStop must not manufacture a new user prompt. PermissionRequest
    # remains advisory. SessionEnd ignores stdout entirely.
    if (warning or deny) and name != "SessionEnd":
        result["systemMessage"] = (warning or deny)[:512]
    return result


def failure(name: str, tool_name: str | None = None) -> dict:
    """Event-specific failure signal, without disclosing exception text."""
    stop = name == "PreCompact" or (name == "PreToolUse" and (not tool_name or is_dispatch(tool_name)))
    return _response(name, warning=_FAULT, deny=_FAULT if stop else "")


def _metadata(root: Path, payload: dict) -> dict | None:
    # Never pass raw prompt, tool arguments/response, transcript paths, model
    # answer, or arbitrary extension fields on to the state writer.
    event = {"hook_event_name": payload["hook_event_name"]}
    for key in (
        "session_id",
        "turn_id",
        "agent_id",
        "agent_type",
        "tool_name",
        "tool_use_id",
        "parent_tool_use_id",
        "source",
        "trigger",
        "reason",
    ):
        value = payload.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > 512 or not value.isprintable():
            raise ValueError("无效的 hook 元数据")
        event[key] = value
    for key in ("stop_hook_active", "review_only"):
        if type(payload.get(key)) is bool:
            event[key] = payload[key]
    if not event.get("session_id"):
        raise ValueError("缺少当前 Codex 会话标识")
    if event["hook_event_name"].startswith("Subagent") and not event.get("agent_id"):
        raise ValueError("缺少子代理标识")
    cwd = Path(payload["cwd"])
    if not cwd.is_absolute() or not cwd.resolve().is_relative_to(root):
        return None
    event["cwd"] = str(cwd.resolve())
    if event["hook_event_name"] == "PreToolUse":
        event["_scripts"] = tool_guard.scripts(event.get("tool_name"), payload.get("tool_input"))
    return event


def handle(root, payload: dict, callback: Callable[[Path, dict], dict | None]) -> dict:
    """Return a protocol-safe JSON object. A missing active run is a no-op."""
    name = payload.get("hook_event_name") if isinstance(payload, dict) else None
    if name not in EVENTS:
        raise ValueError("不支持的 Codex hook 事件")
    try:
        root = Path(root).resolve(strict=True)
        event = _metadata(root, payload)
        if event is None:
            return {}
        output = callback(root, event)
        if output is None:
            return {}
        return _response(name, **{k: output.get(k, "") for k in ("context", "warning", "deny")})
    except Exception:
        return failure(name, payload.get("tool_name"))
