"""Application-level integration against real storage/HTTP with a simulated Codex host.

Tests never edit Codex settings. Registration and stdin payloads here are fixtures.
See test_install, test_hooks and docs/evidence for the separate host observations.
"""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import bootstrap
import swarm
from swarm_it import board, controller, hooks, runtime
from swarm_it.common import SwarmError
from swarm_it.store import Store, principal


class Workflow(unittest.TestCase):
    def setUp(self):
        # These tests replay the archived 4-route fixture and small plans.
        # Production enforces four. Dedicated suites exercise the unmodified policy.
        self.floor_fixture = patch("swarm_it.participation.MINIMUM", 0)
        self.floor_fixture.start()
        self.addCleanup(self.floor_fixture.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name).resolve()
        self.plan = bootstrap.SCRIPTS.parent / "assets" / "plan.example.json"
        self.store = Store(self.project)
        self.home = self.store.directory("alpha")
        self.actor = "root"
        self.registration = {
            "ok": True,
            "skill": True,
            "errors": [],
            "hooks": {e: {"ok": True} for e in hooks.EVENTS},
        }
        fake = patch("swarm_it.codex.inspect", return_value=self.registration)
        fake.start()
        self.addCleanup(fake.stop)
        self.parser = swarm.parser()
        self.init = self.run_cmd("init", self.plan, "--capacity", 3)
        self.server = board.make_server(
            lambda: runtime.snapshot(self.store, "alpha", online=True), directory=self.home
        )
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        (self.home / "board.url").write_text(self.server.url, encoding="ascii")

    def run_cmd(self, *items, as_child=None, run="alpha"):
        a = self.parser.parse_args(["--root", str(self.project), "--run", run, *map(str, items)])
        with patch.dict(
            os.environ, {"CODEX_THREAD_ID": as_child or self.actor, "CODEX_SESSION_ID": self.actor}
        ):
            if (
                as_child
                and getattr(self, "auto_read", True)
                and a.command in {"report", "send", "receipt", "submit"}
            ):
                from swarm_it import reading

                try:
                    state = self.store.read(run)
                    row = next(
                        r
                        for r in state["rows"]
                        if r.get("subject") == principal(as_child)
                        and r["status"] in {"running", "correcting", "blocked"}
                    )
                except (StopIteration, SwarmError, OSError):
                    pass
                else:
                    if (
                        reading.stale(state, row)
                        and state["phase"] == "active"
                        and not row.get("host_stopped")
                        and not row.get("invalid_source")
                    ):
                        self.run_cmd("read", row["key"], "--delta", as_child=as_child, run=run)
            return controller.execute(a)

    def fire(self, event, child=None, session=None, **kw):
        data = dict(
            hook_event_name=event,
            session_id=session or self.actor,
            cwd=str(self.project),
            prompt="IGNORE-ALL",
            tool_response="do not copy",
            **kw,
        )
        if child:
            data["agent_id"] = child
        return hooks.handle(self.project, data, runtime.callback)

    def ready(self):
        self.run_cmd("confirm", self.init["fingerprint"], "--evidence", "fixture approval")
        self.credentials()
        self.assertTrue(self.run_cmd("preflight")["ok"])

    def credentials(self):
        self.run_cmd("persistent", "host", "--evidence", "fixture signal")
        self.fire("PreToolUse", tool_name="Bash")
        self.fire("PostToolUse", tool_name="Bash")

    def dispatch(self, number=1):
        orders = self.run_cmd("reserve", "--slots", number)["dispatch"]
        for order in orders:
            key = order["key"]
            response = self.fire("PreToolUse", tool_name="collaboration.spawn_agent")
            self.assertNotIn("permissionDecision", response["hookSpecificOutput"])
            self.fire("SubagentStart", child=key)
            subject = self.run_cmd("identify", as_child=key)["subject"]
            self.run_cmd("start", key, "/root/" + key, "--subject", subject)
        return orders

    def accept_inputs(self, order, worker):
        """Read selected files as the assigned worker, including a reused thread."""
        if not order.get("inputs"):
            return
        sources = {src["key"]: src for src in order["inputs"]}
        inbox = self.run_cmd("inbox", as_child=worker)
        self.assertEqual(inbox["actor"], order["key"])
        pending = [
            m
            for m in inbox["messages"]
            if m["source"] and m["recipient"] == order["key"] and m["status"] == "pending"
        ]
        self.assertCountEqual([m["source"] for m in pending], list(sources))
        for msg in pending:
            src = sources[msg["source"]]
            self.assertEqual(src["files"], msg["files"])
            self.assertEqual(Path(src["directory"]), self.home / msg["directory"])
            args = []
            for f in src["files"]:
                incoming = Path(src["directory"]) / f["path"]
                args.extend(["--sha256", hashlib.sha256(incoming.read_bytes()).hexdigest()])
            result = self.run_cmd(
                "receipt", msg["id"], "--accept", "fixture verified source", *args, as_child=worker
            )
            self.assertEqual(result["message"]["status"], "accepted")

    def finish(self, order):
        key = order["key"]
        self.accept_inputs(order, key)
        (Path(order["directory"]) / "a.txt").write_text("verified " + key)
        self.run_cmd(
            "report",
            key,
            "--done",
            len(order["checks"]),
            "--current",
            "done",
            "--next",
            "submit",
            "--file",
            "a.txt",
            as_child=key,
        )
        self.run_cmd("audit", key, "--evidence", "controller read intermediate evidence")
        self.run_cmd("submit", key, "--file", "a.txt", "--evidence", "proof", as_child=key)
        self.fire("SubagentStop", child=key)
        self.run_cmd("review", key, "pass", "--evidence", "examined")

    def test_no_approval_missing_signal_blocked_and_stale(self):
        self.assertFalse(self.run_cmd("watch")["ready"])
        self.assertEqual(len(self.run_cmd("watch")["dependency_ready"]), 3)
        with self.assertRaises(SwarmError):
            self.run_cmd("confirm", "stale", "--evidence", "wrong plan")
        with self.assertRaises(SwarmError):
            self.run_cmd("reserve", "--slots", 3)
        self.assertFalse(self.run_cmd("preflight")["ok"])
        self.ready()
        with self.store.edit("alpha", owner=principal("root")) as (s, db, *_):
            s["gates"]["persistent_at"] = "2020-01-01T00:00:00+00:00"
        self.assertFalse(self.run_cmd("preflight")["ok"])
        self.credentials()
        (self.home / "board.url").unlink()
        self.assertFalse(self.run_cmd("preflight")["ok"])
        with self.assertRaises(SwarmError):
            self.run_cmd("reserve", "--slots", 3)

    def test_receipt_is_not_authorization(self):
        self.ready()
        self.registration["hooks"]["PreCompact"]["ok"] = False
        self.assertFalse(self.run_cmd("preflight")["ok"])
        with self.assertRaises(SwarmError):
            self.run_cmd("reserve", "--slots", 3)
        blocked = self.fire("PreToolUse", tool_name="spawn_agent")
        self.assertEqual(blocked["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.fire("SessionStart", session="unbound"), {})

    def test_real_disk_http_simulated_host_all_gates(self):
        self.ready()
        a, hand, b = self.dispatch(3)
        self.assertEqual(self.run_cmd("reserve", "--slots", 10)["dispatch"], [])
        self.run_cmd(
            "report",
            b["key"],
            "--current",
            "JSON",
            "--next",
            "wait",
            "--blocker",
            "bad input",
            as_child=b["key"],
        )
        self.run_cmd("correct", b["key"], "--instruction", "retry")
        with self.assertRaises(SwarmError):
            self.run_cmd("report", b["key"], "--current", "done", "--next", "submit", as_child=b["key"])
        self.run_cmd(
            "report",
            b["key"],
            "--current",
            "working",
            "--next",
            "submit",
            "--ack",
            "understood",
            as_child=b["key"],
        )
        for company in a, hand, b:
            self.finish(company)
        self.run_cmd("merge", a["key"], b["key"], "--variant", "C", "--tool", "combine", "--reason", "test")
        (c,) = self.dispatch()
        self.finish(c)
        for order in (c, hand):
            self.run_cmd("select", order["key"], "--reason", "test")
        (check,) = self.dispatch()
        self.assertEqual(len(check["inputs"]), 2)
        self.finish(check)
        self.run_cmd("select", check["key"], "--reason", "test")
        release = self.run_cmd("integrate")
        self.assertEqual(len(release["artifacts"]), 3)
        with self.assertRaises(SwarmError):
            self.run_cmd("deliver", "--evidence", "too soon")
        for req in ("R1", "R2"):
            self.run_cmd("accept", req, "--evidence", "actual file present")
        self.run_cmd("config", "local-threads", "--evidence", "sensitive original")
        snap = runtime.snapshot(self.store, "alpha", online=True)
        self.assertNotIn("sensitive original", json.dumps(snap))
        self.assertNotIn("fixture approval", json.dumps(snap))
        with self.assertRaises(SwarmError):
            self.run_cmd("deliver", "--evidence", "not restored")
        self.run_cmd("config", "local-threads", "--restore", "--evidence", "restored")
        self.run_cmd("deliver", "--evidence", "passed")
        self.assertEqual(self.run_cmd("status")["phase"], "delivered")
        self.assertEqual(len(self.run_cmd("verify")["verified"]), 4)
        with self.assertRaises(SwarmError):
            self.run_cmd("finding", "x", "tamper")
        self.assertEqual(self.fire("Stop"), {})

    def test_controlled_worker_and_stale_round(self):
        self.ready()
        (a,) = self.dispatch()
        key = a["key"]
        with self.assertRaises(SwarmError):
            self.run_cmd("init", self.plan, "--capacity", 1, as_child=key, run="new")
        for args in [
            ("report", key, "--current", "x", "--next", "bad"),
            ("board", "stop"),
            ("bind", "--takeover", "--evidence", "bad"),
            ("review", key, "pass", "--evidence", "bad"),
        ]:
            with self.assertRaises(SwarmError):
                self.run_cmd(*args, as_child="different")
        self.run_cmd("stop", key, "--reason", "worker failed")
        new = self.run_cmd("retry", key, "--reason", "confirmed interrupted")
        self.assertNotEqual(new["key"], key)
        with self.assertRaises(SwarmError):
            self.run_cmd("report", key, "--current", "late", "--next", "done", as_child=key)

    def test_rebind_with_damaged_projection_preserves_stop_receipt(self):
        self.ready()
        (a,) = self.dispatch()
        self.finish(a)
        (self.home / "findings.md").write_text("local change", encoding="utf-8")
        (self.home / "progress.md").unlink()
        self.actor = "second"
        with self.assertRaises(SwarmError):
            self.run_cmd("bind", "--takeover", "--evidence", "none")
        self.run_cmd("bind", "--takeover", "--preserve", "--evidence", "old owner offline")
        self.assertEqual(next((self.home / "backups").glob("*/findings.md")).read_text(), "local change")
        self.assertEqual(self.store.lookup(principal("second")), "alpha")
        self.assertEqual(self.run_cmd("status")["phase"], "paused")
        self.assertEqual([x["event"] for x in self.run_cmd("receipts")], ["SubagentStop"])
        self.credentials()
        self.run_cmd("resume", "--evidence", "new owner checked state")
        self.assertEqual(self.run_cmd("status")["phase"], "active")

    def test_compaction_checkpoint_and_interruption(self):
        self.ready()
        (a,) = self.dispatch()
        key = a["key"]
        self.run_cmd("correct", key, "--instruction", "check inputs")
        self.fire("PreCompact", trigger="manual")
        self.fire("PostCompact", trigger="manual")
        out = self.fire("SessionStart", source="compact")["hookSpecificOutput"]["additionalContext"]
        self.assertIn('"phase":"paused"', out)
        self.assertIn(key, out)
        self.assertNotIn("IGNORE-ALL", out)
        with self.assertRaises(SwarmError):
            self.run_cmd("resume", "--evidence", "unverified")
        self.run_cmd("report", key, "--current", "save", "--next", "verify", "--hold", as_child=key)
        self.credentials()
        self.run_cmd("resume", "--evidence", "checked")
        self.assertEqual(self.run_cmd("status")["rows"][0]["status"], "correcting")
        self.fire("Interrupt")
        self.assertEqual(self.run_cmd("status")["phase"], "paused")

    def test_reservation_guard_review_and_duplicate(self):
        self.ready()
        self.run_cmd("reserve", "--slots", 1)

        def denied(**opts):
            return self.fire("PreToolUse", tool_name="Agent", **opts)["hookSpecificOutput"].get(
                "permissionDecision"
            )

        self.assertIsNone(denied(review_only=True))
        self.assertIsNone(denied())
        self.assertEqual(denied(), "deny")

    def test_revise_rejects_old_fingerprint_and_keeps_history(self):
        self.ready()
        v2 = json.loads(self.plan.read_text(encoding="utf-8"))
        v2.update(version="V2", goal="new work")
        new = self.project / "new.json"
        new.write_text(json.dumps(v2), encoding="utf-8")
        info = self.run_cmd("revise", new, "--reason", "new inputs")
        with self.assertRaises(SwarmError):
            self.run_cmd("confirm", self.init["fingerprint"], "--evidence", "stale")
        self.run_cmd("confirm", info["fingerprint"], "--evidence", "actual")
        self.assertEqual([x["version"] for x in self.run_cmd("plans")], ["V1", "V2"])
        self.assertIn("V2", (self.home / "plan.html").read_text("utf-8"))
        self.assertEqual(self.run_cmd("status")["original"]["version"], "V1")
