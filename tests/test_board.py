"""Exercise the real loopback viewer with a bounded, in-memory state provider."""

import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import bootstrap
from swarm_it import board
from swarm_it.common import SwarmError


class ViewerTests(unittest.TestCase):
    def setUp(self):
        self.state = {"id": "local", "seq": 1, "rows": [], "label": "校验中"}
        self.calls = 0

        def snapshot():
            self.calls += 1
            if self.state is None:
                raise RuntimeError("sensitive detail")
            return self.state

        self.server = board.make_server(snapshot)
        self.url = urlsplit(self.server.url)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, suffix, method="GET", headers=()):
        path = suffix if suffix.startswith("/") else self.url.path + suffix
        conn = http.client.HTTPConnection("127.0.0.1", self.url.port, timeout=2)
        try:
            conn.putrequest(method, path, skip_host=any(k == "Host" for k, _ in headers))
            for key, val in headers:
                conn.putheader(key, val)
            conn.endheaders()
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_loopback_read_only_and_opaque_per_start_url(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertRegex(self.url.path, r"^/[A-Za-z0-9_-]{32}/$")
        with board.make_server(lambda: {}) as other:
            self.assertNotEqual(urlsplit(other.url).path, self.url.path)
        for path in (
            "/",
            "/state",
            "/invalid/state",
            "../",
            "..%2fboard.url",
            "work",
            "board.url",
            "index.html",
            "state?a=1",
            "app.js/../state",
        ):
            self.assertEqual(self.request(path)[0], 404, path)
        for method in ("POST", "OPTIONS", "PUT", "PATCH", "DELETE"):
            self.assertIn(self.request("state", method)[0], (405, 501))
        self.assertEqual(self.calls, 0)
        for port in (False, -1, 65536, "8080", None):
            with self.assertRaises(SwarmError):
                board.make_server(lambda: {}, port)

    def test_assets_and_headers(self):
        for item, mime in (
            ("", "text/html"),
            ("style.css", "text/css"),
            ("app.js", "text/javascript"),
            ("tree.js", "text/javascript"),
            ("tree.css", "text/css"),
            ("state", "application/json"),
        ):
            status, headers, body = self.request(item)
            self.assertEqual(status, 200)
            self.assertEqual(headers.get_content_type(), mime)
            self.assertEqual(int(headers["Content-Length"]), len(body))
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
            self.assertEqual(headers["X-Frame-Options"], "DENY")
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertNotIn("unsafe-inline", headers["Content-Security-Policy"])
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertNotIn(self.url.path.encode(), body)
            self.assertEqual(self.request(item, "HEAD")[2], b"")

    def test_explicit_port_is_exclusive(self):
        with self.assertRaises(OSError):
            with board.make_server(lambda: {}, self.url.port):
                self.fail("two viewers bound the same port")
        self.assertEqual(self.request("state")[0], 200)

    def test_host_origin_and_opening_navigation(self):
        host, origin = self.url.netloc, "http://" + self.url.netloc
        for headers in (
            [("Host", "localhost")],
            [("Host", host), ("Host", host)],
            [("Origin", "null")],
            [("Origin", "https://example.invalid")],
            [("Origin", origin), ("Origin", origin)],
            [("Sec-Fetch-Site", "same-site")],
            [("Sec-Fetch-Site", "cross-site")],
        ):
            self.assertEqual(self.request("state", headers=headers)[0], 404, headers)
        navigation = [("Sec-Fetch-Site", "cross-site"), ("Sec-Fetch-Mode", "navigate")]
        self.assertEqual(self.request("", headers=navigation)[0], 200)
        self.assertEqual(self.request("state", headers=navigation)[0], 404)
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.request("state", headers=[("Origin", origin)])[0], 200)

    def test_fresh_snapshots_and_error_redaction(self):
        for seq in (1, 2):
            self.state["seq"] = seq
            self.assertEqual(json.loads(self.request("state")[2]), self.state)
        self.state = None
        status, _, body = self.request("state")
        self.assertEqual(status, 503)
        self.assertNotIn(b"sensitive", body)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.marker = self.home / "board.url"
        self.store = SimpleNamespace(root=self.home, read=lambda _: {}, directory=lambda _: self.home)

    def control(self, action):
        return board.command(self.store, "local", action, 0, lambda: {})

    def child(self):
        """Run a real second interpreter, without invoking Codex or importing user settings."""
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from swarm_it import board
from swarm_it.common import SwarmError
try:
    board.serve(Path(sys.argv[2]), 'local', lambda: {'id': 'local', 'seq': 1, 'rows': []})
except SwarmError:
    raise SystemExit(23)
