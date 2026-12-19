"""Synthetic host fixtures. These checks grant no Persistent or other authorization."""

import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import test_usage
from swarm_it import usage
from swarm_it.store import principal

UNKNOWN = dict(model="unknown", effort="unknown", source="unknown")
ASTRA = "gpt-6.3-astra"


def record(kind, **payload):
    return json.dumps(dict(type=kind, payload={"turn_id": "now"} | payload)) + "\n"


def context(model=ASTRA, effort="ultra", **fields):
    return record("turn_context", model=model, effort=effort, **fields)


def expected(model=ASTRA, effort="ultra"):
    return dict(model=model, effort=effort, source="turn_context+token_usage_record")


START = record("event_msg", type="task_started")


class Profile(unittest.TestCase):
    def setUp(self):
        self.host = test_usage.Usage()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()

    def sample(self, model=ASTRA, **fields):
        params = dict(thread_id=self.host.root, session_id=self.host.root, turn_id="now", model=model)
        return record(
            "token_usage_record", **(params | dict(response_id="r", usage=test_usage.counts()) | fields)
        )

    def read(self, content):
        self.host.master_log.write_bytes(content.encode())
        return usage.profile(self.host.owner, self.host.home)

    def test_supported_names_and_efforts_are_exact_and_do_not_set_gates(self):
        fake = record("response_item", text="persistent", model="gpt-6.2-astra")
        for model, effort in (
            ("gpt-6.2-astra", "xhigh"),
            ("gpt-6.2-sol", "low"),
            (ASTRA, "ultra"),
            (ASTRA, "persistent"),
        ):
            with self.subTest(model=model, effort=effort):
                content = START + context(model, effort) + fake + self.sample(model)
                self.assertEqual(self.read(content), expected(model, effort))
        for model, effort in (("gpt-6.2", "max"), ("gpt-6.3-astra-preview", "high"), (ASTRA, "other")):
            self.assertEqual(self.read(START + context(model, effort) + self.sample(model)), UNKNOWN)

    def test_no_database_access_without_opt_in_owner_and_host(self):
        host = self.host
        with patch("sqlite3.connect") as connect:
            self.assertEqual(usage.profile(host.owner), UNKNOWN)
            self.assertEqual(usage.profile(host.owner, host.home.parent), UNKNOWN)
            self.assertEqual(usage.profile(principal(host.worker), host.home), UNKNOWN)
            with patch.dict(os.environ, CODEX_SESSION_ID=""):
                self.assertEqual(usage.profile(host.owner, host.home), UNKNOWN)
            connect.assert_not_called()

    def test_child_requires_open_edge_and_only_opens_own_file(self):
        host = self.host
        host.worker_log.write_text(START + context() + self.sample(thread_id=host.worker), encoding="utf8")
        owner = principal(host.worker)
        with patch.dict(os.environ, CODEX_THREAD_ID=host.worker):
            self.assertEqual(usage.profile(owner, host.home), UNKNOWN)
            host.sql("UPDATE thread_spawn_edges SET status='open'")
            with patch.dict(os.environ, CODEX_SESSION_ID=host.worker):
                self.assertEqual(usage.profile(owner, host.home), UNKNOWN)
            original = Path.open
            with (
                patch.object(Path, "open", autospec=True, side_effect=original) as opened,
                patch("sqlite3.connect", wraps=sqlite3.connect) as connect,
            ):
                self.assertEqual(usage.profile(owner, host.home), expected())
                opened.assert_called_once_with(host.worker_log, "rb")
                self.assertIn("mode=ro", connect.call_args.args[0])
            host.sql("UPDATE thread_spawn_edges SET parent_thread_id='unrelated'")
            self.assertEqual(usage.profile(owner, host.home), UNKNOWN)
            host.sql("DELETE FROM thread_spawn_edges")
            self.assertEqual(usage.profile(owner, host.home), UNKNOWN)

    def test_no_fallback_to_inherited_or_previous_turn_and_fresh_response_recovers(self):
        old = START + context("gpt-6.2-sol") + self.sample("gpt-6.2-sol")
        new = record("event_msg", type="task_started", turn_id="new") + context(turn_id="new")
        self.assertEqual(self.read(old + new), UNKNOWN)
        self.assertEqual(self.read(old + new + self.sample()), UNKNOWN)
        self.assertEqual(self.read(old + new + self.sample(turn_id="new")), expected())
        self.assertEqual(self.read(context() + self.sample()), UNKNOWN)
        self.assertEqual(self.read(START + self.sample()), UNKNOWN)

    def test_parent_turn_must_match_and_concurrent_append_discards_the_snapshot(self):
        content = record("event_msg", type="task_started", root_turn_id="one") + context()
        self.assertEqual(self.read(content + self.sample(root_turn_id="two")), UNKNOWN)
        valid = content + self.sample(root_turn_id="one")
        original = usage._turn_profile

        def append_event(*args):
            result = original(*args)
            with self.host.master_log.open("ab") as log:
                log.write(record("event_msg", type="turn_aborted").encode())
            return result

        with patch.object(usage, "_turn_profile", append_event):
            self.assertEqual(self.read(valid), UNKNOWN)
        self.assertEqual(self.read(valid), expected())

    def test_conflict_missing_identity_or_incomplete_response_is_unknown(self):
        prefix = START + context()
        for changes in (
            dict(thread_id=self.host.worker),
            dict(session_id=None),
            dict(turn_id="old"),
            dict(response_id=None),
            dict(model="gpt-6.2-astra"),
            dict(usage=None),
            dict(usage=test_usage.counts(cached=26)),
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.read(prefix + self.sample(**changes)), UNKNOWN)
        valid = prefix + self.sample()
        for suffix in (
            context(),
            context(effort="persistent") + self.sample(),
            context(model="gpt-6.2-sol") + self.sample("gpt-6.2-sol"),
            record("event_msg", type="turn_aborted"),
            record("event_msg", type="task_complete"),
            record("event_msg", type="model_reroute"),
            '{"type":"turn_context"',
            '{"type":"token_usage_record",\n',
        ):
            self.assertEqual(self.read(valid + suffix), UNKNOWN)
        self.assertEqual(self.read(valid), expected())

    def test_large_outputs_bounded_read_and_fresh_turn_recovery(self):
        padding = record("response_item", content="." * (3 * 1024 * 1024))
        large = START + context() + padding + self.sample()
        self.assertEqual(self.read(large), expected())
        with patch.object(usage, "_PROFILE_BYTES", 4096):
            self.assertEqual(self.read(large), UNKNOWN)
            self.assertEqual(self.read(large + START + context() + self.sample()), expected())

    def test_foreign_rollout_or_unreadable_host_is_unknown(self):
        host = self.host
        host.sql("UPDATE threads SET rollout_path=? WHERE id=?", str(host.worker_log), host.root)
        with patch.object(Path, "open") as opened:
            self.assertEqual(usage.profile(host.owner, host.home), UNKNOWN)
            opened.assert_not_called()
        host.db.unlink()
        self.assertEqual(usage.profile(host.owner, host.home), UNKNOWN)
        self.assertFalse(host.db.exists())
