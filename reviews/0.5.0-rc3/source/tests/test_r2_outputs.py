"""Exercise store evidence publication using inert test results and disposable files."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_store


class ReportPreservation(unittest.TestCase):
    def test_existing_report_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "store.json"
            out.write_bytes(b"archived report")
            with (
                patch.object(test_store.unittest, "TextTestRunner") as runner,
                self.assertRaises(FileExistsError),
            ):
                runner.return_value.run.return_value = unittest.TestResult()
                test_store.evidence(out)
            self.assertEqual(out.read_bytes(), b"archived report")

    def test_report_saved_during_measurement_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "store.json"

            def run(_):
                out.write_bytes(b"parallel measurement")
                return unittest.TestResult()

            with (
                patch.object(test_store.unittest, "TextTestRunner") as runner,
                self.assertRaises(FileExistsError),
            ):
                runner.return_value.run.side_effect = run
                test_store.evidence(out)
            self.assertEqual(out.read_bytes(), b"parallel measurement")

    def test_output_metadata_does_not_suggest_replacing_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "fresh/store.json"
            with patch.object(test_store.unittest, "TextTestRunner") as runner:
                runner.return_value.run.return_value = unittest.TestResult()
                test_store.evidence(out)
            self.assertNotIn("docs/evidence/", out.read_text("utf-8"))
