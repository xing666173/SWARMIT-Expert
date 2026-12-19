#!/usr/bin/env python3
"""Install SWARM_IT in an explicitly selected Codex home. No login or hook approvals."""

from __future__ import annotations

import argparse
from functools import partial
import importlib.util
import os
from pathlib import Path
import stat
import sys


def _load_installer():
    """Only load the shipped installer. Never import install.py from the current project."""
    release = Path(__file__).resolve().parent
    target = release / "install.py"
    info = target.lstat()
    if (
        target.resolve(strict=True) != target
        or not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("请使用发行包中独立的 install.py")
    spec = importlib.util.spec_from_file_location("swarm_install", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.pycache_prefix = str(Path(__file__).resolve() / "no-cache")

installer = _load_installer()
require = installer.require


def checked_home(value, *, apply, allow_profile):
    root = Path(value)
    require(root.is_absolute() and root != root.parent, "请显式指定现有 CODEX_HOME 的绝对路径")
    require(not str(root).startswith(("\\\\", "//")), "仅支持本机目录")
    require(".." not in root.parts, "目标路径不能包含上级目录")
    installer.safe(Path(root.anchor), root.relative_to(root.anchor).as_posix())
    require(root.resolve(strict=True) == root and root.is_dir(), "请指定真实的本地目录")

    home = Path.home().resolve()
    profile = home / ".codex"
    require(root != home and root not in home.parents, "不能将主目录或其父目录作为 CODEX_HOME")
    require(not allow_profile or root == profile, "--allow-profile 仅适用于当前用户的 .codex")
    if root == profile:
        require(not apply or allow_profile, "写入默认用户目录需另外指定 --allow-profile")
    else:
        require(not root.is_relative_to(profile), "不可嵌套安装到当前用户的 .codex")
    require(
        not any(part.casefold() in {".agents", ".swarm-it"} for part in root.parts),
        "不可将 Skill 或任务记录目录当作 CODEX_HOME",
    )
    protected = {installer.SOURCE, home / ".config/codex"}
    if os.name == "nt":
        for key in ("SystemRoot", "ProgramData", "ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(key):
                protected.add(Path(os.environ[key]).resolve())
    else:
        protected |= {Path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/var/lib")}
    require(not any(root.is_relative_to(p) for p in protected), "禁止安装到系统或受保护目录")
    return root


class UserInstaller(installer.Installer):
    package = "skills/swarm-it"
    config_name = "hooks.json"
    control = ".swarm-it/install-user"
    parents = ("skills",)
    record_format = "swarm-it/user/1"
    scope = "用户"
    hook_factory = staticmethod(installer.hooks.user_config)

    def __init__(self, home, *, apply, allow_profile):
        self.root_of = partial(checked_home, apply=apply, allow_profile=allow_profile)
        super().__init__(home)

    def validate(self, record):
        # Never delete user files based only on an inventory in the target home.
        require(
            record.get("files") == installer.hashes(installer.package_files(installer.SOURCE, source=True)),
            "用户安装清单与当前发行包不符，请使用原安装包恢复",
        )
        return super().validate(record)


def run(home, *, apply=False, uninstall=False, merge_hooks=False, allow_profile=False):
    factory = partial(UserInstaller, apply=apply, allow_profile=allow_profile)
    result = installer.transact(factory, home, apply=apply, uninstall=uninstall, merge_hooks=merge_hooks)
    return f"CODEX_HOME = {home}\n{result}"


def main():
    parser = argparse.ArgumentParser(
        description="SWARM_IT 用户安装器。默认只预览，不写入信任或修改 config.toml。",
        allow_abbrev=False,
    )
    parser.add_argument("--home", required=True, help="现有 CODEX_HOME 的绝对路径")
    parser.add_argument("--apply", action="store_true", help="将通过检查的变更写入所选目录")
    parser.add_argument("--allow-profile", action="store_true", help="允许写入默认用户目录 .codex")
    parser.add_argument("--merge-hooks", action="store_true", help="备份并追加到现有 hooks.json")
    parser.add_argument("--uninstall", action="store_true", help="校验安装清单后卸载或恢复中断操作")
    try:
        print(run(**vars(parser.parse_args())))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        parser.exit(1, f"SWARM_IT 用户安装检查未通过。{exc}\n")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    main()
