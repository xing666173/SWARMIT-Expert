"""Synthetic Codex DB and rollouts only. Never consult an installed host."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import bootstrap  # noqa: F401
from swarm_it import usage
from swarm_it.store import principal


def counts(input_tokens=25, cached=15, output=5):
    return {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached,
        "output_tokens": output,
        "reasoning_output_tokens": 3,
        "total_tokens": input_tokens + output,
    }


def event(thread, response="one", **overrides):
    payload = dict(thread_id=thread, response_id=response, usage=counts())
    return json.dumps(dict(type="token_usage_record", payload=payload | overrides)) + "\n"


class Usage(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(tmp).resolve() / "隔离 # %"
        self.folder = self.home / "sessions" / "2026" / "12" / "18"
        self.folder.mkdir(parents=True)
        self.db = self.home / "state_5.sqlite"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""
                CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, tokens_used INTEGER);
                CREATE TABLE thread_spawn_edges (
                    parent_thread_id TEXT, child_thread_id TEXT PRIMARY KEY, status TEXT
                );
            """)
        self.state = {"plan": {"version": "v2"}, "rows": []}
        self.root, self.worker = str(uuid4()), str(uuid4())
        self.owner = principal(self.root)
        self.enterContext(
            patch.dict(
                os.environ,
                CODEX_THREAD_ID=self.root,
                CODEX_SESSION_ID=self.root,
                CODEX_HOME=str(self.home),
            )
        )
        self.master_log = self.thread(self.root)
        self.worker_log = self.thread(self.worker, self.root)
        self.assign(self.worker)

    def sql(self, query, *args):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(query, args)

    def thread(self, thread, parent=None):
        path = self.folder / f"rollout-2026-12-18T09-15-45-{thread}.jsonl"
        path.write_text(event(thread, session_id=self.root), encoding="utf8")
        self.sql("INSERT INTO threads VALUES (?, ?, 999)", thread, str(path))
        if parent:
            self.sql("INSERT INTO thread_spawn_edges VALUES (?, ?, 'closed')", parent, thread)
        return path

    def assign(self, thread, **changes):
        row = dict(version="v2", agent="/root/member", subject=principal(thread), started_at="t")
        self.state["rows"].append(row | changes)

    def sample(self):
        return usage.observe(self.state, self.owner, self.home)

    def test_off_wrong_home_owner_and_subagent_all_stop_before_database(self):
        with patch("sqlite3.connect") as connect:
            self.assertEqual(usage.observe(self.state, self.owner), {})
            self.assertEqual(usage.observe(self.state, self.owner, self.home.parent), {})
            self.assertEqual(usage.observe(self.state, principal("old"), self.home), {})
            with patch.dict(os.environ, CODEX_THREAD_ID=self.worker):
                self.assertEqual(usage.observe(self.state, principal(self.worker), self.home), {})
            connect.assert_not_called()
        with patch.dict(os.environ, CODEX_THREAD_ID=self.worker, CODEX_SESSION_ID=self.worker):
            self.assertEqual(usage.observe(self.state, principal(self.worker), self.home), {})

    def test_read_only_scope_reuse_and_deduplication(self):
        for parent, changes in (
            (self.root, None),
            (self.root, {"local": True}),
            (self.root, {"version": "v1"}),
            (self.root, {"started_at": None}),
            (self.worker, {}),
            (str(uuid4()), {}),
        ):
            identity = str(uuid4())
            self.thread(identity, parent)
            if changes is not None:
                self.assign(identity, **changes)
        self.assign(self.worker)
        one = event(self.worker)
        self.worker_log.write_text(
            event(self.root)
            + one
            + event(self.worker, "two", usage=counts(40, 20, 10))
            + one
            + '{"type":"event_msg","payload":{"type":"token_count","total_tokens":999}}\n'
            + '{"type":"token_usage_record","payload":',
            encoding="utf8",
        )
        opened = set()
        original = Path.open

        def log_open(path, mode="r", *args, **kwargs):
            opened.add(path)
            self.assertEqual(mode, "rb")
            return original(path, mode, *args, **kwargs)

        with patch.object(Path, "open", log_open), patch("sqlite3.connect", wraps=sqlite3.connect) as db:
            result = self.sample()
        self.assertEqual(opened, {self.master_log, self.worker_log})
        self.assertIn("mode=ro", db.call_args.args[0])
        self.assertTrue(db.call_args.kwargs["uri"])
        self.assertEqual(
            result,
            {
                self.owner: dict(cached=15, input=10, output=5, total=30),
                principal(self.worker): dict(cached=35, input=30, output=15, total=80),
            },
        )
        self.assertEqual(result, self.sample())

    def test_oversized_log_needs_host_cumulative_in_tail(self):
        padding = "x" * 8192 + "\n"
        self.master_log.write_text(padding + event(self.root), encoding="utf8")
        last = event(self.worker, "last", thread_token_usage=counts(4000, 2000, 600))
        replay = event(self.worker, "early", thread_token_usage=counts())
        self.worker_log.write_text(padding + last + last + replay, encoding="utf8")
        with patch.object(usage, "_TAIL_BYTES", 2048):
            self.assertEqual(
                self.sample(),
                {principal(self.worker): dict(cached=2000, input=2000, output=600, total=4600)},
            )

    def test_live_wal_eight_registered_children_then_closed_without_side_effects(self):
        with closing(sqlite3.connect(self.db)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("BEGIN")
            writer.execute("SELECT id FROM threads LIMIT 1").fetchone()
            for _ in range(7):
                identity = str(uuid4())
                self.thread(identity, self.root)
                self.assign(identity)
            self.assertTrue(Path(str(self.db) + "-wal").exists())
            live = self.sample()
            self.assertEqual(len(live), 9)
        files = set(self.home.iterdir())
        self.assertEqual(live, self.sample())
        self.assertEqual(files, set(self.home.iterdir()))
        wal = Path(str(self.db) + "-wal")
        wal.write_bytes(b"partial")
        self.assertEqual(self.sample(), {})
        self.assertFalse(Path(str(self.db) + "-shm").exists())

    def test_unreadable_missing_or_foreign_records_are_unknown_then_recover(self):
        for suspect in (
            event(self.worker, usage=counts(25, 26, 1)),
            event(self.worker, usage=counts(25, -1, 1)),
            event(self.worker, usage=counts(25, True, 1)),
            event(self.worker, usage=counts() | {"total_tokens": 0}),
            event(self.worker, session_id="unrelated"),
            event(self.root),
            "[]\n",
        ):
            self.worker_log.write_text(suspect, encoding="utf8")
            self.assertEqual(set(self.sample()), {self.owner})
        self.worker_log.write_text(event(self.worker).strip(), encoding="utf8")
        self.assertEqual(set(self.sample()), {self.owner, principal(self.worker)})
        self.db.unlink()
        self.assertEqual(self.sample(), {})
        self.assertFalse(self.db.exists())
        self.db.write_bytes(b"broken")
        self.assertEqual(self.sample(), {})

    def test_reject_escape_misnamed_log_and_hard_links_before_read(self):
        outside = self.home / self.worker_log.name
        outside.write_text(event(self.worker), encoding="utf8")
        for path in (
            outside,
            self.master_log,
            self.folder / ".." / self.folder.name / self.worker_log.name,
        ):
            self.sql("UPDATE threads SET rollout_path=? WHERE id=?", str(path), self.worker)
            self.assertEqual(set(self.sample()), {self.owner})
        self.sql("UPDATE threads SET rollout_path=? WHERE id=?", str(self.worker_log), self.worker)
        self.worker_log.unlink()
        self.worker_log.hardlink_to(outside)
        self.assertEqual(set(self.sample()), {self.owner})
        (self.home / "alias").hardlink_to(self.db)
        self.assertEqual(self.sample(), {})
