#!/usr/bin/env python3
"""Preview, install or remove the project-local SWARM_IT skill and hooks."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import sys

SOURCE = Path(__file__).resolve().parent / "skills" / "swarm-it"
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(SOURCE / "scripts"))

from swarm_it import __version__, hooks
from swarm_it.common import atomic, digest, dumps, require, safe

PACKAGE = ".agents/skills/swarm-it"
CONFIG = ".codex/hooks.json"
CONTROL = ".swarm-it/install"
INSTALL_FORMAT = "swarm-it/2"
PARENTS = (".agents", ".agents/skills", ".codex")

# Keep this standalone. Neither the target project nor tools/package.py supplies executable manifest code.
SKILL_CONTENTS = {
    "": "SKILL.md",
    "agents": "openai.yaml",
    "assets": "plan.example.json plan.eight.json plan.single.json",
    "references": "hooks.md operations.md planning.md",
    "scripts": "swarm.py",
    "scripts/swarm_it": (
        "__init__.py batch.py board.py codex.py common.py controller.py diagram.py discovery.py hooks.py "
        "model.py quality.py records.py runtime.py store.py user_routes.py exchange.py participation.py coordination.py concise.py"
    ),
    "scripts/swarm_it/web": "app.js index.html style.css tree.js tree.css",
}
SKILL_FILES = {
    (Path(folder) / name).as_posix() for folder, names in SKILL_CONTENTS.items() for name in names.split()
}
SKILL_DIRS = SKILL_CONTENTS.keys() - {""}


def project_root(value) -> Path:
    raw = Path(value).expanduser().absolute()
    require(not str(raw).startswith(("\\\\", "//")), "Choose a local project directory")
    root = raw.resolve(strict=True)
    require(
        raw == root and root.is_dir() and root.parent != root,
        "Specify an existing project directory. Links and drive roots are not allowed",
    )
    home = Path.home().resolve()
    protected = {home / ".agents", home / ".codex", home / ".config" / "codex"}
    if os.environ.get("CODEX_HOME"):
        protected.add(Path(os.environ["CODEX_HOME"]).expanduser().resolve())
    if os.name == "nt":
        for name in ("SystemRoot", "ProgramData", "ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(name):
                protected.add(Path(os.environ[name]).resolve())
    else:
        protected |= {Path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/var/lib")}
    require(
        root != home and root not in home.parents,
        "Cannot install in the home directory or any of its parents",
    )
    require(
        not any(p.casefold() in {".codex", ".agents", ".swarm-it"} for p in root.parts),
        "Cannot nest an installation inside a configuration directory",
    )
    for directory in protected:
        require(
            not root.is_relative_to(directory)
            and not any(directory.is_relative_to(root / p) for p in (".agents", ".codex", ".swarm-it")),
            "Target overlaps a system directory or global configuration",
        )
    require(not root.is_relative_to(SOURCE), "Cannot install inside the source skill in this release")
    return root


def read_file(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        f"Refusing a non-regular file or hard link at {path.name}",
    )
    return path.read_bytes()


def package_files(directory: Path, *, source=False) -> dict[str, bytes | None]:
    """Use paths from direct traversal, never from a manifest supplied by a project."""
    entries = {}

    def scan(parent):
        for child in sorted(parent.iterdir()):
            rel = child.relative_to(directory).as_posix()
            safe(directory, rel)
            is_dir = child.is_dir()
            if source:
                if is_dir and child.name == "__pycache__":
                    continue
                require(
                    rel in (SKILL_CONTENTS if is_dir else SKILL_FILES),
                    f"Release contains an unlisted file or directory at {rel}",
                )
            if is_dir:
                entries[rel] = None
                scan(child)
            else:
                data = read_file(child)
                require(data is not None, "An installation file changed during the scan")
                entries[rel] = data

    require(
        directory.is_dir() and directory.resolve() == directory and not directory.is_symlink(),
        "Could not find a standalone skill directory",
    )
    scan(directory)
    if source and (missing := SKILL_FILES - entries.keys()):
        raise ValueError(f"Release is missing {min(missing)}")
    return entries


def hashes(entries):
    return {name: digest(data) if data is not None else None for name, data in entries.items()}


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Refusing to rewrite JSON with duplicate keys")
        return obj

    result = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(result, dict), "The configuration or installation record must be a JSON object")
    return result


def merged(root, before, *, source=None, factory=hooks.config):
    original = decode(before) if before is not None else {}
    generated = factory(root, source=source)
    data = hooks.merge(original, generated)
    for name in hooks.EVENTS:
        require(
            len(data["hooks"][name]) == len(original.get("hooks", {}).get(name, [])) + 1,
            "Stopped because an unrelated hook already uses this name",
        )
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


@contextmanager
def lock(root):
    """Prevent concurrent installer jobs. No lock or cache writes for previews."""
    base = safe(root, ".swarm-it")
    base.mkdir(mode=0o700, exist_ok=True)
    path = safe(base, "install.lock")
    token = f"SWARM_IT installer {os.getpid()}\n".encode()
    try:
        handle = path.open("xb")
    except FileExistsError as exc:
        raise ValueError(
            "An installation lock exists. Check for another installer or see the installation guide for stale locks"
        ) from exc
    opened = None
    ready = False
    try:
        with handle as f:
            opened = path.lstat()
            f.write(token)
        ready = True
        yield
    finally:
        # A short write or close failure must not leave our partial lock.
        current = read_file(path)
        if (
            opened is not None
            and current is not None
            and (current == token or (not ready and token.startswith(current)))
            and os.path.samestat(opened, path.lstat())
        ):
            path.unlink()


class Installer:
    """Share the same staging, inventory, backup and recovery checks across scopes."""

    package = PACKAGE
    config_name = CONFIG
    control = CONTROL
    parents = PARENTS
    record_format = INSTALL_FORMAT
    scope = "project"
    root_of = staticmethod(project_root)
    hook_factory = staticmethod(hooks.config)

    def __init__(self, root):
        self.root = self.root_of(root)
        self.skill = safe(self.root, self.package)
        self.config = safe(self.root, self.config_name)
        self.meta = safe(self.root, self.control)
        self.manifest = safe(self.meta, "manifest.json")
        self.backup = safe(self.meta, "hooks.before.json")
        self.staged = safe(self.meta, "package")
        self.cleanup_base = not safe(self.root, ".swarm-it").exists()

    def merged(self, before, *, source=None):
        return merged(self.root, before, source=source, factory=self.hook_factory)

    def validate(self, record: dict):
        """Check the entire package and configuration before changing anything."""
        require(
            record.get("root") == digest(str(self.root)),
            "The installation record belongs to a different directory",
        )
        # Older installers also check the format, but not the exact inventory.
        # A new generation stops them from removing this release by mistake.
        require(
            record.get("format") == self.record_format and record.get("version") == __version__,
            "The installation record format or release version does not match. Check the package and use the original version to preview the uninstall",
        )
        require(
            isinstance(record.get("created"), list)
            and set(record["created"]) <= set(self.parents) | {".swarm-it"},
            "Invalid installation directory record",
        )
        phase = record.get("phase")
        require(phase in ("installing", "installed", "removing"), "Unknown installation phase")
        require(
            {p.name for p in self.meta.iterdir()} <= {"manifest.json", "hooks.before.json", "package"},
            "The installation record directory contains unknown files",
        )
        # A historical inventory may include unrelated local drafts. Only
        # this release's known files and directories are eligible for removal.
        files = record.get("files")
        require(
            isinstance(files, dict)
            and files.keys() == SKILL_FILES | SKILL_DIRS
            and all(files[name] is None for name in SKILL_DIRS)
            and all(
                isinstance(files[name], str) and re.fullmatch("[0-9a-f]{64}", files[name])
                for name in SKILL_FILES
            ),
            "Installed files differ from the release manifest. Save and review local files, then use the original version to preview the uninstall",
        )
        current = read_file(self.config)
        prior = read_file(self.backup)
        before = record["before"]
        current_hash = digest(current) if current is not None else None
        require(
            current_hash == record["after"] or (phase != "installed" and current_hash == before),
            "Stopped because hooks.json changed externally. Review it manually",
        )
        if prior is None and phase != "installed" and current_hash == before:
            prior = current  # Interrupted before backup, or after restoration.
        require(
            (digest(prior) if prior is not None else None) == before,
            "The original hooks backup is missing or has changed",
        )
        require(
            not (self.staged.exists() and self.skill.exists()),
            "The staging directory conflicts with the installed skill",
        )
        location = self.staged if self.staged.exists() else self.skill
        entries = hashes(package_files(location)) if location.exists() else {}
        require(
            entries.items() <= record["files"].items(),
            "Stopped because the package contains changes, links or extra files",
        )
        if phase == "installed" or current_hash == record["after"]:
            require(
                location == self.skill and entries == record["files"],
                "Stopped because the package is incomplete",
            )
            require(
                self.merged(prior) == current,
                "The interpreter, command or backup differs from the installation",
            )
        return prior

    def restore(self, record, *, expected):
        require(
            read_file(self.manifest) == expected, "The installation record changed. Keeping the original"
        )
        before = self.validate(record)
        record = {**record, "phase": "removing"}
        removing = dumps(record).encode("utf-8")
        atomic(self.manifest, removing, expected=expected)
        current = read_file(safe(self.root, self.config_name))
        if current != before:
            require(current is not None and digest(current) == record["after"], "hooks.json changed")
            if before is None:
                self.config.unlink()
            else:
                atomic(self.config, before, expected=current)
        require(
            read_file(self.config) == before, "Could not restore the original hooks. Keeping the backup"
        )
        for directory in (safe(self.root, self.package), safe(self.root, self.control + "/package")):
            if directory.exists():
                entries = hashes(package_files(directory))
                require(
                    entries.items() <= record["files"].items(), "Detected external changes before cleanup"
                )
                for rel in sorted(entries, key=lambda p: p.count("/"), reverse=True):
                    path = safe(directory, rel)
                    if entries[rel] is None:
                        path.rmdir()
                    else:
                        require(
                            digest(read_file(path)) == entries[rel],
                            "Detected external changes during cleanup",
                        )
                        path.unlink()
                directory.rmdir()
        self.cleanup_base = ".swarm-it" in record["created"]
        for name in reversed(self.parents):
            directory = safe(self.root, name)
            if name in record["created"] and directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        # Package cleanup can take time. Recheck before discarding recovery data.
        require(
            read_file(safe(self.root, self.config_name)) == before,
            "hooks.json changed during cleanup. Keeping the backup",
        )
        if self.backup.exists():
            require(read_file(self.backup) == before, "The backup changed during cleanup")
            self.backup.unlink()
        require(read_file(self.manifest) == removing, "The installation record changed")
        try:
            self.manifest.unlink()
            self.meta.rmdir()
        except BaseException:
            if self.meta.is_dir() and not self.manifest.exists():
                atomic(self.manifest, removing, expected=None)
            raise

    def install(self, files, before, after):
        record = {
            "format": self.record_format,
            "version": __version__,
            "phase": "installing",
            "root": digest(str(self.root)),
            "files": hashes(files),
            "before": digest(before) if before is not None else None,
            "after": digest(after),
            "created": [d for d in self.parents if not safe(self.root, d).exists()],
        }
        if self.cleanup_base:
            record["created"].append(".swarm-it")
        installing = dumps(record).encode("utf-8")
        self.meta.mkdir(mode=0o700)
        try:
            atomic(self.manifest, installing, expected=None)
            if before is not None:
                atomic(self.backup, before, expected=None)
                require(read_file(self.backup) == before, "Failed to verify the original hooks backup")
            self.staged.mkdir()
            for name, data in files.items():
                path = safe(self.staged, name)
                if data is None:
                    path.mkdir()
                else:
                    atomic(path, data, expected=None)
            for name in self.parents:
                safe(self.root, name).mkdir(exist_ok=True)
            require(not safe(self.root, self.package).exists(), "The target skill already exists")
            self.staged.rename(self.skill)
            require(hashes(package_files(self.skill)) == record["files"], "Package verification failed")
            require(self.merged(before) == after, "The installation source changed")
            require(
                read_file(safe(self.root, self.config_name)) == before, "Hooks changed during installation"
            )
            atomic(self.config, after, expected=before)
            self.validate(record)
            atomic(
                self.manifest,
                dumps({**record, "phase": "installed"}),
                expected=installing,
            )
        except BaseException as exc:
            if self.manifest.exists():
                # Leave an interrupted transaction available for --uninstall.
                if isinstance(exc, Exception):
                    self.restore(record, expected=installing)
            elif not any(self.meta.iterdir()):
                self.meta.rmdir()
            raise

    def run(self, *, apply, uninstall, merge_hooks):
        require(not (uninstall and merge_hooks), "Cannot use --merge-hooks with --uninstall")
        if self.meta.exists():
            raw = read_file(self.manifest)
            require(raw is not None, "The installation directory exists but lacks a valid manifest")
            record = decode(raw)
            prior = self.validate(record)
            if uninstall:
                if apply:
                    self.restore(record, expected=raw)
                    return f"Uninstalled SWARM_IT at {self.scope} scope and restored the original hooks. Task records retained."
                return "This will remove the installation, restore the original hooks and keep all task records."
            require(
                record["phase"] == "installed",
                "The previous operation was interrupted. Preview recovery with --uninstall first",
            )
            require(
                hashes(package_files(SOURCE, source=True)) == record["files"]
                and digest(self.merged(prior, source=SOURCE / "scripts/swarm.py")) == record["after"],
                "The release package changed. Use the original version to uninstall before reinstalling",
            )
            return f"The current version is already installed at {self.scope} scope. No changes needed. Verify trust and execution receipts separately."
        require(
            not self.skill.exists(),
            "Refusing to take over or overwrite an existing skill with the same name",
        )
        if uninstall:
            return "No SWARM_IT installation record found. Nothing to uninstall."
        before = read_file(self.config)
        require(
            before is None or merge_hooks, "hooks.json already exists. Specify --merge-hooks to merge it"
        )
        files = package_files(SOURCE, source=True)
        require(
            files.get("SKILL.md") and files.get("scripts/swarm.py"),
            "The release is missing SKILL.md or swarm.py",
        )
        after = self.merged(before, source=SOURCE / "scripts/swarm.py")
        if apply:
            self.install(files, before, after)
            return f"SWARM_IT {self.scope} installation complete. Restart Codex, review each hook in Hooks settings or /hooks, then verify that it fires."
        action = "back up and extend" if before is not None else "create"
        return f"This will copy {self.package} and {action} {self.config_name} with {len(hooks.EVENTS)} hook commands. No changes written."


def transact(factory, root, *, apply, uninstall, merge_hooks):
    options = dict(apply=apply, uninstall=uninstall, merge_hooks=merge_hooks)
    job = factory(root)
    if not apply:
        return job.run(**options)
    # Reject obvious conflicts before creating even a temporary lock.
    preview = job.run(**{**options, "apply": False})
    if uninstall and not job.meta.exists():
        return preview
    try:
        with lock(job.root):
            # Re-check paths after acquiring the lock.
            checked = factory(job.root)
            checked.cleanup_base = job.cleanup_base
            try:
                return checked.run(**options)
            finally:
                job.cleanup_base = checked.cleanup_base
    finally:
        base = safe(job.root, ".swarm-it")
        if job.cleanup_base and base.is_dir() and not any(base.iterdir()):
            base.rmdir()


def run(root, *, apply=False, uninstall=False, merge_hooks=False):
    return transact(Installer, root, apply=apply, uninstall=uninstall, merge_hooks=merge_hooks)


def main():
    parser = argparse.ArgumentParser(
        description="Install SWARM_IT for a project. Defaults to a preview and never grants hook trust."
    )
    parser.add_argument("--root", required=True, help="Existing local project directory")
    parser.add_argument("--apply", action="store_true", help="Apply the validated changes")
    parser.add_argument(
        "--merge-hooks",
        action="store_true",
        help="Back up the project's existing hooks.json and append the new hooks",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Verify the manifest, then uninstall or recover an interrupted operation",
    )
    try:
        print(run(**vars(parser.parse_args())))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        parser.exit(1, f"SWARM_IT installation check failed. {exc}\n")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    main()
