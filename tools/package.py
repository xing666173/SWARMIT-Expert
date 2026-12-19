#!/usr/bin/env python3
"""Build or verify a local, reproducible SWARM_IT source release with Python 3.11+."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "SWARM_IT-0.4.0-rc1.zip"
CHECKSUM = ARCHIVE + ".sha256"
SKILL = "skills/swarm-it"
MODULE = SKILL + "/scripts/swarm_it"
EVIDENCE = "docs/evidence"
FIELD = EVIDENCE + "/field"
FAILED = FIELD + "/releases/34-88a34f6b20/P03/verification.md"

# Never walk the checkout. A project may contain real Codex profiles and workspaces.
REQUIRED = {
    "": (
        "install.py install_user.py README.md GUIDE.md HANDOFF.md AGENTS.md ruff.toml "
        ".gitignore SWARM_IT.md SWARM_IT_Notes.md design.png"
    ),
    SKILL: "SKILL.md",
    SKILL + "/agents": "openai.yaml",
    SKILL + "/assets": "plan.example.json plan.eight.json plan.single.json",
    SKILL + "/references": "hooks.md operations.md planning.md",
    SKILL + "/scripts": "swarm.py",
    MODULE: (
        "__init__.py batch.py board.py codex.py common.py controller.py diagram.py discovery.py hooks.py "
        "model.py quality.py records.py runtime.py store.py user_routes.py exchange.py participation.py coordination.py concise.py"
    ),
    MODULE + "/web": "app.js index.html style.css tree.js tree.css",
    "docs": "architecture.md contract.md installation.md limitations.md requirements.md test-report.md user-scope.md interaction.md coordination.md",
    "docs/research": "agents.md discovery.md ecosystem.md hooks.md",
    "tests": (
        "bootstrap.py browser_board.py browser_diagram.py test_adversarial.py test_board.py "
        "test_controls.py test_diagram.py test_discovery.py test_evidence.py test_hooks.py test_install.py "
        "test_model.py test_package.py test_quality.py test_reuse.py test_runtime.py test_scheduling.py "
        "test_store.py test_review_recovery.py test_review_runtime.py test_review_scope.py "
        "test_review_quality.py test_r2_control.py test_r2_delivery.py test_r2_dispatch.py "
        "test_r2_hooks.py test_r2_storage.py test_r2_installer.py test_r2_lifecycle.py test_r2_boundaries.py "
        "test_r2_delta.py test_r2_pairing.py test_r2_discovery.py test_batch.py "
        "test_r2_integrity.py test_r2_upgrade.py test_r2_handoff.py test_r2_launch.py test_batch_audit.py "
        "test_r2_hookflow.py test_r2_outputs.py test_r2_transitions.py test_legacy.py test_r2_viewstate.py "
        "test_r2_catalog.py test_combined.py test_r2_completion.py test_completion.py "
        "test_mixed_reuse.py test_r2_userflow.py test_r2_busy.py test_pending_io.py "
        "test_joint.py test_latch.py test_r2_autosave.py test_atomic_followup.py test_reconcile.py "
        "test_user_install.py test_user_verify.py test_user_scope.py test_user_replay.py test_rc3_floor.py test_rc3_notify.py test_rc3_exchange_review.py "
        "test_rc3_correction.py test_rc3_integration.py test_rc3_routes.py "
        "test_live_publication.py test_eight_floor.py "
        "test_rc4_batch.py test_rc4_cost.py test_rc4_concise.py test_rc4_hooks.py "
        "test_optional_grill.py test_coordination.py browser_tree.py test_coordination_view.py"
    ),
    "tools": (
        "activation_probe.py interruption_probe.py native_probe.py restart_probe.py "
        "verify_host.py verify_evidence.py package.py smoke.py probe_user_turns.py"
    ),
    EVIDENCE: (
        "browser-ui-fixture.png browser-ui.json field-browser.json field-failure.json field.json "
        "live-review.png native-compare.json native-interrupt.json native-restart.json native-resume.json "
        "native-steer.json skill-activation.json store.json trace-compare.json trace-resume.json trace-steer.json "
        "skill-response.txt skill-final.json skill-final.txt tests.txt tests-browser.json host-discovery.json plan.png plan-browser.json"
    ),
    FIELD + "/work/P01-A-1": "compute.py summary.json",
    FIELD + "/work/P01-B-1": "compute.py input.json summary.json parse_failure.txt rejected-input.txt",
    FIELD + "/work/P01-C-1": "compute.py summary.json",
    FIELD + "/work/P02-A-1": "reference.md",
    FIELD + "/work/P03-A-1": "checkpoint.txt",
    FIELD + "/work/P03-A-2": "verification.md",
    FIELD + "/work/P03-A-3": "verification.md",
    FIELD + "/releases/34-88a34f6b20/P03": "verification.md",
    FIELD + "/releases/42-36c3a9d324/P01": "compute.py summary.json",
    FIELD + "/releases/42-36c3a9d324/P02": "reference.md",
    FIELD + "/releases/42-36c3a9d324/P03": "verification.md",
}


def check_node(path: Path, *, directory=False):
    info = path.lstat()
    normal = (
        stat.S_ISDIR(info.st_mode) if directory else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    )
    if not normal or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Refusing link or unsupported file type at {path}")


def folder(root: Path, name: str) -> Path:
    path = root
    for part in Path(name).parts:
        path /= part
        check_node(path, directory=True)
    return path


def content(root: Path, name: str) -> bytes:
    item = Path(name)
    target = folder(root, item.parent.as_posix()) / item.name
    check_node(target)
    return target.read_bytes()


def verify_field(files: dict[str, bytes]):
    """Manifest paths only index approved bytes, never the filesystem."""
    remaining = {name for name in files if name.startswith(FIELD + "/") and name != FAILED}
    try:
        state = json.loads(files[f"{EVIDENCE}/field.json"])
        for row in [*state["rows"], state["integration"]]:
            for entry in row["artifacts"]:
                name = f"{FIELD}/{row['directory']}/{entry['path']}"
                remaining.remove(name)
                data = files[name]
                if len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
                    raise ValueError(f"Failed to verify field artifact {name}")
        failed = json.loads(files[f"{EVIDENCE}/field-failure.json"])
        if hashlib.sha256(files[FAILED]).hexdigest().upper() != failed["after"]:
            raise ValueError("The rejected draft's digest differs from field-failure.json")
    except (TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("Field manifest entries are invalid, duplicated or out of bounds") from exc
    if remaining:
        raise ValueError("The field acceptance manifest is incomplete")


def collect(root: Path) -> dict[str, bytes]:
    check_node(root, directory=True)
    paths = {
        (Path(parent) / name).as_posix() for parent, members in REQUIRED.items() for name in members.split()
    }
    if len({p.casefold() for p in paths}) != len(paths):
        raise ValueError("Release file names conflict when case is ignored")
    files = {name: content(root, name) for name in sorted(paths)}
    verify_field(files)
    return files


def encode(files: dict[str, bytes]) -> bytes:
    # Store bytes directly so zlib versions, OS permissions and mtimes do not affect the digest.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as output:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            output.writestr(info, files[name])
    return buffer.getvalue()


def checksum(data: bytes) -> bytes:
    return f"{hashlib.sha256(data).hexdigest()}  {ARCHIVE}\n".encode("ascii")


def atomic(path: Path, data: bytes, *, expected: bytes | None, attempted=None):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            actual = content(path.parent.parent, "dist/" + path.name)
        except FileNotFoundError:
            actual = None
        if actual != expected:
            raise ValueError(f"Target file {path.name} changed during publication")
        if attempted is not None:
            attempted[path.name] = temp.lstat()
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def verify(root: Path = ROOT) -> str:
    """Only compare bytes. Never extract or execute an untrusted candidate ZIP."""
    data = content(root, "dist/" + ARCHIVE)
    if content(root, "dist/" + CHECKSUM) != checksum(data):
        raise ValueError("The release package does not match its SHA-256 file")
    if data != encode(collect(root)):
        raise ValueError(
            "The release package differs from the allowlisted source files or the canonical ZIP format"
        )
    return hashlib.sha256(data).hexdigest()


@contextmanager
def publication_lock(dist: Path):
    """Keep both replacements, verification and any rollback under one lock."""
    path = dist / ".swarm-it-package.lock"
    temporary = getattr(os, "O_TEMPORARY", 0)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | temporary, 0o600)
    except FileExistsError as exc:
        raise ValueError(
            "A release lock exists. Wait for packaging to finish or check for a stale lock"
        ) from exc
    try:
        yield
    finally:
        try:
            # Windows deletes the original file on close, even if renamed.
            if not temporary:
                info = path.lstat()
                if not info.st_size and os.path.samestat(os.fstat(fd), info):
                    path.unlink()
        except FileNotFoundError:
            pass
        finally:
            os.close(fd)


def build(root: Path = ROOT) -> str:
    archive = encode(collect(root))
    dist = root / "dist"
    dist.mkdir(exist_ok=True)
    check_node(dist, directory=True)
    with publication_lock(dist):
        return _publish(root, dist, archive)


def _publish(root: Path, dist: Path, archive: bytes) -> str:
    def current(name):
        try:
            return content(root, "dist/" + name)
        except FileNotFoundError:
            return None

    outputs = {ARCHIVE: archive, CHECKSUM: checksum(archive)}
    previous = {name: current(name) for name in outputs}
    attempted = {}
    try:
        for name, data in outputs.items():
            if previous[name] == data:
                continue
            if current(name) != previous[name]:
                raise ValueError(f"Target file {name} changed during publication")
            atomic(dist / name, data, expected=previous[name], attempted=attempted)
        return verify(root)
    except BaseException as exc:
        # A replace can succeed just before an interruption. Revert only
        # bytes published by this attempt, preserving any later local edits.
        for name, staged in attempted.items():
            try:
                if current(name) != outputs[name] or not os.path.samestat(staged, (dist / name).lstat()):
                    continue
                if previous[name] is None:
                    (dist / name).unlink()
                else:
                    atomic(dist / name, previous[name], expected=outputs[name])
            except (OSError, ValueError) as failure:
                exc.add_note(f"Could not roll back {name}. Preserve the files for review. {failure}")
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a reproducible local release package and SHA-256 file in dist/"
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify SHA-256 and compare the release byte for byte with the current source files without writing",
    )
    args = parser.parse_args()
    try:
        digest = verify() if args.verify else build()
    except (OSError, ValueError) as exc:
        details = "\n".join([str(exc), *getattr(exc, "__notes__", [])])
        parser.exit(2, f"Release verification failed · {details}\n")
    print(f"{digest}  dist/{ARCHIVE}")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    raise SystemExit(main())
