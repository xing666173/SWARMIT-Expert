"""Install SWARMIT in an explicit, isolated DeepSeek Harness home. Preview by default."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys


ROOT = Path(__file__).resolve().parent
SKILL = Path("skills/swarm-it")
EXTENSION = Path("swarm-it")
MANIFEST = EXTENSION / "installation.json"
PATCH = EXTENSION / "cordis.patch.yml"
BRIDGE = SKILL / "scripts/dsh_bridge.py"
ENTRY = EXTENSION / "plugin/index.mjs"
FORMAT = "swarm-it.dsh-install.v1"
MODULES = (
    "__init__ batch board budget codex common concise contacts controller coordination diagram discovery "
    "dsh exchange guidance hooks model monitor participation pulse quality reading records runtime store "
    "tool_guard usage user_routes"
).split()
RUNTIME_FILES = (
    "SKILL.md",
    "references/dsh.md",
    "assets/plan.four.json",
    "assets/plan.eight.json",
    "scripts/dsh_bridge.py",
    "scripts/swarm.py",
    *(f"scripts/swarm_it/{module}.py" for module in MODULES),
    *(
        f"scripts/swarm_it/web/{file}"
        for file in ("app.js", "index.html", "style.css", "tree.css", "tree.js")
    ),
)


def checked(path: Path) -> Path:
    """Reject symlinks and Windows junctions before any file is read or replaced."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Use an absolute path without '..': {path}")
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Refusing to follow a link or reparse point: {part}")
    return path.resolve()


def isolated_home(raw: Path) -> Path:
    home = checked(raw)
    private = {Path.home() / ".dsh", Path.home() / ".codex", Path.home() / ".agents"}
    if os.getenv("CODEX_HOME"):
        private.add(Path(os.environ["CODEX_HOME"]))
    if (
        home in {Path.home().resolve(), Path(home.anchor)}
        or any(home.is_relative_to(p.resolve()) for p in private)
        or any(s.lower() in {".codex", ".agents"} for s in home.parts)
        or home == ROOT
        or ROOT.is_relative_to(home / SKILL)
        or ROOT.is_relative_to(home / EXTENSION)
        or home.is_relative_to(ROOT / "skills")
        or home.is_relative_to(ROOT / "plugin")
    ):
        raise ValueError("Choose a separate DSH test home outside your user installations and source tree")
    if home.exists() and not home.is_dir():
        raise ValueError("DSH home must be a directory")
    return home


