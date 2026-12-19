"""Recognize ordinary direct Python launches to prevent accidental charges.

Only case-folded basename digests cross the hook boundary. This deliberately
matches the same name in other directories. No path lookup, shell evaluation
or attempt to detect arbitrary code that might invoke the evaluator.
"""

import json
import ntpath
import re

from .common import digest

_TOOLS = {"bash", "shell", "local_shell", "shell_command", "exec_command", "powershell", "pwsh", "cmd"}
_SHELLS = {"sh", "bash", "zsh", "cmd", "powershell", "pwsh"}
_PYTHON = re.compile(r"(?:py|pythonw?|pypy)(?:\d+(?:\.\d+)*t?)?")
_HEREDOC = re.compile(r"""<<-?[ \t]*(['"]?)(\w+)\1[ \t]*$""")
# Match whole tokens. shlex consumes a comment's newline, strips Windows
# backslashes and can spend seconds concatenating a single large argument.
_TOKEN = re.compile(
    r"""#[^\n]*|[;&|\n]+|'[^']*'|"(?:[\\\x60]"|[^"])*+"|"""
    r"""(?:[\\\x60][ \t;&|'"]|[^\s;&|'"])++|['"]"""
)
_ESCAPE = re.compile(r"""[\\\x60]([ \t;&|'"])""")


def _name(path):
    # ntpath recognizes both separators even when replaying on POSIX.
    return ntpath.basename(path).casefold()


def direct(event: dict, evaluator: str) -> bool:
    return (
        event.get("hook_event_name") == "PreToolUse"
        and isinstance(evaluator, str)
        and digest(_name(evaluator)) in event.get("_scripts", ())
    )


def _commands(text):
    # Keep quoted newlines in a single argument. Skip literal here-document
    # bodies, which often contain examples of commands to run later.
    if "<<" in text:
        lines = iter(text.splitlines(keepends=True))
        kept = []
        for line in lines:
            kept.append(line)
            if start := _HEREDOC.search(line.rstrip()):
                for body in lines:
                    if body.strip() == start[2]:
                        break
        text = "".join(kept)
    # cmd.exe /s /c ""path to python.exe" "path to script.py""
    wrapped = re.fullmatch(r'\s*cmd(?:\.exe)?\s+(?:/[ds]\s+)*/c\s+"(".*)"\s*', text, re.I)
    if wrapped:
        text = wrapped[1]
    argv = []
    for match in _TOKEN.finditer(text):
        token = match[0]
        if token[0] == "#":
            continue
        if token[0] in ";&|\n":
            if argv:
                yield argv
                argv = []
        elif token[0] in "'\"":
            if len(token) == 1:  # Unmatched quote
                return
            argv.append(token[1:-1])
        else:
            argv.append(_ESCAPE.sub(r"\1", token))
    if argv:
        yield argv


def _launches(argv, depth=0):
    args = iter(argv)
    for word in args:
        exe = _name(word).removesuffix(".exe")
        if exe in {"env", "exec", "command"} or re.match(r"\w+=", word):
            continue
        if exe == "uv" and next(args, None) == "run":
            for option in args:
                if option in {"--project", "--directory", "--python", "-p", "--with", "--env-file"}:
                    next(args, None)
                elif not option.startswith("-"):
                    if depth < 4:
                        yield from _launches([option, *args], depth + 1)
                    return
            return
        if exe in _SHELLS and depth < 3:
            for flag in args:
                if flag.casefold() in {"-c", "-lc", "-command", "/c"}:
                    rest = list(args)
                    if len(rest) == 1 or (rest and exe in {"sh", "bash", "zsh"}):
                        for command in _commands(rest[0]):
                            yield from _launches(command, depth + 1)
                    else:
                        yield from _launches(rest, depth + 1)
                    break
            return
        if _PYTHON.fullmatch(exe):
            # Interpreter options end at the first script. Its arguments can
            # name the evaluator (e.g. swarm.py trial --execute) without a launch.
            for word in args:
                if word in {"-X", "-W", "--check-hash-based-pycs"}:
                    next(args, None)
                elif word == "--":
                    word = next(args, "")
                    break
                elif word in {"-", "--help", "--version", "-h", "-V"} or word.startswith(("-c", "-m")):
                    return
                elif not word.startswith("-"):
                    break
            else:
                return
        name = _name(word)
        if name.endswith(".py") and name.isprintable():
            yield digest(name)
        return


def scripts(tool: str | None, data) -> list[str]:
    """Extract only shell command fields from synthetic or host tool inputs."""
    if not tool or tool.casefold().replace("::", ".").rsplit(".", 1)[-1] not in _TOOLS:
        return []
    if isinstance(data, str) and data.lstrip().startswith(("{", "[")):
        try:
            data = json.loads(data)
        except (ValueError, RecursionError):
            return []
    if isinstance(data, dict):
        data = data.get("command", data.get("cmd", data.get("argv")))
    if isinstance(data, list) and all(isinstance(item, str) for item in data):
        commands = [data]  # Preserve argv boundaries, including spaces and shell punctuation.
    elif isinstance(data, str) and ".py" in data.casefold():
        commands = _commands(data)
    else:
        return []
    return list(dict.fromkeys(item for argv in commands for item in _launches(argv)))
