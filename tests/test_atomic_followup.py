"""Byte-exact recovery and mutually exclusive release publication in disposable projects."""

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_install
import test_package
from test_install import install, snapshot
from test_package import package


class ManifestBytesTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_install.InstallTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.root = self.fixture.root
        self.fixture.existing()
        self.initial = snapshot(self.root)
        self.manifest = self.fixture.meta / "manifest.json"

    def remove(self):
        install.run(self.root, apply=True, uninstall=True)

    def test_manifest_identifies_incompatible_installer_generation(self):
        install.run(self.root, apply=True, merge_hooks=True)
        record = json.loads(self.manifest.read_bytes())
        self.assertEqual(record.get("format"), "swarm-it/2")
        self.assertEqual(record.get("version"), "0.4.0-rc1")
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)

    def test_other_installer_versions_cannot_adopt_or_remove_even_the_same_inventory(self):
        install.run(self.root, apply=True, merge_hooks=True)
        original = self.manifest.read_bytes()
        record = json.loads(original)
        for update in ({"format": "swarm-it/1"}, {"version": "other"}, {"version": None}):
            self.manifest.write_bytes(json.dumps({**record, **update}).encode())
            saved = snapshot(self.root)
            for uninstall in (False, True):
                for apply in (False, True):
                    with self.subTest(update=update, uninstall=uninstall, apply=apply):
                        with self.assertRaisesRegex(ValueError, "original version"):
                            install.run(self.root, apply=apply, uninstall=uninstall)
                        self.assertEqual(snapshot(self.root), saved)
        self.manifest.write_bytes(original)
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)

    def test_install_rollback_keeps_reformatted_manifest(self):
        atomic = install.atomic
        saved = None

        def reformat(path, value, **kwargs):
            nonlocal saved
            if path == self.manifest and path.exists() and saved is None:
                saved = path.read_bytes() + b"\r\n"
                path.write_bytes(saved)
            return atomic(path, value, **kwargs)

        with patch.object(install, "atomic", reformat), self.assertRaises(ValueError):
            install.run(self.root, apply=True, merge_hooks=True)
        self.assertEqual(self.manifest.read_bytes(), saved)
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)

    def test_uninstall_keeps_reformatted_manifest_after_backup_cleanup(self):
        install.run(self.root, apply=True, merge_hooks=True)
        unlink = Path.unlink
        saved = None

        def reformat(path, *args, **kwargs):
            nonlocal saved
            unlink(path, *args, **kwargs)
            if path == self.fixture.meta / "hooks.before.json":
                saved = self.manifest.read_bytes() + b"\r\n"
                self.manifest.write_bytes(saved)

        with (
            patch.object(Path, "unlink", reformat),
            self.assertRaisesRegex(ValueError, "installation record"),
        ):
            self.remove()
        self.assertEqual(self.manifest.read_bytes(), saved)
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)


class PublicationOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_package.PackageTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.root = self.fixture.root
        self.lock = self.fixture.zip.parent / ".swarm-it-package.lock"

    def test_other_process_cannot_publish_before_or_between_replacements(self):
        for target in (self.fixture.zip, self.fixture.sha):
            with self.subTest(target=target.name):
                self.check_competing_build(target)

    def check_competing_build(self, target):
        self.fixture.put("README.md", target.name.encode())
        atomic = package.atomic
        results = []

        def competing_build(path, data, **kwargs):
            if path == target:
                result = subprocess.run(
                    [sys.executable, "-I", "-S", "-B", "-X", "utf8", "tools/package.py"],
                    cwd=self.root,
                    capture_output=True,
                    timeout=20,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                results.append(result)
            return atomic(path, data, **kwargs)

        with patch.object(package, "atomic", competing_build):
            digest = package.build(self.root)
        (other,) = results
        self.assertEqual(other.returncode, 2)
        self.assertIn("release lock", other.stderr.decode("utf-8"))
        self.assertFalse(self.lock.exists())
        self.assertEqual(package.verify(self.root), digest)

    def test_foreign_lock_blocks_build_but_not_read_only_verify(self):
        digest = package.build(self.root)
        self.lock.write_bytes(b"other publisher")
        initial = snapshot(self.lock.parent)
        with self.assertRaisesRegex(ValueError, "release lock"):
            package.build(self.root)
        self.assertEqual(package.verify(self.root), digest)
        self.assertEqual(snapshot(self.lock.parent), initial)

    def test_replaced_lock_is_not_deleted_on_exit(self):
        verify = package.verify

        def replace_lock(root):
            self.lock.rename(self.lock.with_name("moved.lock"))
            self.lock.write_bytes(b"new owner")
            return verify(root)

        with patch.object(package, "verify", replace_lock):
            package.build(self.root)
        self.assertEqual(self.lock.read_bytes(), b"new owner")

    def test_rollback_never_removes_unpublished_identical_bytes(self):
        atomic = package.atomic

        def save(path, data, **kwargs):
            if path == self.fixture.zip:
                path.write_bytes(data)
            return atomic(path, data, **kwargs)

        with patch.object(package, "atomic", save), self.assertRaises(ValueError):
            package.build(self.root)
        self.assertEqual(self.fixture.zip.read_bytes(), package.encode(package.collect(self.root)))
        self.assertEqual(package.build(self.root), package.verify(self.root))

    def test_rollback_skips_an_identical_replacement_from_another_writer(self):
        def change(root):
            replaced = self.fixture.zip.with_suffix(".copy")
            replaced.write_bytes(self.fixture.zip.read_bytes())
            replaced.replace(self.fixture.zip)
            raise ValueError("verification interrupted")

        with patch.object(package, "verify", change), self.assertRaisesRegex(ValueError, "interrupted"):
            package.build(self.root)
        self.assertEqual(self.fixture.zip.read_bytes(), package.encode(package.collect(self.root)))
        self.assertFalse(self.fixture.sha.exists())
        self.assertEqual(package.build(self.root), package.verify(self.root))
