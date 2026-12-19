"""Four distinct native workers at minimum, plus larger waves and recovery."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

import bootstrap
import test_runtime
from swarm_it import model, participation, quality
from swarm_it.common import SwarmError
from swarm_it.records import plan_hash
from swarm_it.store import principal


def plan():
    path = bootstrap.SCRIPTS.parent / "assets" / "plan.eight.json"
    return model.validate(json.loads(path.read_text(encoding="utf8")))


def competing(count=8):
    p = plan()
    task = p["tasks"][2]
    task["requirements"] = [r["id"] for r in p["requirements"]]
    template = task["variants"][0]
    task["variants"] = [dict(template, id=chr(65 + i)) for i in range(count)]
    p["tasks"] = [task]
    return model.validate(p)


class Floor(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.confirm_candidates(8)

    def confirm_candidates(self, count):
        p = competing(count)
        self.s = model.initial("floor", p, 3)
        model.confirm(self.s, plan_hash(p), "fixture")

    def bind(self, rows):
        for row in rows:
            key = row["key"]
            model.start(self.s, key, "/root/" + key, principal(key))
        participation.check_start(self.s)

    def finish(self, rows, passed=True):
        for row in rows:
            key = row["key"]
            folder = self.home / row["directory"]
            folder.mkdir(parents=True)
            (folder / "test.txt").write_text(key, encoding="utf8")
            model.report(self.s, key, "built", "inspect", done=row["total"])
            model.submit(self.s, key, quality.files(folder, ["test.txt"]), "measured")
            row["submitted_by"] = "worker"  # Mirror the CLI attribution in this state-only fixture.
            model.review(self.s, key, passed, "verdict")

    def test_mixed_plan_or_one_task_at_and_above_minimum(self):
        self.assertEqual(participation.MINIMUM, 4)
        participation.check_plan(plan())
        participation.check_plan(competing(4))
        participation.check_plan(competing(7))
        participation.check_plan(competing())
        with self.assertRaisesRegex(SwarmError, "3 个分工.*4 名.*同题独立"):
            participation.check_plan(competing(3))

    def test_historical_contributors_never_prompt_a_relaunch(self):
        legacy = model.initial("archive", competing(3), 3)
        model.confirm(legacy, plan_hash(legacy["plan"]), "historical fixture")
        self.s = legacy
        rows = model.reserve(legacy, 3)
        for row in rows:
            key = row["key"]
            model.start(legacy, key, "/root/" + key, principal(key))
        self.finish(rows)
        self.assertEqual(participation.summary(legacy)["fresh_needed"], 1)
        for phase in ("delivered", "cancelled"):
            legacy["phase"] = phase
            counts = participation.summary(legacy)
            self.assertEqual((counts["reviewed"], counts["fresh_needed"]), (3, 0))
            with self.assertRaisesRegex(SwarmError, "3 名.*4 名"):
                participation.check_result(legacy)

    def test_eight_candidates_in_three_waves_then_choose(self):
        first = model.reserve(self.s, 3)
        self.bind(first)
        self.finish(first)
        second = model.reserve(self.s, 3)
        self.bind(second)
        with self.assertRaisesRegex(SwarmError, "已提交"):
            participation.check_result(self.s)
        self.finish(second)
        third = model.reserve(self.s, 3)
        self.assertEqual(len(third), 2)
        self.bind(third)
        self.finish(third)
        quality.select(self.s, self.home, first[0]["key"], "shortest")
        participation.check_result(self.s)
        info = participation.summary(self.s)
        self.assertEqual((info["distinct"], info["reviewed"], info["peak"]), (8, 8, 3))
        self.assertNotIn(first[0]["subject"], str(info))
        self.assertEqual(sum(r["status"] == "rejected" for r in self.s["rows"]), 7)

    def test_distinct_ids_for_same_task_even_beyond_minimum(self):
        self.confirm_candidates(9)
        first = model.reserve(self.s, 3)
        self.bind(first)
        self.finish(first)
        fourth = model.reserve(self.s, 1)
        self.bind(fourth)
        self.finish(fourth)
        participation.check_result(self.s)
        next_row = model.reserve(self.s, 1)[0]
        model.start(self.s, next_row["key"], "/root/new-name", first[0]["subject"])
        with self.assertRaisesRegex(SwarmError, "同题"):
            participation.check_start(self.s)

    def test_reservations_local_threads_and_main_cannot_fill_slots(self):
        self.confirm_candidates(4)
        rows = model.reserve(self.s, 3)
        self.assertEqual(participation.summary(self.s)["distinct"], 0)
        self.bind(rows)
        self.finish(rows)
        for flag in ({"local": True}, {"agent": "main"}, {"agent": "/root"}, {"subject": None}):
            state = copy.deepcopy(self.s)
            state["rows"][0].update(flag)
            self.assertEqual(participation.summary(state)["distinct"], 2)
            with self.assertRaisesRegex(SwarmError, "剩余分工"):
                participation.check_start(state)

    def test_stopped_worker_must_be_replaced(self):
        self.confirm_candidates(4)
        self.replace_stopped_worker(4, (1,))

    def test_stopped_worker_in_eight_way_plan_still_blocks_selection(self):
        self.replace_stopped_worker(8, (3, 2))

    def replace_stopped_worker(self, count, waves):
        rows = model.reserve(self.s, 3)
        self.bind(rows)
        model.stop(self.s, rows[0]["key"], "interrupted")
        self.finish(rows[1:])
        for size in waves:
            final = model.reserve(self.s, 3)
            self.assertEqual(len(final), size)
            self.bind(final)
            self.finish(final)
        info = participation.summary(self.s)
        self.assertEqual((info["distinct"], info["reviewed"]), (count, count - 1))
        if count == 4:
            self.assertEqual(info["fresh_needed"], 1)
            with self.assertRaisesRegex(SwarmError, "3 名.*4 名"):
                participation.check_result(self.s)
        else:
            self.assertEqual(info["fresh_needed"], 0)
            participation.check_result(self.s)
        with self.assertRaisesRegex(SwarmError, "复验"):
            quality.select(self.s, self.home, rows[1]["key"], "missing a candidate")
        quality.retry(self.s, rows[0]["key"], "new worker")
        last = model.reserve(self.s, 1)
        self.bind(last)
        self.finish(last)
        participation.check_result(self.s)
        self.assertEqual(participation.summary(self.s)["reviewed"], count)
        quality.select(self.s, self.home, rows[1]["key"], "reviewed the replacement")

    def test_rework_counts_reviewed_contributors_but_new_version_starts_over(self):
        for _ in range(3):
            rows = model.reserve(self.s, 3)
            self.bind(rows)
            self.finish(rows)
        model.review(self.s, rows[-1]["key"], False, "failed independent follow-up")
        quality.select(self.s, self.home, rows[0]["key"], "selected original")
        quality.rework(self.s, "P03", "integration failure", self.home)
        replacement = model.reserve(self.s, 1)
        self.assertEqual(len(replacement), 1)
        model.start(self.s, replacement[0]["key"], "/root/returning", rows[0]["subject"])
        participation.check_start(self.s)
        self.finish(replacement)
        participation.check_result(self.s)
        self.assertEqual(participation.summary(self.s)["reviewed"], 8)
        model.revise(self.s, dict(competing(), version="V2"), "new spec")
        self.assertEqual(participation.summary(self.s)["distinct"], 0)
        with self.assertRaises(SwarmError):
            participation.check_result(self.s)

    def test_merge_does_not_double_count_or_block_original_author(self):
        for _ in range(3):
            rows = model.reserve(self.s, 3)
            self.bind(rows)
            self.finish(rows)
        merged = quality.merge(self.s, self.home, [r["key"] for r in rows], "M", "combined", "both")
        model.reserve(self.s, 1)
        model.start(self.s, merged["key"], "/root/merger", rows[0]["subject"])
        participation.check_start(self.s)
        self.finish([merged])
        participation.check_result(self.s)
        self.assertEqual(participation.summary(self.s)["reviewed"], 8)

    def test_replayed_events_and_missing_evidence(self):
        for count in (4, 8):
            for size in (3, 1):
                rows = model.reserve(self.s, size)
                self.bind(rows)
                self.finish(rows)
            replay = copy.deepcopy(self.s)
            replay["events"] *= 2
            self.assertEqual(participation.summary(replay)["reviewed"], count)
            self.check_missing_evidence(replay, count)

    def check_missing_evidence(self, replay, count):
        for field, value in (
            ("review", ""),
            ("artifacts", []),
            ("evidence", []),
            ("submitted_by", "main"),
            ("submitted_by", None),
        ):
            with self.subTest(count=count, field=field, value=value):
                altered = copy.deepcopy(replay)
                altered["rows"][0][field] = value
                altered["rows"][0]["worker_evidence"] = True  # Legacy progress marker.
                self.assertEqual(participation.summary(altered)["reviewed"], count - 1)
                if count == 4:
                    with self.assertRaisesRegex(SwarmError, "3 名.*4 名"):
                        participation.check_result(altered)
                else:
                    participation.check_result(altered)


class CLI(unittest.TestCase):
    def test_worker_cannot_borrow_owner_label(self):
        flow = test_runtime.Workflow()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        flow.floor_fixture.stop()
        path = flow.project / "plan.json"
        path.write_text(json.dumps(dict(competing(), version="V2")), encoding="utf8")
        flow.init = flow.run_cmd("revise", path, "--reason", "eight proposals")
        flow.ready()
        (job,) = flow.run_cmd("reserve", "--slots", 1)["dispatch"]
        flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        flow.fire("SubagentStart", child="person")
        token = flow.run_cmd("identify", as_child="person")["subject"]
        for name in ("main", " /root "):
            with self.assertRaisesRegex(SwarmError, "主代理标识"):
                flow.run_cmd("start", job["key"], name, "--subject", token)
        self.assertEqual(flow.run_cmd("status")["participation"]["distinct"], 0)
        flow.run_cmd("start", job["key"], "/root/person", "--subject", token)
        self.assertEqual(flow.run_cmd("status")["participation"]["distinct"], 1)

    def test_native_registration_fixture_at_unmodified_floor(self):
        flow = test_runtime.Workflow()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        flow.floor_fixture.stop()
        self.assertEqual(participation.MINIMUM, 4)
        flow.ready()
        self.assertEqual(flow.run_cmd("watch")["participation"]["fresh_needed"], 4)
        path = flow.project / "floor.json"
        path.write_text(json.dumps(dict(competing(), version="V2")), encoding="utf8")
        flow.init = flow.run_cmd("revise", path, "--reason", "eight independent proposals")
        flow.ready()
        for wave in (3, 3, 2):
            jobs = flow.dispatch(wave)
            self.assertEqual(len(jobs), wave)
            for job in jobs:
                flow.finish(job)
        status = flow.run_cmd("status")["participation"]
        self.assertEqual((status["distinct"], status["reviewed"], status["peak"]), (8, 8, 3))
        flow.run_cmd("select", jobs[0]["key"], "--reason", "selected")
        self.assertEqual(len(flow.run_cmd("integrate")["artifacts"]), 1)
