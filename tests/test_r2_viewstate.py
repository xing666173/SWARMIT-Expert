"""Real local HEAD requests, simulated Codex events and deterministic interleavings."""

import http.client
from inspect import signature
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import test_runtime
from swarm_it import board, runtime
from swarm_it.common import SwarmError


class ViewerConsistency(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.marker = self.flow.home / "board.url"

    def viewer(self):
        url = urlsplit(self.cmd("board", "url")["url"])
        client = http.client.HTTPConnection("127.0.0.1", url.port, timeout=3)
        try:
            client.request("GET", url.path + "state")
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            return json.loads(response.read())
        finally:
            client.close()

    def takeover(self):
        self.flow.actor = "new-owner"
        self.cmd("bind", "--takeover", "--evidence", "previous owner stopped")

    def test_watch_checks_viewer_without_a_free_dispatch_slot(self):
        self.cmd("reserve", "--slots", 3)
        online = self.cmd("watch")
        self.assertFalse(online["ready"])
        self.assertEqual(online["gate_issues"], [])
        self.cmd("board", "stop")
        self.assertFalse(self.cmd("status")["gates"]["board"])
        offline = self.cmd("watch")
        self.assertIn("board", str(offline["gate_issues"]))
        self.assertEqual(offline["seq"], online["seq"])
        self.marker.write_text(self.flow.server.url, encoding="ascii")
        self.assertEqual(self.cmd("watch"), online)

    def test_stop_before_a_successful_head_is_consumed_retires_that_address(self):
        connection = http.client.HTTPConnection
        receive = connection.getresponse

        def interleave(client):
            response = receive(client)
            self.assertEqual(response.status, 200)
            with patch.object(connection, "getresponse", receive):
                self.cmd("board", "stop")
            return response

        with patch.object(connection, "getresponse", interleave):
            with self.assertRaisesRegex(SwarmError, "The board is not running"):
                self.cmd("board", "url")
        self.assertFalse(self.marker.exists())

    def test_stop_after_registration_cannot_authorize_a_later_reservation(self):
        inspect = runtime.registration

        def interleave(store, name):
            result = inspect(store, name)
            self.assertEqual(result[1], self.flow.server.url)
            self.cmd("board", "stop")
            return result

        with patch.object(runtime, "registration", interleave):
            with self.assertRaisesRegex(SwarmError, "board"):
                self.cmd("reserve", "--slots", 1)
        self.assertFalse(self.cmd("status")["gates"]["board"])
        self.assertTrue(all(r["status"] == "pending" for r in self.cmd("status")["rows"]))
        self.marker.write_text(self.flow.server.url, encoding="ascii")
        self.assertEqual(len(self.cmd("reserve", "--slots", 1)["dispatch"]), 1)

    def test_restarted_viewer_needs_its_own_health_check_before_dispatch(self):
        # Earlier releases do not yet take a directory to scope the viewer.
        opts = (
            {"directory": self.flow.home} if "directory" in signature(board.make_server).parameters else {}
        )
        new = self.enterContext(
            board.make_server(lambda: runtime.snapshot(self.flow.store, "alpha", online=True), **opts)
        )
        thread = threading.Thread(target=new.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(new.shutdown)
        inspect = runtime.registration

        def switch_viewer(store, name):
            result = inspect(store, name)
            self.assertEqual(result[1], self.flow.server.url)
            self.cmd("board", "stop")
            self.marker.write_text(new.url, encoding="ascii")
            return result

        with patch.object(runtime, "registration", switch_viewer):
            with self.assertRaisesRegex(SwarmError, "board"):
                self.cmd("reserve", "--slots", 1)
        self.assertEqual(self.cmd("board", "url")["url"], new.url)
        self.assertEqual(self.cmd("preflight")["url"], new.url)
        self.assertTrue(self.cmd("watch")["ready"])

    def test_start_reusing_a_viewer_rechecks_ownership_after_waiting(self):
        probe = board.live_url

        def interleave(directory, name):
            url = probe(directory, name)
            with patch.object(board, "live_url", probe):
                self.takeover()
            return url

        with patch.object(board, "live_url", interleave):
            with self.assertRaisesRegex(SwarmError, "bound main session"):
                self.cmd("board", "start")
        self.assertEqual(self.cmd("board", "start")["url"], self.flow.server.url)
        self.assertEqual(self.viewer()["phase"], "paused")

    def test_takeover_keeps_unregistered_launch_and_stopped_worker_until_reconciled(self):
        (worker,) = self.flow.dispatch()
        key = worker["key"]
        self.flow.fire("SubagentStop", child=key)
        (slot,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        self.flow.fire("SubagentStart", child="unregistered")
        self.takeover()
        snapshot = self.viewer()
        rows = {r["key"]: r for r in snapshot["rows"]}
        self.assertTrue(rows[key]["host_stopped"])
        self.assertNotIn("launch_seen", rows[slot["key"]])
        self.assertEqual(rows[slot["key"]]["status"], "reserved")
        watch = self.cmd("watch")
        self.assertEqual(watch["seq"], snapshot["seq"])
        checks = {item["key"]: item["action"] for item in watch["checks"]}
        self.assertNotIn("submit", checks[key])
        self.assertNotIn("register the agent or", checks[slot["key"]])
        with patch.object(runtime, "is_stale", lambda _, r: r["key"] in {key, slot["key"]}):
            stale = self.cmd("watch")["checks"]
        self.assertIn("Needs verification", str(stale))
        self.assertNotIn("follow up", str(stale))
        self.flow.fire("SubagentStop", child="unregistered")
        for task in (key, slot["key"]):
            self.assertIn("stop", checks[task])
            self.cmd("stop", task, "--reason", "verified stopped")
        self.cmd("cancel", "--reason", "work cancelled")
        self.cmd("unbind")
        self.assertEqual(self.viewer()["phase"], "cancelled")
        self.cmd("board", "stop")
        closed = self.cmd("watch")
        for field in ("ready", "dependency_ready", "queued", "checks", "gate_issues"):
            self.assertEqual(closed[field], [])

    def test_cancelled_worker_output_drift_is_historical(self):
        (job,) = self.flow.dispatch()
        self.flow.finish(job)
        self.cmd("cancel", "--reason", "no longer needed")
        seq = self.viewer()["seq"]
        Path(job["directory"], "a.txt").write_bytes(b"later change")
        watch = self.cmd("watch")
        self.assertEqual(watch["phase"], "cancelled")
        self.assertEqual(watch["seq"], seq)
        self.assertEqual(watch["gate_issues"], [])
        self.assertIn("hash changed", str(watch["checks"]))
        self.assertNotIn("fix", str(watch["checks"]))
