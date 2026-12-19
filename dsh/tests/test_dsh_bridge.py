"""Black-box plugin bridge tests. No model, no live user approvals."""

from contextlib import closing
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import bootstrap
from swarm_it import dsh
from swarm_it.store import dsh_identity


class Bridge(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        template = bootstrap.SCRIPTS.parent / "assets" / "plan.example.json"
        (self.root / "plan.json").write_bytes(template.read_bytes())
        self.db = self.root / ".swarm-it" / "dsh.sqlite3"
        self.owner = dsh_identity("master")

    def invoke(self, action="tool", *, actor="master", **data):
        packet = {
            "cwd": str(self.root),
            "rootId": "master",
            "agentId": actor,
            "sessionId": actor,
            "model": "deepseek-flash",
            "capacity": 8,
            "capabilities": [
                "swarm_it",
                "tools/pre-execute",
                "tools.guard",
                "tools/result",
                "session/event",
                "session/flush",
                "subagent/start",
                "subagent/end",
            ],
            **data,
        }
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                str(bootstrap.SCRIPTS / "dsh_bridge.py"),
                action,
            ],
            cwd=self.root,
            input=json.dumps(packet),
            encoding="utf-8",
            capture_output=True,
            timeout=20,
            check=True,
        )
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout)

    def init(self):
        reply = self.invoke(args=["--run", "demo", "init", "plan.json", "--capacity", "8"])
        self.assertTrue(reply.get("active") and reply.get("ok"), reply)

    def event(self, kind, uid, **kw):
        return dict(at=time.time_ns() // 1000000, kind=kind, id=uid, **kw)

    def test_stream_never_reuses_a_worker_or_crosses_roots(self):
        packets = []
        for root, actor in [
            ("lead", "lead"),
            ("lead", "a"),
            ("lead", "b"),
            ("other", "c"),
            ("lead", "lead"),
        ]:
            data = dict(cwd=str(self.root), rootId=root, agentId=actor, sessionId=actor, args=["identify"])
            packets.append(json.dumps(dict(action="tool", packet=data)))
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(bootstrap.SCRIPTS / "dsh_bridge.py"), "stream"],
            input="\n".join(packets) + "\n",
            cwd=self.root,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=30,
        )
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(rows), 5)
        self.assertFalse(rows[3]["ok"])
        self.assertEqual(
            [r["result"]["subject"] for r in rows if r["ok"]],
            [dsh_identity(a)[:16] for a in ("lead", "a", "b", "lead")],
        )

    def test_probe_read_only_and_unobserved_state(self):
        self.assertIn("--done", self.invoke(args=["report", "--help"])["result"]["help"])
        self.assertIn('["identify"]', self.invoke(args=["identify", "P01-A-1"])["error"])
        self.assertFalse(self.invoke("probe")["active"])
        info = self.invoke(args=["doctor"])["result"]
        self.assertTrue(info["ok"])
        self.assertIsNone(info["persistent"])
        self.assertEqual(info["profile"]["model"], "deepseek-flash")
        self.assertNotIn("master", json.dumps(info))
        self.assertFalse(self.invoke(args=["doctor"], capabilities=[])["ok"])
        self.assertFalse((self.root / ".swarm-it").exists())

    def test_caller_and_command_boundaries(self):
        for args in (
            ["--roo", "..", "identify"],
            ["--root", "..", "doctor"],
            ["hook"],
            ["user-hook"],
            ["board", "serve"],
            ["validate", "../plan.json"],
            ["--run", "big", "init", "plan.json", "--capacity", "9"],
        ):
            with self.subTest(args=args):
                self.assertFalse(self.invoke(args=args)["ok"])
        self.assertFalse(self.invoke(args=["doctor"], sessionId="other")["ok"])
        self.assertFalse(self.invoke(args=["doctor"], cwd=str(self.root.parent))["ok"])
        self.assertFalse(
            self.invoke(args=["--run", "demo", "init", "plan.json", "--capacity", "8"], actor="child")["ok"]
        )
        self.init()
        self.assertFalse(self.invoke(args=["cancel", "--reason", "no"], actor="child")["ok"])
        self.assertFalse(self.invoke(args=["persistent", "host", "--evidence", "no signal"])["ok"])
        self.assertFalse(self.invoke("probe", actor="other", rootId="other")["active"])
        self.assertTrue(self.invoke("probe", actor="child")["active"])

    def test_usage_no_duplicate_no_unknown_cache_and_no_content(self):
        self.init()
        batch = [
            self.event("usage", "u", usage=dict(input=174, cached=100, output=26)),
            self.event("message", "m", peer="child", status="received", body="PRIVATE-DONT-STORE"),
        ]
        for _ in range(2):
            self.assertTrue(self.invoke("event", events=batch)["allow"])
        self.invoke(
            "event", actor="child", events=[self.event("usage", "u", usage=dict(input=10, output=4))]
        )
        current = dsh.snapshot(self.root, self.owner, run="demo")
        self.assertEqual(current["seq"], 3)
        by_role = {r["role"]: r for r in current["usage"]}
        self.assertEqual(by_role["lead"]["total"], 200)
        self.assertEqual(by_role["lead"]["input"], 74)
        self.assertEqual(by_role["worker"]["total"], 14)
        self.assertIsNone(by_role["worker"]["input"])
        self.assertEqual(current["events"][0]["agent"], dsh_identity("child")[:16])
        self.assertEqual(current["events"][0]["target"], self.owner[:16])
        self.assertIsNone(dsh.snapshot(self.root, self.owner, run="next"))
        self.assertIsNone(dsh.snapshot(self.root, dsh_identity("other")))
        self.assertNotIn(b"PRIVATE-DONT-STORE", self.db.read_bytes())
        self.assertNotIn(b"master", self.db.read_bytes())

    def test_real_callbacks_unapproved_spawns_and_replays(self):
        self.init()
        evt = self.event("tool_start", "1", tool="subagent")
        for _ in range(2):
            result = self.invoke("event", events=[evt])
            self.assertFalse(result["allow"], result)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT status FROM native").fetchall(), [("denied",)])
        calls = [
            self.event("tool_start", "a", tool="bash", tool_input={"command": "test-DONT-STORE"}),
            self.event("tool_end", "b", tool="bash", status="ok"),
        ]
        self.assertTrue(self.invoke("event", events=calls)["allow"])
        self.assertFalse(self.invoke("event", events=calls)["allow"])
        self.assertNotIn(b"test-DONT-STORE", self.db.read_bytes())
        self.assertEqual(len(self.invoke(args=["receipts"])["result"]), 2)
