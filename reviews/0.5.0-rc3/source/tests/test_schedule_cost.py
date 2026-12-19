"""Eight-way scheduling with real files and SQLite, synthetic host and identity receipts."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_runtime
from test_rc3_floor import competing
from swarm_it import batch, codex, model, quality, runtime
from swarm_it.common import SwarmError


class ScheduleCost(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.floor_fixture.stop()
        self.cmd = self.flow.run_cmd
        plan = competing(8)
        candidate = plan["tasks"][0]
        plan["tasks"].insert(0, dict(candidate, id="P01", variants=candidate["variants"][:1]))
        candidate["depends"] = ["P01"]
        path = self.flow.project / "shared.json"
        path.write_text(json.dumps(dict(plan, version="shared")), encoding="utf8")
        self.flow.init = self.cmd("revise", path, "--reason", "eight consumers")
        self.cmd("capacity", 8, "--evidence", "fixture")
        self.flow.ready()
        (source,) = self.flow.dispatch()
        self.flow.finish(source)
        self.cmd("select", source["key"], "--reason", "verified input")
        self.path = Path(source["directory"]) / "a.txt"
        self.original = self.path.read_bytes()

    def reserve(self):
        jobs = self.cmd("reserve", "--slots", 8)["dispatch"]
        self.assertEqual(len(jobs), 8)
        return jobs

    def launch(self, jobs):
        args = ["start"]
        for i, job in enumerate(jobs):
            key = job["key"]
            response = self.flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
            self.assertNotIn("permissionDecision", response["hookSpecificOutput"])
            self.flow.fire("SubagentStart", child=key)
            token = self.cmd("identify", as_child=key)["subject"]
            if i:
                args.extend(["--also", key, "/root/" + key, token])
            else:
                args.extend([key, "/root/" + key, "--subject", token])
        return args

    def test_shared_input_read_once_per_boundary_with_fresh_host_checks(self):
        reads = []
        artifact = quality.artifact

        def read(directory, path):
            if directory / path == self.path:
                reads.append("after" if advise.called else "before")
            return artifact(directory, path)

        with (
            patch.object(quality, "artifact", read),
            patch.object(runtime, "advise", wraps=runtime.advise) as advise,
            patch.object(codex, "inspect", wraps=codex.inspect) as inspect,
        ):
            jobs = self.reserve()
            self.assertEqual(reads, ["before", "before"])  # Eligibility and final dispatch.
            self.assertEqual(inspect.call_count, 1)
            reads.clear()
            args = self.launch(jobs)
            self.assertEqual(reads, ["before"] * 8)  # Separate dispatch events stay independent.
            reads.clear()
            result = self.cmd(*args)
            self.assertEqual(reads, ["before", "after"])  # Binding and committed advice.
            self.assertEqual(inspect.call_count, 2)
        self.assertEqual(result["participation"]["peak"], 8)
        self.assertEqual(result["participation"]["distinct"], 9)

    def test_late_edits_roll_back_reservation_and_registration_then_allow_recovery(self):
        def change_after(fn):
            def interleave(*args, **kwargs):
                result = fn(*args, **kwargs)
                self.path.write_bytes(b"x" * len(self.original))
                return result

            return interleave

        before = self.flow.store.read("alpha")
        with (
            patch.object(model, "reserve", change_after(model.reserve)),
            self.assertRaisesRegex(SwarmError, "产物已变化"),
        ):
            self.reserve()
        self.assertEqual(before, self.flow.store.read("alpha"))
        self.path.write_bytes(self.original)
        jobs = self.reserve()
        args = self.launch(jobs)
        before = self.flow.store.read("alpha")
        with (
            patch.object(batch, "assign", change_after(batch.assign)),
            self.assertRaisesRegex(SwarmError, "产物已变化"),
        ):
            self.cmd(*args)
        self.assertEqual(before, self.flow.store.read("alpha"))
        self.path.write_bytes(self.original)
        self.cmd(*args)
        job = jobs[0]
        key = job["key"]
        self.flow.accept_inputs(job, key)
        (Path(job["directory"]) / "result").write_bytes(b"done")
        total = len(job["checks"])
        self.cmd("report", key, "--current", "done", "--next", "submit", "--done", total, as_child=key)
        self.path.write_bytes(b"x" * len(self.original))
        with self.assertRaisesRegex(SwarmError, "产物已变化"):
            self.cmd("submit", key, "--file", "result", "--evidence", "proof", as_child=key)
        self.path.write_bytes(self.original)
        self.cmd("submit", key, "--file", "result", "--evidence", "proof", as_child=key)

    def test_failed_ancestors_and_invalid_edge_types_are_never_shared_as_valid(self):
        state = self.flow.store.read("alpha")
        source, *consumers = model.current(state)
        source["inputs"] = {"obsolete": "obsolete-A-1"}
        blocked = quality.blocked_inputs(state, self.flow.home)
        self.assertEqual(set(blocked), {row["key"] for row in consumers})
        self.assertTrue(all("上游版本已失效" in reason for reason in blocked.values()))
        source.update(inputs={}, status="passed")
        # A passed source suffices for a merge, but downstream use requires selection.
        consumers[0].update(depends=[], sources=[source["key"]])
        blocked = quality.blocked_inputs(state, self.flow.home)
        self.assertEqual(set(blocked), {row["key"] for row in consumers[1:]})

    def test_duplicate_identity_and_untrusted_hook_after_reserve_block_registration(self):
        args = self.launch(self.reserve())
        before = self.flow.store.read("alpha")
        with self.assertRaisesRegex(SwarmError, "不同的线程标识"):
            self.cmd(*args[:-1], args[args.index("--subject") + 1])
        self.assertEqual(before, self.flow.store.read("alpha"))
        self.flow.registration["hooks"]["SubagentStart"]["ok"] = False
        with self.assertRaisesRegex(SwarmError, "宿主未核实"):
            self.cmd(*args)
        status = self.cmd("status")
        self.assertEqual(status["phase"], "paused")
        self.assertEqual(status["participation"]["distinct"], 1)
