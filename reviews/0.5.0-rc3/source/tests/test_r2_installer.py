"""Local installer recovery and publication checks using disposable project fixtures."""

from contextlib import contextmanager
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_install
import test_package

from test_install import install, snapshot
from test_package import package


class InstallerRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_install.InstallTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.root = self.fixture.root
        self.manifest = self.fixture.meta / "manifest.json"

    def install(self):
        install.run(self.root, apply=True, merge_hooks=True)

    def remove(self):
        install.run(self.root, apply=True, uninstall=True)

    def test_hook_change_after_last_inspection_is_not_replaced(self):
        self.fixture.existing()
        cfg = self.fixture.config
        before = cfg.read_bytes()
        update = b'{"hooks": {}, "localNote":"autosave"}'
        atomic = install.atomic

        def saved(path, value, **kwargs):
            if path == cfg:
                path.write_bytes(update)
            return atomic(path, value, **kwargs)

        with patch.object(install, "atomic", saved), self.assertRaises(ValueError):
            self.install()
        self.assertEqual(cfg.read_bytes(), update)
        self.assertEqual((self.fixture.meta / "hooks.before.json").read_bytes(), before)
        cfg.write_bytes(before)
        self.remove()
        self.assertEqual(cfg.read_bytes(), before)

    def test_manifest_change_during_uninstall_is_not_replaced(self):
        self.fixture.existing()
        self.install()
        contents = self.manifest.read_bytes()
        before = snapshot(self.root)
        atomic = install.atomic

        def saved(path, value, **kwargs):
            if path == self.manifest:
                path.write_bytes(b"local notes")
            return atomic(path, value, **kwargs)

        with patch.object(install, "atomic", saved), self.assertRaises(ValueError):
            self.remove()
        self.assertEqual(self.manifest.read_bytes(), b"local notes")
        self.manifest.write_bytes(contents)
        self.assertEqual(snapshot(self.root), before)
        self.remove()

    def test_partial_lock_write_can_be_retried_without_manual_cleanup(self):
        lock = self.root / ".swarm-it/install.lock"
        original = Path.open

        @contextmanager
        def interrupted_open(path, *args, **kwargs):
            with original(path, *args, **kwargs) as stream:
                if path != lock or args != ("xb",):
                    yield stream
                    return

                def partial(data):
                    stream.write(data[:5])
                    raise OSError("partial lock write")

                yield Mock(wraps=stream, write=partial)

        with patch.object(Path, "open", interrupted_open), self.assertRaisesRegex(OSError, "partial lock"):
            self.install()
        self.assertFalse(snapshot(self.root))
        self.install()
        self.remove()
        self.assertFalse(snapshot(self.root))

    def test_interrupted_first_manifest_write_leaves_project_reusable(self):
        self.fixture.existing()
        before = snapshot(self.root)
        with patch.object(install, "atomic", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.install()
        self.assertEqual(snapshot(self.root), before)
        self.install()
        self.remove()
        self.assertEqual(snapshot(self.root), before)

    def test_final_manifest_unlink_interruption_does_not_strand_empty_directories(self):
        self.fixture.existing()
        before = snapshot(self.root)
        self.install()
        unlink = Path.unlink

        def interrupt(path, *args, **kwargs):
            unlink(path, *args, **kwargs)
            if path == self.manifest:
                raise KeyboardInterrupt()

        with patch.object(Path, "unlink", interrupt), self.assertRaises(KeyboardInterrupt):
            self.remove()
        self.remove()
        self.assertEqual(snapshot(self.root), before)

    def test_parent_cleanup_failure_keeps_manifest_for_retry(self):
        before = snapshot(self.root)
        self.install()
        rmdir = Path.rmdir

        def busy(path):
            if path == self.fixture.skill.parent:
                raise OSError("directory temporarily busy")
            rmdir(path)

        with patch.object(Path, "rmdir", busy), self.assertRaises(OSError):
            self.remove()
        self.assertTrue(self.manifest.is_file())
        self.remove()
        self.assertEqual(snapshot(self.root), before)

    def test_busy_metadata_directory_can_be_retried_after_hooks_restoration(self):
        self.fixture.existing()
        before = snapshot(self.root)
        self.install()
        rmdir = Path.rmdir

        def busy(path):
            if path == self.fixture.meta:
                raise OSError("metadata temporarily busy")
            rmdir(path)

        with patch.object(Path, "rmdir", busy), self.assertRaises(OSError):
            self.remove()
        self.assertTrue(self.manifest.is_file())
        self.remove()
        self.assertEqual(snapshot(self.root), before)

    def test_unlisted_local_note_in_old_inventory_is_never_removed(self):
        # A release predating the fixed inventory could copy a local draft
        # and include its digest in the original installation record.
        self.install()
        note = self.fixture.skill / "notes.md"
        note.write_bytes(b"draft from an earlier local skill")
        record = json.loads(self.manifest.read_bytes())
        record["files"][note.name] = install.digest(note.read_bytes())
        self.manifest.write_text(json.dumps(record), encoding="utf-8")
        saved = snapshot(self.root)
        for apply in (False, True):
            with self.subTest(apply=apply):
                with self.assertRaises(ValueError):
                    install.run(self.root, apply=apply, uninstall=True)
                self.assertEqual(snapshot(self.root), saved)

    def test_preexisting_empty_metadata_directory_is_not_adopted(self):
        self.fixture.meta.mkdir(parents=True)
        self.fixture.reject()
        self.fixture.reject(uninstall=True)

    def test_approved_package_inventory_matches_installer(self):
        prefix = package.SKILL + "/"
        released = {
            (Path(folder) / name).as_posix().removeprefix(prefix)
            for folder, names in package.REQUIRED.items()
            if folder == package.SKILL or folder.startswith(prefix)
            for name in names.split()
        }
        # The original release's InstallTests substitutes a three-file stub
        # for SOURCE. Compare the actual shipped directory in every version.
        shipped = Path(install.__file__).resolve().parent / package.SKILL
        inventory = install.package_files(shipped, source=True)
        self.assertEqual({k for k, data in inventory.items() if data is not None}, released)
        if hasattr(install, "SKILL_FILES"):
            self.assertEqual(install.SKILL_FILES, released)


class PublicationRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_package.PackageTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.root = self.fixture.root
        self.dist = self.root / "dist"

    def test_verify_failure_restores_both_files_of_last_release(self):
        package.build(self.root)
        before = snapshot(self.dist)
        self.fixture.put("README.md", b"changed contents")
        with patch.object(package, "verify", side_effect=ValueError("source changed")):
            with self.assertRaisesRegex(ValueError, "source changed"):
                package.build(self.root)
        self.assertEqual(snapshot(self.dist), before)

    def test_interrupt_after_checksum_publication_cleans_first_unverified_release(self):
        atomic = package.atomic

        def interrupt(path, data, **options):
            atomic(path, data, **options)
            if path == self.fixture.sha:
                raise KeyboardInterrupt()

        with patch.object(package, "atomic", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            package.build(self.root)
        self.assertEqual(list(self.dist.iterdir()), [])
        self.assertEqual(package.build(self.root), package.verify(self.root))

    def test_checksum_saved_after_preflight_survives_publication_rollback(self):
        package.build(self.root)
        archive = self.fixture.zip.read_bytes()
        self.fixture.put("README.md", b"changed contents")
        atomic = package.atomic

        def save(path, data, **kwargs):
            if path == self.fixture.sha:
                path.write_bytes(b"operator change")
            return atomic(path, data, **kwargs)

        with patch.object(package, "atomic", save), self.assertRaises(ValueError):
            package.build(self.root)
        self.assertEqual(self.fixture.sha.read_bytes(), b"operator change")
        self.assertEqual(self.fixture.zip.read_bytes(), archive)

    def test_rollback_preserves_later_local_checksum_edit(self):
        package.build(self.root)
        archive = self.fixture.zip.read_bytes()
        self.fixture.put("README.md", b"changed contents")

        def changed(root):
            self.fixture.sha.write_bytes(b"local edit")
            raise ValueError("distribution changed")

        with patch.object(package, "verify", side_effect=changed), self.assertRaises(ValueError):
            package.build(self.root)
        self.assertEqual(self.fixture.sha.read_bytes(), b"local edit")
        self.assertEqual(self.fixture.zip.read_bytes(), archive)

    def test_rebuilding_unchanged_release_does_not_rewrite_outputs(self):
        expected = package.build(self.root)
        with patch.object(package, "atomic", wraps=package.atomic) as write:
            self.assertEqual(package.build(self.root), expected)
        self.assertEqual(write.call_count, 0)
