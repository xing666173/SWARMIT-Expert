"""Launch one isolated DSH profile. Preview is offline and writes nothing."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import install_dsh as installer
from host_probe import ACCOUNT_PATCH, isolated_environment


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cli", default="dsh")
    p.add_argument("--base", required=True, type=Path, help="private directory; DSH_HOME is BASE/dsh")
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--profile", choices=("web", "headless"), default="web")
    p.add_argument(
        "--provider",
        choices=("api", "account"),
        default="api",
        help="Use isolated DSH's native API credentials or the account service",
    )
    p.add_argument("--resume", help="original headless session ID")
    p.add_argument("--overlay-home", type=Path, help="separate verified installation for another project")
    p.add_argument("--plain", action="store_true", help="baseline without any SWARM_IT installation")
    p.add_argument("--measure", type=Path, help="new local JSONL outside the project")
    p.add_argument("--execute", action="store_true", help="start DSH; model usage may incur charges")
    return p.parse_args(argv)


def prepare(args):
    base = installer.checked(args.base)
    root = installer.checked(args.root)
    if not root.is_dir() or root == root.parent or base.is_relative_to(root) or root.is_relative_to(base):
        raise ValueError("Provide separate absolute paths for the profile and project")
    home = installer.isolated_home(base / "dsh")
    if base in {Path.home(), base.parent}:
        raise ValueError("The isolated profile must have a dedicated directory")
    for name in ("data", "config", "cache", "temp", "local"):
        installer.checked(base / name)
    exe = shutil.which(args.cli)
    if not exe:
        raise ValueError("Provide the official DSH launcher using --cli")
    cli = Path(exe).resolve(strict=True)
    manifest = installer.installed(home)
    if args.overlay_home:
        if args.plain or not manifest:
            raise ValueError("A project overlay requires the shared isolated skill")
        home = installer.isolated_home(args.overlay_home)
        alternate = installer.installed(home)
        if not alternate or any(
            alternate.get(key) != content
            for key, content in manifest.items()
            if key not in (installer.PATCH, installer.MANIFEST)
        ):
            raise ValueError("Isolated profile and project overlay must use the same runtime")
        manifest = alternate
    if args.plain:
        if manifest:
            raise ValueError("Use a clean profile for the control run")
    else:
        if not manifest:
            raise ValueError("Install with install_dsh.py --home BASE/dsh first")
        cfg = json.loads(manifest[installer.PATCH])[0]["insert"][0]["config"]
        if Path(cfg["cwd"]).resolve() != root.resolve():
            raise ValueError("Installed patch belongs to another project")
        if manifest != installer.build(home, root, cfg["capacity"], cfg.get("allowTrials", False)):
            raise ValueError("Patch differs from this distribution; inspect before upgrading")
    if args.measure:
        out = installer.checked(args.measure)
        if out.suffix != ".jsonl" or not out.parent.is_dir() or out.exists() or out.is_relative_to(root):
            raise ValueError("Choose a new .jsonl in an existing directory outside the task")
    if args.resume and (
        args.profile != "headless" or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.resume)
    ):
        raise ValueError("Use the original headless session ID")
    if cli.suffix.lower() in (".cmd", ".bat") and any(
        re.search(r'[&|<>^%!"\r\n]', str(path)) for path in (cli, base)
    ):
        raise ValueError("Unsupported Windows batch path")
    return base, root, cli


def main(argv=None):
    args = options(argv)
    try:
        base, root, cli = prepare(args)
        if not args.execute:
            print(
                json.dumps(
                    dict(
                        project=str(root),
                        home=str(base / "dsh"),
                        profile=args.profile,
                        plugin=not args.plain,
                        dry_run=True,
                    )
                )
            )
            return 0
        env = isolated_environment(base)
        with tempfile.TemporaryDirectory(dir=base / "temp", prefix="overlay-") as tmp:
            stack = []
            if args.profile == "headless":
                stack = (
                    list(ACCOUNT_PATCH)
                    if args.provider == "account"
                    else [{"id": "credentials", "disabled": False}]
                )
            if args.measure:
                plugin = Path(__file__).resolve().with_name("measure.mjs")
                if not plugin.is_file():
                    raise ValueError("Measurement plugin missing")
                entry = dict(id="swarm-measure", name=plugin.as_uri(), config={"output": str(args.measure)})
                stack.append({"insert": [entry]})
            cmd = [str(cli), "--profile", args.profile]
            if stack:
                patch = Path(tmp) / "adapter.yml"
                patch.write_text(json.dumps(stack), encoding="utf-8")
                cmd.extend(["--patch", str(patch)])
            if not args.plain:
                cmd.extend(["--patch", str((args.overlay_home or base / "dsh") / installer.PATCH)])
            if args.profile == "web":
                cmd.extend(["--host", "127.0.0.1", "--port", "0"])
            else:
                if args.resume:
                    cmd.extend(["--session-id", args.resume])
                cmd.extend(["--json", "-"])
            # The prompt goes over stdin, never the command line. No provider secrets are copied.
            return subprocess.run(cmd, cwd=root, env=env).returncode
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