"""
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", script, str(bootstrap.SCRIPTS), str(self.home)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        def cleanup():
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=5)

        self.addCleanup(cleanup)
        return proc

    def await_live(self):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            url = board.live_url(self.home, "local")
            if url:
                return url
            time.sleep(0.05)
        self.fail("loopback server did not become ready")

    def test_real_cli_simultaneous_start_and_restart(self):
        command = [
            sys.executable,
            "-I",
            "-B",
            str(bootstrap.SCRIPTS / "swarm.py"),
            "--root",
            str(self.home),
            "--run",
            "local",
        ]

        def invoke(*args):
            process = subprocess.run(
                [*command, *args],
                capture_output=True,
                encoding="utf-8",
                timeout=20,
                env={**os.environ, "CODEX_THREAD_ID": "board-fixture", "CODEX_SESSION_ID": "board-fixture"},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            return json.loads(process.stdout)

        plan = bootstrap.SCRIPTS.parent / "assets" / "plan.example.json"
        invoke("init", str(plan), "--capacity", "2")
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(invoke, "board", "start") for _ in range(2)]
                results = [f.result() for f in futures]
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[0], invoke("board", "url"))
            url = urlsplit(results[0]["url"])
            conn = http.client.HTTPConnection("127.0.0.1", url.port, timeout=2)
            try:
                conn.request("GET", url.path + "state")
                state = json.loads(conn.getresponse().read())
            finally:
                conn.close()
            self.assertEqual(state["id"], "local")
            self.assertTrue(state["gates"]["board"])
            self.assertNotIn("confirmation", state)
            self.assertTrue(all("subject" not in row for row in state["rows"]))
            self.assertTrue(invoke("board", "stop")["stopped"])
            self.assertNotEqual(results[0], invoke("board", "start"))
        finally:
            invoke("board", "stop")

    def test_concurrent_start_only_one_process_owns_marker(self):
        procs = [self.child(), self.child()]
        url = self.await_live()
        deadline = time.monotonic() + 5
        while all(p.poll() is None for p in procs) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertCountEqual([p.poll() for p in procs], [None, 23])
        self.assertIsNone(board.live_url(self.home, "other"))
        self.assertEqual(self.control("start"), {"url": url})
        self.assertFalse(list(self.home.glob("board.stale-*")))
        self.assertEqual(self.control("stop"), {"stopped": True})
        self.assertCountEqual([p.wait(timeout=5) for p in procs], [0, 23])
        self.assertFalse(self.marker.exists())

    def test_crash_releases_lock_and_backup_preserves_old_marker(self):
        proc = self.child()
        old = self.await_live()
        proc.terminate()
        proc.wait(timeout=5)
        other = self.child()
        self.assertNotEqual(old, self.await_live())
        self.control("stop")
        self.assertEqual(other.wait(timeout=5), 0)
        self.assertEqual([p.read_text("ascii") for p in self.home.glob("board.stale-*")], [old])

    def test_unrelated_marker_or_log_is_preserved(self):
        with patch.object(board.subprocess, "Popen") as launch:
            for content in (
                b"custom",
                b"\xff",
                b"x" * 200,
                b"http://example.invalid:9/" + b"a" * 32 + b"/",
            ):
                self.marker.write_bytes(content)
                self.assertIsNone(board.live_url(self.home, "local"))
                for action in ("start", "stop"):
                    with self.assertRaises(SwarmError):
                        self.control(action)
                self.assertEqual(self.marker.read_bytes(), content)
            self.marker.unlink()
            log = self.home / "board.log"
            log.write_bytes(b"existing user log")
            with self.assertRaises(SwarmError):
                self.control("start")
            self.assertEqual(log.read_bytes(), b"existing user log")
            launch.assert_not_called()

    def test_transient_sharing_failure_rechecks_token_before_retry(self):
        url = "http://127.0.0.1:55555/" + "a" * 32 + "/"
        self.marker.write_text(url, encoding="ascii")
        real = Path.unlink
        failures = 2

        def interrupted(path, *args, **kwargs):
            nonlocal failures
            if path == self.marker and failures:
                failures -= 1
                raise PermissionError("temporary sharing conflict")
            return real(path, *args, **kwargs)

        with patch.object(Path, "unlink", interrupted):
            board._remove_marker(self.home, url)
        self.assertEqual(failures, 0)
        self.assertFalse(self.marker.exists())
        self.marker.write_text(url, encoding="ascii")
        other = url.replace("a", "b")

        def replace_on_conflict(*args, **kwargs):
            self.marker.write_text(other, encoding="ascii")
            raise PermissionError("concurrent replacement")

        with patch.object(Path, "unlink", replace_on_conflict), self.assertRaises(SwarmError):
            board._remove_marker(self.home, url)
        self.assertEqual(self.marker.read_text(), other)

    def test_directory_and_hard_links_are_not_opened_as_files(self):
        other = self.home / "other"
        other.write_bytes(b"")
        with patch.object(board.subprocess, "Popen") as launch:
            for name in ("board.command.lock", "board.log", "board.url"):
                path = self.home / name
                path.mkdir()
                with self.assertRaises(SwarmError):
                    self.control("start")
                path.rmdir()
                os.link(other, path)
                with self.assertRaises(SwarmError):
                    self.control("start")
                self.assertEqual(other.read_bytes(), b"")
                path.unlink()
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
