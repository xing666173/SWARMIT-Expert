"""Exercise marker races without relying on Windows TCP timing."""

from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
from swarm_it import board


class ViewerRestart(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = self.root / "board.url"
        self.old = "http://127.0.0.1:11111/" + "a" * 32 + "/"
        self.marker.write_text(self.old, encoding="ascii")

    def test_recheck_replacement_with_real_run_proof(self):
        server = self.enterContext(board.make_server(lambda: {"id": "run"}, directory=self.root))
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        probe = board._probe_url

        def replace_on_timeout(directory, name, url):
            if url == self.old:
                self.marker.write_text(server.url, encoding="ascii")
                raise TimeoutError
            return probe(directory, name, url)

        with patch.object(board, "_probe_url", side_effect=replace_on_timeout) as retry:
            self.assertIsNone(board.live_url(self.root, "different-run"))
            self.marker.write_text(self.old, encoding="ascii")
            self.assertEqual(board.live_url(self.root, "run"), server.url)
            self.assertEqual(retry.call_count, 4)

    def test_no_repeat_on_same_or_invalid_marker(self):
        for replacement in (self.old, "http://example.invalid/"):
            self.marker.write_text(self.old, encoding="ascii")

            def timeout(*args, value=replacement):
                self.marker.write_text(value, encoding="ascii")
                raise TimeoutError

            with patch.object(board, "_probe_url", side_effect=timeout) as probe:
                self.assertIsNone(board.live_url(self.root, "run"))
                self.assertEqual(probe.call_count, 1)

    def test_limit_to_one_changed_marker(self):
        def churn(*args):
            self.marker.write_text(self.old if args[2] != self.old else self.old.replace("a", "b"), "ascii")
            raise TimeoutError

        with patch.object(board, "_probe_url", side_effect=churn) as probe:
            self.assertIsNone(board.live_url(self.root, "run"))
            self.assertEqual(probe.call_count, 2)
