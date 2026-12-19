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
        raise ValueError("Use the standalone install.py from the release package")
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
    require(
        root.is_absolute() and root != root.parent, "Specify the absolute path to an existing CODEX_HOME"
    )
    require(not str(root).startswith(("\\\\", "//")), "Only local directories are supported")
    require(".." not in root.parts, "The target path must not contain parent directory references")
    installer.safe(Path(root.anchor), root.relative_to(root.anchor).as_posix())
    require(
        root.resolve(strict=True) == root and root.is_dir(),
        "Specify an existing local directory without links",
    )

    home = Path.home().resolve()
    profile = home / ".codex"
    require(
        root != home and root not in home.parents,
        "CODEX_HOME cannot be the home directory or any of its parents",
    )
    require(
        not allow_profile or root == profile,
        "--allow-profile applies only to the current user's .codex directory",
    )
    if root == profile:
        require(
            not apply or allow_profile,
            "Writing to the default user directory also requires --allow-profile",
        )
    else:
        require(
            not root.is_relative_to(profile),
            "Cannot nest an installation inside the current user's .codex directory",
        )
    require(
        not any(part.casefold() in {".agents", ".swarm-it"} for part in root.parts),
        "A skill or task record directory cannot serve as CODEX_HOME",
    )
    protected = {installer.SOURCE, home / ".config/codex"}
    if os.name == "nt":
        for key in ("SystemRoot", "ProgramData", "ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(key):
                protected.add(Path(os.environ[key]).resolve())
    else:
        protected |= {Path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/var/lib")}
    require(
        not any(root.is_relative_to(p) for p in protected),
        "Cannot install in a system or protected directory",
    )
    return root


class UserInstaller(installer.Installer):
    package = "skills/swarm-it"
    config_name = "hooks.json"
    control = ".swarm-it/install-user"
    parents = ("skills",)
    record_format = "swarm-it/user/1"
    scope = "user"
    hook_factory = staticmethod(installer.hooks.user_config)

    def __init__(self, home, *, apply, allow_profile):
        self.root_of = partial(checked_home, apply=apply, allow_profile=allow_profile)
        super().__init__(home)

    def validate(self, record):
        # Never delete user files based only on an inventory in the target home.
        require(
            record.get("files") == installer.hashes(installer.package_files(installer.SOURCE, source=True)),
            "The user installation manifest differs from this release. Use the original package for recovery",
        )
        return super().validate(record)


def run(home, *, apply=False, uninstall=False, merge_hooks=False, allow_profile=False):
    factory = partial(UserInstaller, apply=apply, allow_profile=allow_profile)
    result = installer.transact(factory, home, apply=apply, uninstall=uninstall, merge_hooks=merge_hooks)
    return f"CODEX_HOME = {home}\n{result}"


def main():
    parser = argparse.ArgumentParser(
        description="Install SWARM_IT for a user. Defaults to a preview and never changes trust settings or config.toml.",
        allow_abbrev=False,
    )
    parser.add_argument("--home", required=True, help="Absolute path to an existing CODEX_HOME")
    parser.add_argument(
        "--apply", action="store_true", help="Apply the validated changes to the selected directory"
    )
    parser.add_argument(
        "--allow-profile", action="store_true", help="Allow writes to the default .codex user directory"
    )
    parser.add_argument(
        "--merge-hooks",
        action="store_true",
        help="Back up the existing hooks.json and append the new hooks",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Verify the manifest, then uninstall or recover an interrupted operation",
    )
    try:
        print(run(**vars(parser.parse_args())))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        parser.exit(1, f"SWARM_IT user installation check failed. {exc}\n")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    main()
