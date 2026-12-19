"""Process-boundary checks without logging in, opening a window, or making API calls."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import bootstrap

sys.path.insert(0, str(bootstrap.ROOT / "tools"))
import launch_dsh as launcher
from measure_summary import summarize


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.base = self.root / "private"
        self.work = self.root / "task"
        self.work.mkdir()
        self.args = ["--cli", sys.executable, "--base", str(self.base), "--root", str(self.work)]
        self.inst = launcher.installer
        self.home = self.base / "dsh"

    def install(self, path, work, trials=False):
        self.inst.apply(path, {}, self.inst.build(path, work, 8, trials))

    def test_control_preview_does_not_write_and_no_ambient_key(self):
        launcher.prepare(launcher.options([*self.args, "--plain"]))
        self.assertFalse(self.base.exists())
        with patch.dict(os.environ, DEEPSEEK_API_KEY="unavailable", CODEX_HOME=str(self.root / "other")):
            with patch.object(launcher.subprocess, "run") as run:
                run.return_value.returncode = 0
                self.assertEqual(launcher.main([*self.args, "--plain", "--execute"]), 0)
                cmd = run.call_args.args[0]
                self.assertNotIn("--patch", cmd)
                self.assertIn("127.0.0.1", cmd)
                env = run.call_args.kwargs["env"]
                self.assertNotIn("DEEPSEEK_API_KEY", env)
                self.assertNotIn("CODEX_HOME", env)
                self.assertEqual(Path(env["DSH_HOME"]), self.home)

    def test_integrity_and_cross_project_binding(self):
        self.install(self.home, self.work)
        launcher.prepare(launcher.options(self.args))
        alt = self.root / "other"
        alt.mkdir()
        overlay = self.root / "isolated"
        self.install(overlay, alt, True)
        with self.assertRaises(ValueError):
            launcher.prepare(launcher.options([*self.args, "--plain"]))
        other = [*self.args[:-1], str(alt)]
        with self.assertRaises(ValueError):
            launcher.prepare(launcher.options(other))
        launcher.prepare(launcher.options([*other, "--overlay-home", str(overlay)]))
        (overlay / self.inst.ENTRY).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            launcher.prepare(launcher.options([*other, "--overlay-home", str(overlay)]))

    def test_api_uses_local_store_and_does_not_leak_session_to_args(self):
        self.install(self.home, self.work)

        def simulate(cmd, *, cwd, env):
            self.assertEqual(cwd, self.work)
            patchfile = Path(cmd[cmd.index("--patch") + 1])
            self.assertEqual(
                json.loads(patchfile.read_text("utf-8")), [{"id": "credentials", "disabled": False}]
            )
            self.assertEqual(cmd[-2:], ["--json", "-"])
            return launcher.subprocess.CompletedProcess(cmd, 0)

        with patch.object(launcher.subprocess, "run", simulate):
            self.assertEqual(launcher.main([*self.args, "--profile", "headless", "--execute"]), 0)
        self.assertFalse(list((self.base / "temp").glob("overlay-*")))

    def test_rejects_mixed_projects_and_replayed_measures(self):
        with self.assertRaises(ValueError):
            launcher.prepare(
                launcher.options([*self.args, "--plain", "--measure", str(self.work / "r.jsonl")])
            )
        log = self.root / "result.jsonl"
        rows = [
            dict(type="assistant/message", agent="root", root="root", seq=1, usage={"output": 3}),
            dict(type="assistant/message", agent="child", root="root", seq=1, usage={"output": 5}),
            dict(
                type="summary",
                elapsed_ms=1200,
                peak_active=1,
                send_ok=0,
                send_calls=1,
                assistant_messages=2,
                open_turns=0,
                open_activations=0,
                unresolved_sends=0,
            ),
        ]
        log.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        result = summarize([log])
        self.assertEqual(result["all"]["output"], 8)
        self.assertIsNone(result["all"]["input"])
        self.assertEqual(result["workers"]["output"], 5)
        with self.assertRaises(ValueError):
            summarize([log, log])


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.usage = dict(input=12, cached=10, uncached=2, output=4, total=16)
        self.summary = dict(
            type="summary",
            elapsed_ms=1250,
            assistant_messages=1,
            peak_active=0,
            send_calls=0,
            send_ok=0,
            open_turns=0,
            open_activations=0,
            unresolved_sends=0,
        )

    def log(self, *rows, name="segment"):
        path = self.root / (name + ".jsonl")
        path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        return path

    def message(self, seq, **changes):
        row = dict(type="assistant/message", agent="lead", root="lead", seq=seq, usage=self.usage)
        row.update(changes)
        return row

    def test_multiple_root_turns_use_last_cumulative_summary(self):
        path = self.log(
            self.message(2),
            self.summary,
            self.message(8),
            self.message(2, agent="worker"),
            dict(self.summary, assistant_messages=3, elapsed_ms=3500, peak_active=1, send_calls=1),
        )
        result = summarize([path])
        self.assertEqual(result["segments"], 1)
        self.assertEqual(result["elapsed_ms"], 3500)
        self.assertEqual(result["incomplete_usage_messages"], 0)
        self.assertEqual(result["lead"]["cached"], 20)
        self.assertEqual(result["workers"]["uncached"], 2)
        self.assertEqual(result["all"]["total"], 48)

    def test_incomplete_segment_not_a_missing_token(self):
        for field in ("open_turns", "open_activations", "unresolved_sends"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Incomplete"):
                summarize([self.log(self.message(1), dict(self.summary, **{field: 1}))])
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            summarize([self.log(self.message(1), self.summary, self.message(9))])
        with self.assertRaisesRegex(ValueError, "Inconsistent"):
            summarize([self.log(self.message(1), dict(self.summary, assistant_messages=2))])
        result = summarize([self.log(self.message(1, usage=None), self.summary)])
        self.assertEqual(result["incomplete_usage_messages"], 1)
        self.assertIsNone(result["all"]["total"])
        self.assertEqual(result["elapsed_ms"], 1250)

    def test_resume_checks_entire_range_per_agent(self):
        a = self.log(self.message(2), self.message(8), dict(self.summary, assistant_messages=2))
        b = self.log(self.message(9), self.summary, name="resumed")
        result = summarize([b, a])
        self.assertEqual(result["elapsed_ms"], 2500)
        self.assertEqual(result["all"]["responses"], 3)
        self.assertEqual(result["all"]["cached"], 30)
        overlap = self.log(self.message(6), self.summary, name="overlap")
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            summarize([a, overlap])
        other = self.log(self.message(9, agent="other", root="other"), self.summary, name="other")
        with self.assertRaisesRegex(ValueError, "single root"):
            summarize([a, other])
