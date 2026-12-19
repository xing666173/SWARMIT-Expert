"""Transaction-local rendering cost and real file readback with a synthetic receipt."""

from pathlib import Path
import unittest
from unittest.mock import patch

import test_store
from swarm_it import common, model, records, store


class ProjectionCostTests(unittest.TestCase):
    def setUp(self):
        self.case = test_store.StoreTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.db = self.case.db
        self.note = self.case.home / "findings.md"

    def test_entry_publish_and_final_read_keep_separate_checks(self):
        renders, reads, serializations = [], [], []
        original = Path.open

        def observe_open(path, mode="r", *args, **kwargs):
            if mode == "r+b" and path.parent == self.case.home:
                reads.append(path.name)
            return original(path, mode, *args, **kwargs)

        def render(state, **kwargs):
            renders.append(state["seq"])
            return records.project(state, **kwargs)

        def serialize(data):
            if isinstance(data, dict) and "schema" in data:
                serializations.append(data["seq"])
            return common.dumps(data)

        with (
            patch.object(store, "project", render),
            patch.object(store, "dumps", serialize),
            patch.object(Path, "open", observe_open),
        ):
            with self.db.edit(test_store.RUN, owner=test_store.OWNER) as (s, db, hashes, _):
                self.db.log_hook(db, s, hashes, "PostToolUse", test_store.OWNER)
                model.event(s, "report", "checked")
            current, latest = self.db.checked(test_store.RUN, automatic=True, hook_owner=test_store.OWNER)
        self.assertEqual(renders, [1, 2, 2])
        self.assertLessEqual(len(serializations), 5)
        self.assertEqual(reads, list(records.NAMES) * 3)
        self.assertEqual(latest, test_store.expected(current))
        (receipt,) = self.db.receipts(test_store.RUN)
        self.assertEqual(receipt["seq"], 1)
        self.assertEqual(receipt["record_hash"], common.digest(common.dumps(hashes)))
        self.assertNotEqual(hashes, latest)

    def test_late_save_during_publication_keeps_dirty_until_explicit_recovery(self):
        write = store.atomic

        def interleave(path, data, **kwargs):
            write(path, data, **kwargs)
            if path.name == "subExcel.md":
                self.note.write_bytes(b"late edit")

        with (
            patch.object(store, "atomic", interleave),
            self.assertRaisesRegex(common.SwarmError, "findings.md"),
            self.db.edit(test_store.RUN, owner=test_store.OWNER) as (s, *_),
        ):
            model.event(s, "report", "modified after submission")
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT dirty FROM runs").fetchone(), (1,))
        with self.assertRaises(common.SwarmError):
            self.db.checked(test_store.RUN, automatic=True, hook_owner=test_store.OWNER)
        self.assertEqual(self.note.read_bytes(), b"late edit")
        backup = Path(self.db.repair(test_store.RUN, test_store.OWNER))
        self.assertEqual((backup / self.note.name).read_bytes(), b"late edit")
        self.assertEqual(self.case.consistent()["seq"], 2)

    def test_same_revision_must_reread_external_changes_before_logging_a_receipt(self):
        s, _ = self.db.checked(test_store.RUN)
        self.note.write_bytes(b"x" * self.note.stat().st_size)
        with (
            self.assertRaisesRegex(common.SwarmError, "findings.md"),
            self.db.edit(test_store.RUN, owner=test_store.OWNER, expect=s["seq"]),
        ):
            self.fail("stale projection accepted")
        self.assertFalse(self.db.receipts(test_store.RUN))
        self.assertEqual(self.db.read(test_store.RUN), s)
