"""Upgrades and interrupted cleanup in disposable projects and release directories."""

from pathlib import Path
import unittest
from unittest.mock import patch

import test_install
import test_package
from test_install import install, snapshot
from test_package import package


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        fixture = test_install.InstallTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.root = fixture.root
        self.original = fixture.existing()
        self.backup = fixture.meta / "hooks.before.json"
        self.manifest = fixture.meta / "manifest.json"
        self.initial = snapshot(self.root)
        install.run(self.root, apply=True, merge_hooks=True)

    def remove(self):
        install.run(self.root, apply=True, uninstall=True)

    def test_older_inventory_directs_user_to_original_uninstaller(self):
        installed = snapshot(self.root)
        added = "scripts/swarm_it/new_module.py"
        names = {
            p.relative_to(self.fixture.skill).as_posix()
            for p in self.fixture.skill.rglob("*")
            if p.is_file()
        }
        with patch.object(install, "SKILL_FILES", names | {added}, create=True):
            for apply in (False, True):
                with (
                    self.subTest(apply=apply),
                    self.assertRaisesRegex(ValueError, "original version.*uninstall"),
                ):
                    install.run(self.root, apply=apply, uninstall=True)
                self.assertEqual(snapshot(self.root), installed)
        install.run(self.root, uninstall=True)
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)

    def test_edit_during_package_cleanup_retains_original_backup(self):
        saved = b'{"description":"my draft"}'
        rmdir = Path.rmdir

        def edit(path):
            rmdir(path)
            if path == self.fixture.skill:
                self.fixture.config.write_bytes(saved)

        with patch.object(Path, "rmdir", edit), self.assertRaisesRegex(ValueError, "hooks"):
            self.remove()
        self.assertEqual(self.fixture.config.read_bytes(), saved)
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertTrue(self.manifest.is_file())
        self.fixture.config.write_bytes(self.original)
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)

    def test_late_note_preserves_recovery_manifest_until_retry(self):
        note = self.fixture.meta / "notes.md"
        rmdir = Path.rmdir

        def edit(path):
            if path == self.fixture.meta:
                note.write_bytes(b"draft")
            rmdir(path)

        with patch.object(Path, "rmdir", edit), self.assertRaises(OSError):
            self.remove()
        self.assertEqual(note.read_bytes(), b"draft")
        self.assertTrue(self.manifest.is_file())
        note.rename(self.fixture.base / "saved.md")
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)

    def test_manifest_is_rechecked_after_backup_cleanup(self):
        unlink = Path.unlink
        saved = b'{"draft":true}'
        original = None

        def edit(path, *args, **kwargs):
            nonlocal original
            unlink(path, *args, **kwargs)
            if path == self.backup:
                original = self.manifest.read_bytes()
                self.manifest.write_bytes(saved)

        with patch.object(Path, "unlink", edit), self.assertRaisesRegex(ValueError, "installation record"):
            self.remove()
        self.assertEqual(self.manifest.read_bytes(), saved)
        self.manifest.write_bytes(original)
        self.remove()
        self.assertEqual(snapshot(self.root), self.initial)


class ReleaseRollbackTests(unittest.TestCase):
    def test_busy_edited_archive_does_not_prevent_rollback_of_checksum(self):
        fixture = test_package.PackageTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        package.build(fixture.root)
        previous = fixture.sha.read_bytes()
        fixture.put("README.md", b"new revision")
        content = package.content
        edited = False

        def edit(root):
            nonlocal edited
            fixture.zip.write_bytes(b"local draft")
            edited = True
            raise ValueError("release changed")

        def busy(root, name):
            if edited and name == "dist/" + package.ARCHIVE:
                raise PermissionError("archive busy")
            return content(root, name)

        with (
            patch.object(package, "verify", side_effect=edit),
            patch.object(package, "content", side_effect=busy),
            self.assertRaisesRegex(ValueError, "release changed") as raised,
        ):
            package.build(fixture.root)
        self.assertEqual(fixture.zip.read_bytes(), b"local draft")
        self.assertEqual(fixture.sha.read_bytes(), previous)
        self.assertIn("archive busy", "\n".join(getattr(raised.exception, "__notes__", [])))
