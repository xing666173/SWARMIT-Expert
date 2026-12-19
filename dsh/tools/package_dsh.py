"""Build a reproducible, offline SWARMIT-DSH ZIP from an allowlist of source files."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
NAME = "SWARMIT-DSH-preview"
spec = importlib.util.spec_from_file_location("install_dsh", ROOT / "install_dsh.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def payload() -> dict[Path, bytes]:
    files = installer.skill_payload(ROOT)
    files[Path("plugin/index.mjs")] = files.pop(installer.ENTRY)
    for name in ["tools/package_dsh.py", "install_dsh.py", "README.md"]:
        files[Path(name)] = installer.checked(ROOT / name).read_bytes()
    for pattern in [
        "LICENSE",
        "NOTICE",
        "NOTICE.md",
        "THIRD_PARTY*.md",
        "README.zh-CN.md",
        "HANDOFF.md",
        "docs/*dsh*.md",
        "docs/core-contract.md",
        "docs/native-probes.md",
        "plugin/README.md",
        # The bridge tests consume this fixture. The installed Skill ships the DSH plans only.
        "skills/swarm-it/assets/plan.example.json",
        "tests/bootstrap.py",
        "tests/browser_board.py",
        "tests/*dsh*.py",
        "tests/*dsh*.mjs",
        "plugin/*.test.mjs",
        "plugin/recovery_probe.py",
        "bench/*.py",
        "bench/README.md",
        "bench/templates/**/*.py",
        "bench/templates/**/TASK.md",
        "tools/native/*.py",
        "tools/native/*.mjs",
        "tools/native/README.md",
        "tools/native/evidence.json",
        "tools/native/workflow-evidence.json",
        "tools/native/interaction-evidence.json",
        "tools/measure.mjs",
        "tools/measure_summary.py",
        "tools/measure.md",
        "tools/launch_dsh.py",
        "tools/host_probe.py",
    ]:
        for path in ROOT.glob(pattern):
            if any(part.startswith(".") or part == "__pycache__" for part in path.relative_to(ROOT).parts):
                continue
            if installer.checked(path).is_file():
                files[path.relative_to(ROOT)] = path.read_bytes()
    return files


def archive(files: dict[Path, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        for key, data in sorted(files.items(), key=lambda item: item[0].as_posix()):
            info = zipfile.ZipInfo(f"{NAME}/{key.as_posix()}")
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            package.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return output.getvalue()


def atomic_write(path: Path, data: bytes) -> None:
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify", action="store_true", help="Check both ZIP and checksum against current files"
    )
    args = parser.parse_args(argv)
    try:
        files = payload()
        destination = installer.checked(ROOT / "dist" / f"{NAME}.zip")
        checksum = installer.checked(destination.with_suffix(".zip.sha256"))
        data = archive(files)
        digest = hashlib.sha256(data).hexdigest()
        line = f"{digest}  {destination.name}\n".encode("ascii")
        if not args.verify:
            destination.parent.mkdir(exist_ok=True)
            atomic_write(destination, data)
            atomic_write(checksum, line)
        if destination.read_bytes() != data or checksum.read_bytes() != line:
            raise ValueError("ZIP or checksum differs from the current source files")
        print(
            json.dumps({"zip": str(destination), "sha256": digest, "files": len(files), "verified": True})
        )
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
