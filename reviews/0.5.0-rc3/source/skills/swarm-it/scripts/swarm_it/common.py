"""Shared data validation, safe paths and replace-on-success file writes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path


class SwarmError(ValueError):
    """A recoverable, user-facing workflow error."""


def require(condition, message):
    if not condition:
        raise SwarmError(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def age(when):
    if not when:
        return float("inf")
    delta = (datetime.now(timezone.utc) - datetime.fromisoformat(when)).total_seconds()
    return delta if delta >= -1 else float("inf")


def dumps(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def clean(value, field="内容", limit=4000):
    require(
        isinstance(value, str) and value.strip() and len(value) <= limit and "\x00" not in value,
        f"{field} 须为 1–{limit} 字符的非空文本",
    )
    return value.strip()


def slug(name):
    require(
        isinstance(name, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}", name)
        and not name.endswith(".")
        and not re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name),
        "编号仅支持字母、数字、点、短横线和下划线，开头须为字母或数字，最多 48 字符",
    )
    return name


def relative_parts(relative: str):
    """Reject aliases and parent segments without consulting the working directory."""
    require(isinstance(relative, str) and relative, "路径不能为空")
    for part in relative.replace("\\", "/").split("/"):
        require(
            part
            and part not in (".", "..")
            and ":" not in part
            and not part.endswith((" ", "."))
            and not re.search(r'[\x00-\x1f<>"|?*]', part)
            and not re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", part),
            "目录或文件名非法",
        )
        yield part


def safe(parent: Path, relative: str) -> Path:
    """Reject reparse points, including Windows junctions, under the chosen root."""
    current = parent
    for part in relative_parts(relative):
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        require(
            not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            f"拒绝符号链接或重解析点 {part}",
        )
    return current


def _target_bytes(path: Path):
    target = safe(path.parent, path.name)
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "目标文件异常或为硬链接 · " + path.name)
    return target.read_bytes()


def atomic(path: Path, value: str | bytes, *, expected=...):
    """An editor can save while staging the write or releasing a Windows sharing lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Callers that already inspected the original must pass those exact bytes.
    # A new snapshot here would silently make an intervening edit replaceable.
    if expected is ...:
        expected = _target_bytes(path)
    fd, name = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(value.encode("utf-8") if isinstance(value, str) else value)
            f.flush()
            os.fsync(f.fileno())
        for delay in (0.02, 0.05, 0.1, None):
            try:
                require(_target_bytes(path) == expected, "写入期间文件发生变化，请重新核对 · " + path.name)
                os.replace(temp, path)
                break
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    finally:
        temp.unlink(missing_ok=True)


def artifact(directory, relative):
    path = safe(directory, relative)
    require(path.is_file() and path.stat().st_nlink == 1, f"产物缺失或非独立文件 {relative}")
    with path.open("rb") as f:
        before = os.fstat(f.fileno())
        sha = hashlib.file_digest(f, "sha256").hexdigest()
        after = os.fstat(f.fileno())
    require(
        (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
        "读取过程中产物发生变化，请重新提交",
    )
    return {"path": relative.replace("\\", "/"), "size": before.st_size, "sha256": sha}
