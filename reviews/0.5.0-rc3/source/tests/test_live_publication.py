"""Exercise the real reader and loopback server between DB commit and file publication."""

import http.client
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import bootstrap  # noqa: F401
import test_store
from swarm_it import board, runtime, store
from swarm_it.common import SwarmError


class LivePublicationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.name = test_store.RUN
        self.db = store.Store(self.directory)
        self.db.create(test_store.state(), test_store.OWNER)
        self.home = self.db.directory(self.name)
        self.reader = store.Store(self.directory)
        self.dirty = threading.Event()
        self.observed = threading.Event()
        self.next_owner = None
        load = self.reader._load
        flush = self.db._flush

        def read_generation(*args, **kwargs):
            current = load(*args, **kwargs)
            if current[1]:
                self.observed.set()
            return current

        def finish(db, *args, **kwargs):
            self.dirty.set()
            if not self.observed.wait(3):
                raise TimeoutError("No concurrent observer")
            if self.next_owner:
                db.execute("UPDATE runs SET owner=? WHERE name=?", (self.next_owner, self.name))
            flush(db, *args, **kwargs)

        self.reader._load = read_generation
        self.db._flush = finish

    def change(self):
        with self.db.edit(self.name, owner=test_store.OWNER) as (s, *_):
            s["capacity"] += 1

    def concurrent(self, read):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.change)
            try:
                self.assertTrue(self.dirty.wait(3))
                return read()
            finally:
                self.observed.set()
                future.result(timeout=4)

    def serve(self):
        def snapshot():
            return runtime.snapshot(self.reader, self.name, online=True)

        server = board.make_server(snapshot, directory=self.home)
        (self.home / "board.url").write_text(server.url, "ascii")
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.url

    def test_dashboard_get_during_publication(self):
        addr = urlsplit(self.serve())

        def get():
            client = http.client.HTTPConnection("127.0.0.1", addr.port, timeout=2)
            try:
                client.request("GET", addr.path + "state")
                response = client.getresponse()
                return response.status, response.read()
            finally:
                client.close()

        status, body = self.concurrent(get)
        self.assertTrue(self.observed.is_set())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["seq"], 2)

    def test_gate_head_during_publication(self):
        url = self.serve()
        result = self.concurrent(lambda: board.live_url(self.home, self.name))
        self.assertTrue(self.observed.is_set())
        self.assertIsNotNone(result)
        self.assertEqual(result, url)

    def test_verified_observation_during_publication(self):
        s, owner, receipts = self.concurrent(lambda: self.reader.observed(self.name, verify=True))
        self.assertEqual((s["seq"], owner, receipts), (2, test_store.OWNER, []))
        self.assertEqual(s["capacity"], test_store.WRITERS + 1)

    def test_owner_change_during_retry_is_refused(self):
        self.next_owner = test_store.OTHER
        with self.assertRaises(SwarmError):
            self.concurrent(lambda: self.reader.observed(self.name, verify=True))

    def test_interrupted_publication_is_not_masked_or_repaired(self):
        with self.db.connect() as db:
            db.execute("UPDATE runs SET dirty=1 WHERE name=?", (self.name,))
        path = self.home / "findings.md"
        path.write_text("external edit", "utf8")
        self.serve()
        start = time.monotonic()
        self.assertIsNone(board.live_url(self.home, self.name))
        with self.assertRaisesRegex(SwarmError, "尚未同步"):
            self.reader.observed(self.name, verify=True)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(path.read_text("utf8"), "external edit")
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT dirty FROM runs").fetchone(), (1,))

    def test_clean_state_with_edit_still_requires_recovery(self):
        path = self.home / "progress.md"
        path.write_text("foreign", "utf8")
        with self.assertRaises(SwarmError):
            self.reader.observed(self.name, verify=True)
        self.assertEqual(path.read_text("utf8"), "foreign")
