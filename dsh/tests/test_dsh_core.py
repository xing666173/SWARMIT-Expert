"""Real controller, Markdown, SQLite and HTTP. DSH notifications are synthetic."""

import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bootstrap
import swarm
import swarm_it
from swarm_it import board, concise, controller, runtime
from swarm_it.common import SwarmError, digest
from swarm_it.store import Store, dsh_identity


class DshController(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "SWARM_IT_HOST": "dsh",
                    "SWARM_IT_DSH_ROOT_ID": "leader",
                    "SWARM_IT_DSH_AGENT_ID": "leader",
                    "CODEX_THREAD_ID": "stale",
                    "CODEX_SESSION_ID": "stale",
                    "CODEX_HOME": "must-not-use",
                },
            )
        )
        events = ("start", "tool_start", "tool_end", "stop")
        self.reg = dict(
            ok=True,
            skill=True,
            hooks={name: {"ok": True} for name in events},
            capacity=3,
            persistent=True,
            profile={"source": "dsh", "model": "deepseek-v4-pro", "effort": "max"},
        )
        self.usage = None
        dsh = SimpleNamespace(
            EVENTS=events,
            inspect=lambda root: self.reg,
            snapshot=lambda root, owner, run=None: self.usage,
        )
        self.enterContext(patch.object(swarm_it, "dsh", dsh, create=True))
        self.enterContext(patch.object(board, "native_view", create=True, return_value={}))
        self.store = Store(self.root)
        self.parser = swarm.parser()
        self.plan = bootstrap.SCRIPTS.parent / "assets" / "plan.example.json"
        self.init = self.cmd("--run", "demo", "init", self.plan, "--capacity", 3)
        self.home = self.store.directory("demo")
        server = board.make_server(
            lambda: runtime.snapshot(self.store, "demo", online=True), directory=self.home
        )
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (self.home / "board.url").write_text(server.url, encoding="ascii")

    def cmd(self, *parts, actor="leader"):
        parsed = self.parser.parse_args(["--root", str(self.root), *map(str, parts)])
        with patch.dict(os.environ, SWARM_IT_DSH_AGENT_ID=actor):
            return controller.execute(parsed)

    def fire(self, event, actor="leader", tool="swarm_it", **extra):
        data = dict(root_id="leader", agent_id=actor, event=event, tool_name=tool)
        data.update(run="demo", at=time.time_ns() // 1000000, uid=digest(str(time.time_ns())))
        with patch.dict(os.environ, SWARM_IT_DSH_AGENT_ID=actor):
            return runtime.dsh_event(self.root, data | extra)

    def confirm(self):
        self.cmd("confirm", self.init["fingerprint"], "--evidence", "fixture approval")
        self.cmd("persistent", "host", "--evidence", "fixture state")

    def ready(self):
        self.confirm()
        self.fire("tool_start")
        self.fire("tool_end")
        self.assertTrue(self.cmd("preflight")["ok"])

    def start(self, order, tool="subagent"):
        key = order["key"]
        self.assertFalse(self.fire("tool_start", tool=tool)["deny"])
        self.fire("start", key)
        short = self.cmd("identify", actor=key)["subject"]
        self.cmd("start", key, "worker-" + key, "--subject", short)
        with self.assertRaises(SwarmError):
            self.cmd("report", key, "--current", "before reading", "--next", "start", actor=key)
        content = self.cmd("read", key, "--host-profile", actor=key)
        self.assertEqual(len(content["documents"]), 4)
        self.assertEqual(content["policy"], "dsh-v4-pro")

    def test_dsh_namespace_without_codex_installation(self):
        self.assertEqual(self.cmd("identify")["subject"], dsh_identity("leader")[:16])
        self.assertNotEqual(self.store.owner("demo"), digest("leader"))
        self.assertEqual(self.cmd("doctor"), self.reg)
        self.assertEqual(self.cmd("status")["host"], "dsh")
        self.assertEqual(self.cmd("discover", "irrelevant")[0]["name"], "manual-review")
        self.assertTrue(any(row["name"] == "swarm-it" for row in self.cmd("discover", "swarm-it")))
        self.assertEqual(self.cmd("profile")["policy"], "dsh-v4-pro")
        with self.assertRaises(SwarmError):
            self.cmd("discover", "x", "--search-root", self.root.parent)
        with patch.dict(os.environ, SWARM_IT_HOST="codex"):
            with self.assertRaises(SwarmError):
                self.store.read("demo")
        with self.assertRaises(SwarmError):
            self.cmd("status", actor="")
        with self.assertRaises(SwarmError):
            self.cmd("confirm", self.init["fingerprint"], "--evidence", "fake", actor="unknown")
        with self.assertRaises(SwarmError):
            self.fire("start", "unknown", root_id="stale")
        with self.assertRaises(SwarmError):
            runtime.callback(self.root, dict(session_id="leader", hook_event_name="PreToolUse"))

    def test_no_synthetic_approval_or_readback(self):
        self.confirm()
        self.fire("tool_start", "worker")
        self.fire("tool_end")
        self.assertFalse(self.cmd("preflight")["ok"])
        self.fire("tool_start")
        self.assertEqual(self.cmd("preflight")["not_observed"], ["start", "stop"])
        self.reg["hooks"]["stop"]["ok"] = False
        self.assertFalse(self.cmd("preflight")["ok"])
        self.reg["hooks"]["stop"]["ok"] = True
        self.reg["capacity"] = 2
        self.assertFalse(self.cmd("preflight")["ok"])
        self.reg["capacity"] = 3
        self.reg["persistent"] = None
        self.assertFalse(self.cmd("preflight")["ok"])
        with self.assertRaises(SwarmError):
            self.cmd("persistent", "host", "--evidence", "unsupported claim")
        self.cmd("persistent", "user", "--evidence", "fixture user confirmation")
        self.assertTrue(self.cmd("preflight")["ok"])
        self.reg["persistent"] = False
        self.assertFalse(self.cmd("preflight")["ok"])
        with self.assertRaises(SwarmError):
            self.cmd("persistent", "user", "--evidence", "unsupported override")

    def test_reservations_do_not_replace_host_events(self):
        self.assertTrue(self.fire("tool_start", tool="subagent")["deny"])
        self.ready()
        (order,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.assertTrue(self.fire("tool_start", "child", "subagent_fork")["deny"])
        self.assertFalse(self.fire("tool_start", tool="send_message")["deny"])
        self.reg["persistent"] = False
        self.assertTrue(self.fire("tool_start", tool="subagent")["deny"])
        self.reg["persistent"] = True
        self.assertTrue(self.fire("tool_start", tool="subagent_fork")["deny"])
        self.assertFalse(self.fire("tool_start", tool="subagent")["deny"])
        with self.assertRaises(SwarmError):
            self.cmd("start", order["key"], "no-receipt")
        self.assertTrue(self.fire("tool_start", tool="subagent")["deny"])
        self.fire("start", "child")
        self.cmd(
            "start", order["key"], "child", "--subject", self.cmd("identify", actor="child")["subject"]
        )
        self.assertEqual(
            len(list(runtime.missing_stops(self.store.read("demo"), self.store.receipts("demo")))), 1
        )
        self.fire("stop", "child")
        self.assertFalse(list(runtime.missing_stops(self.store.read("demo"), self.store.receipts("demo"))))
        self.assertEqual({r["event"] for r in self.cmd("receipts")}, set(self.reg["hooks"]))

    def test_interrupt_invalidates_gate_and_worker_reads(self):
        self.ready()
        (order,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.start(order)
        self.fire("interrupt")
        state = self.cmd("status")
        self.assertEqual(state["phase"], "paused")
        self.assertEqual(state["gates"]["persistent"], "unknown")
        self.assertFalse(self.cmd("preflight")["ok"])
        self.assertTrue(self.fire("tool_start", tool="subagent")["deny"])

    def test_four_worker_delivery(self):
        self.ready()
        orders = self.cmd("reserve", "--slots", 3)["dispatch"]
        self.assertEqual(len(orders), 3)
        for order in orders:
            self.start(order)
        for order in orders:
            self.finish(order)
        for order in orders[:2]:
            self.cmd("select", order["key"], "--reason", "fixture decision")
        (final,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.start(final)
        key = final["key"]
        for msg in self.cmd("inbox", actor=key)["messages"]:
            checks = []
            for item in msg["files"]:
                data = (self.home / msg["directory"] / item["path"]).read_bytes()
                checks.extend(["--sha256", digest(data)])
            self.cmd("receipt", msg["id"], "--accept", "fixture verified", *checks, actor=key)
        self.finish(final)
        self.cmd("select", key, "--reason", "verified")
        self.cmd("integrate")
        for req in ("R1", "R2"):
            self.cmd("accept", req, "--evidence", "fixture check")
        self.cmd("deliver", "--evidence", "fixture delivery")
        status = self.cmd("status")
        self.assertEqual(status["phase"], "delivered")
        self.assertEqual(status["participation"]["reviewed"], 4)

    def finish(self, order):
        key = order["key"]
        (Path(order["directory"]) / "a.txt").write_text("fixture " + key, encoding="utf-8")
        self.cmd("read", key, "--delta", actor=key)
        self.cmd(
            "report",
            key,
            "--current",
            "done",
            "--next",
            "submit",
            "--done",
            len(order["checks"]),
            "--file",
            "a.txt",
            actor=key,
        )
        self.cmd("read", key, "--delta", actor=key)
        self.cmd("submit", key, "--file", "a.txt", "--evidence", "fixture", actor=key)
        self.fire("stop", key)
        self.cmd("review", key, "pass", "--evidence", "fixture independent check")

    def test_stale_events_and_duplicate_grants(self):
        self.ready()
        args = dict(tool="subagent", uid=digest("fixture"))
        self.cmd("reserve", "--slots", 2)
        for extra in (dict(run="old"), dict(at=1000), dict(at=time.time_ns() // 1000000 + 5000)):
            self.assertTrue(self.fire("tool_start", **args, **extra)["deny"])
        self.assertFalse(self.fire("tool_start", **args)["deny"])
        self.assertTrue(self.fire("tool_start", **args)["deny"])
        self.assertFalse(self.fire("tool_start", tool="subagent")["deny"])
        self.assertTrue(self.fire("tool_start", tool="subagent")["deny"])

    def test_delayed_first_activation_does_not_pause_draft(self):
        self.fire("start", at=time.time_ns() // 1000000 - 3000, source="activation")
        self.assertEqual(self.cmd("status")["phase"], "draft")
        self.ready()
        self.fire("start", source="activation")
        self.assertEqual(self.cmd("status")["phase"], "paused")

    def test_out_of_order_parallel_launches_keep_latest_timestamp(self):
        self.ready()
        self.cmd("reserve", "--slots", 2)
        earlier = time.time_ns() // 1000000
        self.assertFalse(self.fire("tool_start", tool="subagent", at=earlier + 10)["deny"])
        latest = next(r for r in self.cmd("receipts") if r["event"] == "tool_start")
        self.assertFalse(self.fire("tool_start", tool="subagent", at=earlier)["deny"])
        receipt = next(r for r in self.cmd("receipts") if r["event"] == "tool_start")
        self.assertEqual(receipt["at"], latest["at"])
        self.assertEqual(receipt["count"], latest["count"] + 1)

    def test_early_exit_requires_actual_worker_wakeup(self):
        self.ready()
        (order,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        old = order["key"]
        self.assertFalse(self.fire("tool_start", tool="subagent")["deny"])
        self.fire("start", "worker")
        token = self.cmd("identify", actor="worker")["subject"]
        self.fire("stop", "worker")
        self.cmd("start", old, "W1", "--subject", token)
        with self.assertRaises(SwarmError):
            self.cmd("read", old, actor="worker")
        self.cmd("stop", old, "--reason", "native stop")
        new = self.cmd("retry", old, "--reason", "retry")["key"]
        self.cmd("reserve", "--slots", 3)
        resume = ("start", new, "W1", "--subject", token, "--via-message")
        self.fire("tool_start", tool="send_message")
        with self.assertRaisesRegex(SwarmError, "identify"):
            self.cmd(*resume)
        self.fire("tool_start", "worker")
        self.assertEqual(self.cmd("identify", actor="worker")["subject"], token)
        self.cmd(*resume)
        self.assertEqual(len(self.cmd("read", new, actor="worker")["documents"]), 4)

    def test_dynamic_contacts_disclose_only_authorized_digest(self):
        plan = json.loads(self.plan.read_text(encoding="utf-8-sig"))
        plan["version"] = "V2"
        first = plan["tasks"][0]
        plan["tasks"].append(dict(first, id="P04", variants=[first["variants"].pop()]))
        path = self.root / "peers.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        self.init = self.cmd("revise", path, "--reason", "independent tasks")
        self.ready()
        wave = concise.project("reserve", self.cmd("reserve", "--slots", 3))
        orders = concise.expand_dispatch(wave)
        for order in orders:
            self.assertNotIn("fork_turns", order)
            self.start(order)
        key = orders[0]["key"]
        self.cmd("read", key, "--delta", actor=key)
        peers = self.cmd("--brief", "contacts", actor=key)
        directory = concise.project("contacts", peers)["contacts"]
        self.assertTrue(directory)
        self.assertTrue(all(row["subject"] == dsh_identity(row["key"])[:16] for row in directory))
        board_state = runtime.snapshot(self.store, "demo", online=True)
        self.assertNotIn(dsh_identity(directory[0]["key"])[:16], json.dumps(board_state))

    def test_compaction_requires_reverification(self):
        self.ready()
        self.fire("compact_start")
        self.fire("compact_end")
        self.assertFalse(self.cmd("preflight")["ok"])
        self.fire("restore", source="compact")
        self.assertFalse(self.cmd("preflight")["ok"])
        self.cmd("persistent", "host", "--evidence", "resumed")
        self.fire("tool_start")
        self.fire("tool_end")
        self.assertTrue(self.cmd("preflight")["ok"])

    def test_metered_tool_guard(self):
        with self.store.edit("demo", owner=dsh_identity("leader")) as (s, db, *_):
            s["plan"]["budget"] = {"limit": 10, "evaluator": "meter.py"}
        denied = self.fire("tool_start", tool="pwsh", tool_input={"command": "python meter.py"})
        self.assertTrue(denied["deny"])
        self.assertFalse(
            self.fire("tool_start", tool="pwsh", tool_input={"command": "python task.py"})["deny"]
        )

    def test_native_compaction_can_recover_without_a_synthetic_restore(self):
        self.ready()
        self.fire("compact_start")
        self.fire("compact_end")
        self.fire("tool_start")
        self.assertTrue(self.store.read("demo").get("awaiting_readback"))
        self.fire("tool_end")
        state = self.store.read("demo")
        self.assertFalse(state.get("awaiting_readback"))
        self.assertEqual(state["phase"], "paused")
        self.assertNotIn("restore", {r["event"] for r in self.store.receipts("demo")})
        self.assertFalse(self.cmd("preflight")["ok"])
        self.cmd("persistent", "host", "--evidence", "verified after compression")
        self.cmd("resume", "--evidence", "verified all four projections")
        self.assertEqual(self.cmd("status")["phase"], "active")
        self.fire("compact_end")
        self.fire("tool_start")
        self.fire("tool_end")
        self.assertTrue(self.store.read("demo").get("compact_error"))

    def test_observed_usage_only(self):
        with self.assertRaises(SwarmError):
            self.cmd("usage")
        self.usage = {
            "usage": [
                dict(agent=dsh_identity("leader")[:16], role="lead", cached=1, input=2, output=3, total=6)
            ]
        }
        self.assertEqual(self.cmd("usage")["main"]["total"], 6)