def encoded(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def files_below(folder: Path, *, managed: bool = False):
    """Walk actual directories only. Do not omit hidden files when checking ownership."""
    checked(folder)
    if not folder.is_dir():
        raise ValueError(f"Expected a directory: {folder}")
    paths = sorted(folder.iterdir())
    if managed and not paths:
        raise ValueError(f"Unexpected empty directory in installation: {folder}")
    for path in paths:
        checked(path)
        if path.is_dir():
            yield from files_below(path, managed=managed)
        elif path.is_file():
            yield path
        else:
            raise ValueError(f"Unsupported file type: {path}")


def skill_payload(root: Path) -> dict[Path, bytes]:
    """Copy the complete runtime and never ship stray modules, logs or other host instructions."""

    def source_file(path):
        info = checked(path).stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected a regular, unlinked source file: {path.name}")
        return path.read_bytes()

    content = {SKILL / rel: source_file(root / SKILL / rel) for rel in RUNTIME_FILES}
    content[ENTRY] = source_file(root / "plugin/index.mjs")
    return content


def hashes(content: dict[Path, bytes]) -> dict[str, str]:
    return {key.as_posix(): hashlib.sha256(data).hexdigest() for key, data in content.items()}


def build(home: Path, project: Path, capacity: int, allow_trials: bool = False) -> dict[Path, bytes]:
    if not checked(project).is_dir():
        raise ValueError("Project must be an existing directory")
    if any(
        project.resolve().is_relative_to(home / key) for key in (SKILL, EXTENSION, ".swarm-it-installing")
    ):
        raise ValueError("Choose a project outside the managed installation directories")
    if capacity < 1:
        raise ValueError("Capacity must be positive")
    content = skill_payload(ROOT)
    config = {
        "python": str(Path(sys.executable).resolve(strict=True)),
        "cwd": str(project.resolve()),
        "bridge": str(home / BRIDGE),
        "capacity": capacity,
        "allowTrials": allow_trials,
    }
    entry = {"id": "swarm-it", "name": (home / ENTRY).as_uri(), "config": config}
    content[PATCH] = encoded([{"insert": [entry]}])
    content[MANIFEST] = encoded({"format": FORMAT, "home": str(home), "files": hashes(content)})
    return content


def installed(home: Path) -> dict[Path, bytes]:
    targets = [checked(home / key) for key in (SKILL, EXTENSION)]
    if not any(path.exists() for path in targets):
        return {}
    manifest = checked(home / MANIFEST)
    if not manifest.is_file():
        raise ValueError("Refusing to replace an unmanaged Skill or plugin")
    content = {
        path.relative_to(home): path.read_bytes()
        for folder in targets
        for path in files_below(folder, managed=True)
    }
    stamp = content.pop(MANIFEST)
    expected = {"format": FORMAT, "home": str(home), "files": hashes(content)}
    if json.loads(stamp) != expected or not all(f in content for f in [PATCH, ENTRY, SKILL / "SKILL.md"]):
        raise ValueError("Installation changed or damaged. Kept all local files.")
    content[MANIFEST] = stamp
    return content


def write_tree(folder: Path, data: dict[Path, bytes]) -> None:
    for rel, raw in data.items():
        path = checked(folder / rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(raw)


def clean(folder: Path, data: dict[Path, bytes]) -> None:
    """Delete only staged files whose bytes are known. Never follow arbitrary manifest paths."""
    for key, raw in data.items():
        path = checked(folder / key)
        if path.exists() and path.read_bytes() == raw:
            path.unlink()
    dirs = {folder / p for f in data for p in f.parents}
    for path in sorted(dirs, key=lambda x: len(x.parts), reverse=True):
        if checked(path).exists():
            path.rmdir()


def move(source: Path, target: Path) -> None:
    if checked(target).exists():
        raise FileExistsError(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    checked(source).rename(target)


def apply(home: Path, before: dict[Path, bytes], after: dict[Path, bytes]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    stage = checked(home / ".swarm-it-installing")
    # A stale lock can contain the only copy of the previous installation.
    try:
        stage.mkdir()
    except FileExistsError as exc:
        raise ValueError(
            f"Another install or interrupted transaction. Preserve and inspect {stage}"
        ) from exc
    previous, newer = stage / "before", stage / "after"
    moves: list[tuple[Path, Path]] = []
    try:
        if installed(home) != before:
            raise ValueError("Concurrent change detected")
        write_tree(newer, after)
        for source, target, data in [(home, previous, before), (newer, home, after)]:
            if data:
                for key in (SKILL, EXTENSION):
                    move(source / key, target / key)
                    moves.append((source / key, target / key))
        if installed(home) != after:
            raise ValueError("Post-install verification failed")
    except BaseException:
        for old, new in reversed(moves):
            move(new, old)
        clean(newer, after)
        for path in (previous / "skills", previous, stage):
            if path.exists():
                path.rmdir()
        raise
    clean(previous, before)
    for path in (newer / "skills", newer, stage):
        if path.exists():
            path.rmdir()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True, help="Absolute path to an isolated DSH_HOME")
    parser.add_argument("--root", type=Path, help="Absolute path to the selected project")
    parser.add_argument(
        "--capacity", type=int, default=8, help="Scheduling limit; host restrictions still apply"
    )
    parser.add_argument(
        "--allow-trials",
        action="store_true",
        help="Permit the separately reviewed metered evaluator for this project",
    )
    parser.add_argument("--apply", action="store_true", help="Write changes after reviewing the preview")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--uninstall", action="store_true")
    mode.add_argument("--upgrade", action="store_true", help="Replace an unmodified managed installation")
    mode.add_argument("--check", action="store_true", help="Check installed files without starting DSH")
    args = parser.parse_args(argv)
    if not (args.check or args.uninstall or args.root):
        parser.error("--root is required for install and upgrade")
    if args.check and args.apply:
        parser.error("--check is read-only")
    if args.allow_trials and (args.check or args.uninstall):
        parser.error("--allow-trials only applies to install or upgrade")
    try:
        home = isolated_home(args.home)
        if checked(home / ".swarm-it-installing").exists():
            raise ValueError(
                f"Inspect the pending transaction in {home / '.swarm-it-installing'} before retrying"
            )
        before = installed(home)
        if args.check:
            if not before:
                raise ValueError("SWARMIT is not installed")
            after = before
            action = "checked"
        elif args.uninstall:
            after = {}
            action = "uninstall" if before else "absent"
        else:
            after = build(home, args.root, args.capacity, args.allow_trials)
            if args.upgrade and not before:
                raise ValueError("No managed installation to upgrade")
            if before and before != after and not args.upgrade:
                raise ValueError("Re-run with --upgrade to preview replacing the verified installation")
            action = "install" if not before else "unchanged" if before == after else "upgrade"
        change = before != after
        if change and args.apply:
            apply(home, before, after)
        print(
            json.dumps(
                {
                    "action": action,
                    "applied": args.apply and change,
                    "home": str(home),
                    "skill": str(home / SKILL),
                    "patch": str(home / PATCH),
                    "files": len(before if args.uninstall else after),
                    "config": json.loads(after[PATCH])[0]["insert"][0]["config"] if after else None,
                    "runtime_verified": False,
                },
                ensure_ascii=True,
            )
        )
        return 0
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
