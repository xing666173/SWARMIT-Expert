"""Build, inspect and actually install a disposable source release."""

import hashlib
import io
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import bootstrap

spec = importlib.util.spec_from_file_location("swarm_package", bootstrap.ROOT / "tools/package.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class PackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "release source"
        self.zip = self.root / "dist" / package.ARCHIVE
        self.sha = self.root / "dist" / package.CHECKSUM
        # Exercise the actual installer, payload and field manifest. Other
        # deliverables can still be in progress when this suite is run.
        copy = {
            "install.py",
            "tools/package.py",
            "docs/evidence/field.json",
            "docs/evidence/field-failure.json",
        }
        for folder, names in package.REQUIRED.items():
            for name in names.split():
                path = (Path(folder) / name).as_posix()
                real = path in copy or path.startswith(("skills/", "docs/evidence/field/"))
                self.put(path, (bootstrap.ROOT / path).read_bytes() if real else b"fixture\n")
        for name in ("docs/contract.md", "docs/research/hooks.md", "tests/test_controls.py"):
            self.put(name, b"sample")

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def cli(self, cwd, *args):
        result = subprocess.run(
            [sys.executable, "-B", *args],
            check=False,
            cwd=cwd,
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode("utf-8")

    def test_encode_preserves_unicode_filenames(self):
        with zipfile.ZipFile(io.BytesIO(package.encode({"café.png": b"data"}))) as archive:
            self.assertTrue(archive.getinfo("café.png").flag_bits & 0x800)
            self.assertEqual(archive.read("café.png"), b"data")

    def test_reproducible_whitelist_and_utf8(self):
        for name in (
            ".lab/auth.json",
            ".planning/task_plan.md",
            ".swarm-it/control.sqlite3",
            ".codex/hooks.json",
            "config.toml",
            "other.py",
            "skills/other/SKILL.md",
            "skills/swarm-it/.env",
            "skills/swarm-it/scripts/__pycache__/swarm.pyc",
            "docs/evidence/log.jsonl",
            "docs/evidence/auth.json",
            "docs/evidence/field/extra.py",
            "tests/.venv/test_local.py",
            "tests/.pytest_cache/test_x.py",
            "tools/local.py",
            "docs/research/.private.md",
            "docs/meeting minutes.md",
            "docs/research/draft.md",
            "tests/test_local.py",
            "tools/temporary.log",
            "dist/previous.zip",
        ):
            self.put(name, b"DO_NOT_DISTRIBUTE")
        digest = package.build(self.root)
        raw = self.zip.read_bytes()
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())
        self.assertEqual(self.sha.read_bytes(), f"{digest}  SWARM_IT-0.4.0-rc1.zip\n".encode())
        with zipfile.ZipFile(self.zip) as archive:
            names = archive.namelist()
            self.assertEqual(names, sorted(set(names)))
            self.assertIsNone(archive.testzip())
            self.assertEqual(len([n for n in names if n.startswith("docs/evidence/field/")]), 18)
            self.assertEqual(archive.read("design.png"), (self.root / "design.png").read_bytes())
            for name in (
                "install.py",
                "tests/test_controls.py",
                "docs/research/hooks.md",
                "docs/evidence/plan.png",
                "tests/browser_diagram.py",
                package.FAILED,
            ):
                self.assertIn(name, names)
            for item in archive.infolist():
                self.assertEqual(item.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(item.external_attr >> 16, stat.S_IFREG | 0o644)
                self.assertNotIn(b"DO_NOT_DISTRIBUTE", archive.read(item))
        os.utime(self.root / "install.py", (1000000000, 1000000000))
        self.assertEqual(package.build(self.root), digest)
        self.assertEqual(self.zip.read_bytes(), raw)

    def test_missing_release_guide_or_test_stops_build(self):
        for name in ("docs/contract.md", "docs/research/hooks.md", "tests/test_controls.py"):
            with self.subTest(name=name):
                target = self.root / name
                target.unlink()
                with self.assertRaises(FileNotFoundError):
                    package.build(self.root)
                self.put(name, b"sample")

    def test_extracted_cli_rebuild_install_and_uninstall(self):
        generated = self.cli(self.root, "tools/package.py")
        before = self.zip.stat().st_mtime_ns, self.sha.stat().st_mtime_ns
        self.assertEqual(self.cli(self.root, "tools/package.py", "--verify"), generated)
        self.assertEqual(before, (self.zip.stat().st_mtime_ns, self.sha.stat().st_mtime_ns))
        extracted = self.base / "extracted"
        target = self.base / "target project"
        target.mkdir()
        with zipfile.ZipFile(self.zip) as archive:
            archive.extractall(extracted)
        self.assertEqual(self.cli(extracted, "tools/package.py"), generated)
        self.assertEqual((extracted / "dist" / package.ARCHIVE).read_bytes(), self.zip.read_bytes())
        self.cli(extracted, "install.py", "--root", target, "--apply")
        self.assertTrue((target / ".codex/hooks.json").is_file())
        result = self.cli(target, ".agents/skills/swarm-it/scripts/swarm.py", "--version")
        self.assertEqual("0.4.0-rc1", result.strip())
        self.cli(extracted, "install.py", "--root", target, "--uninstall", "--apply")
        self.assertFalse(any(target.iterdir()))

    def test_checksum_and_current_source_are_both_required(self):
        package.build(self.root)
        self.put("README.md", b"source drift")
        with self.assertRaisesRegex(ValueError, "source files"):
            package.verify(self.root)
        package.build(self.root)
        with zipfile.ZipFile(self.zip, "a") as modified:
            modified.writestr("../escape", b"unknown")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            package.verify(self.root)
        self.sha.write_bytes(package.checksum(self.zip.read_bytes()))
        with self.assertRaisesRegex(ValueError, "source files"):
            package.verify(self.root)
        self.assertFalse((self.root / "escape").exists())

    def test_manifest_cannot_add_paths_and_tampering_fails_before_publication(self):
        file = self.root / "docs/evidence/field.json"
        original = file.read_bytes()
        data = json.loads(original)
        data["rows"][0]["directory"] = "../outside"
        file.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "out of bounds"):
            package.build(self.root)
        file.write_bytes(original)
        for name in (package.FAILED, "docs/evidence/field/work/P01-A-1/compute.py"):
            target = self.root / name
            original = target.read_bytes()
            target.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                package.build(self.root)
            target.write_bytes(original)
        (self.root / "HANDOFF.md").unlink()
        with self.assertRaises(FileNotFoundError):
            package.build(self.root)
        self.assertFalse(self.zip.parent.exists())

    def test_file_aliases_and_output_directory_links_are_refused(self):
        alias = self.root / "tests/test_unreviewed.py"
        os.link(self.root / "README.md", alias)
        with self.assertRaises(ValueError):
            package.build(self.root)
        alias.unlink()
        outside = self.base / "other"
        outside.mkdir()
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(self.zip.parent))
        else:
            self.zip.parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            package.build(self.root)
        self.assertFalse(any(outside.iterdir()))

    def test_failed_checksum_update_preserves_previous_release(self):
        package.build(self.root)
        before = self.zip.read_bytes(), self.sha.read_bytes()
        self.put("HANDOFF.md", b"new content")
        replace = os.replace

        def fail_stamp(source, dest):
            if dest == self.sha:
                raise PermissionError("unwritable checksum")
            replace(source, dest)

        with patch.object(os, "replace", side_effect=fail_stamp), self.assertRaises(PermissionError):
            package.build(self.root)
        self.assertEqual((self.zip.read_bytes(), self.sha.read_bytes()), before)
        self.assertEqual(set(self.zip.parent.iterdir()), {self.zip, self.sha})


if __name__ == "__main__":
    unittest.main()
