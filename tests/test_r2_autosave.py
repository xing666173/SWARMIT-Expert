"""Preserve new edits during interrupted replacement, including a real Windows lock."""

import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import test_review_recovery
from swarm_it import store
from swarm_it.common import SwarmError


class ProjectionRetryTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_review_recovery.RecoveryTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.cmd
        self.note = self.flow.note
        self.cmd("cancel", "--reason", "retain terminal record")
        self.original = self.cmd("verify")
        self.note.write_bytes(b"draft 1")

    def check_recovery(self):
        self.assertEqual(self.note.read_bytes(), b"draft 2")
        (first,) = self.flow.home.glob("backups/*/findings.md")
        self.assertEqual(first.read_bytes(), b"draft 1")
        result = self.cmd("recover", "--preserve")
        second = Path(result["backup"]) / self.note.name
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), b"draft 1")
        self.assertEqual(second.read_bytes(), b"draft 2")
        self.assertEqual(self.cmd("verify"), self.original)

    def test_second_sharing_failure_cannot_overwrite_an_editor_save(self):
        replace = os.replace
        attempts = 0

        def locked(source, target):
            nonlocal attempts
            if target == self.note:
                attempts += 1
                if attempts == 2:
                    self.note.write_bytes(b"draft 2")
                if attempts <= 2:
                    raise PermissionError("sharing conflict")
            return replace(source, target)

        with patch.object(os, "replace", locked), self.assertRaisesRegex(SwarmError, "findings.md"):
            self.cmd("recover", "--preserve")
        self.assertEqual(attempts, 2)
        self.check_recovery()

    def test_new_edit_between_backup_and_atomic_write_is_preserved(self):
        atomic = store.atomic

        def interleave(path, value, **kwargs):
            if path == self.note:
                self.note.write_bytes(b"draft 2")
            return atomic(path, value, **kwargs)

        with patch.object(store, "atomic", interleave), self.assertRaisesRegex(SwarmError, "findings.md"):
            self.cmd("recover", "--preserve")
        self.check_recovery()

    def test_save_during_staging_is_checked_before_the_first_replace(self):
        fsync = os.fsync

        def autosave(fd):
            fsync(fd)
            if any(self.flow.home.glob(".writing-*")):
                self.note.write_bytes(b"draft 2")

        with patch.object(os, "fsync", autosave), self.assertRaisesRegex(SwarmError, "findings.md"):
            self.cmd("recover", "--preserve")
        self.check_recovery()

    def test_unchanged_target_can_be_retried(self):
        replace = os.replace
        attempts = 0

        def locked_once(source, target):
            nonlocal attempts
            if target == self.note:
                attempts += 1
                if attempts == 1:
                    raise PermissionError("sharing conflict")
            return replace(source, target)

        with patch.object(os, "replace", locked_once):
            result = self.cmd("recover", "--preserve")
        self.assertEqual(attempts, 2)
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), b"draft 1")
        self.assertEqual(self.cmd("verify"), self.original)

    @unittest.skipUnless(os.name == "nt", "Windows open-file replacement behavior")
    def test_editor_releases_real_windows_lock_after_autosave(self):
        with self.note.open("r+b") as editor:

            def autosave(_):
                editor.write(b"draft 2")
                editor.close()

            with patch.object(time, "sleep", autosave), self.assertRaisesRegex(SwarmError, "findings.md"):
                self.cmd("recover", "--preserve")
        self.check_recovery()
