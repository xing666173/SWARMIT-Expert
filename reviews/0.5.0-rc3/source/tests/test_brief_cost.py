"""Wire size and round-trip tests with synthetic reservations and real input files."""

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bootstrap  # noqa: F401
import swarm
from test_rc3_exchange_review import task
from test_rc3_floor import competing, plan
from swarm_it import concise, controller, model, quality
from swarm_it.common import digest, dumps
from swarm_it.records import plan_hash


class BriefCost(unittest.TestCase):
    def reserve(self, *, mixed=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "任务记录" / "runs" / "example"
        p = plan() if mixed else competing()
        if not mixed:
            p["tasks"][0]["depends"] = ["API"]
            p["tasks"].insert(0, task("API"))
        state = model.initial("example", p, 8)
        model.confirm(state, plan_hash(p), "fixture")
        if not mixed:
            (upstream,) = model.reserve(state, 1)
            key = upstream["key"]
            folder = home / upstream["directory"]
            folder.mkdir(parents=True)
            (folder / "样本.csv").write_bytes(b"sample")
            model.start(state, key, "/root/source")
            model.submit(state, key, quality.files(folder, ["样本.csv"]), "parsed")
            model.review(state, key, True, "independent check")
            quality.select(state, home, key, "reviewed")
        args = SimpleNamespace(command="reserve", slots=8)
        return controller.edit_action(args, None, home, state, None, None, None)

    def test_eight_orders_save_at_least_half_and_expand_without_replaying_reserve(self):
        full = self.reserve()
        self.assertEqual(len(full["dispatch"]), 8)
        original = copy.deepcopy(full)
        out = io.StringIO()
        with patch.object(controller, "execute", return_value=full) as execute, redirect_stdout(out):
            self.assertEqual(swarm.main(["--brief", "reserve", "--slots", "8"]), 0)
        execute.assert_called_once()
        line = out.getvalue().rstrip("\n")
        self.assertLess(len(line.encode("utf8")), len(dumps(full).encode("utf8")) // 2)
        self.assertEqual(line.count(digest(b"sample")), 1)
        reply = json.loads(line)
        for order in reply["dispatch"]:
            self.assertEqual(
                (order["fork_turns"], order["run"], order["version"]), ("none", "example", "V1")
            )
            self.assertEqual(order["input_keys"], ["API-X-1"])
            self.assertEqual(order["source_keys"], [])
            self.assertEqual(order["requirement_ids"], ["R1", "R2", "R3"])
        expanded = concise.expand_dispatch(reply)
        self.assertEqual(expanded, full["dispatch"])
        self.assertEqual(full, original)
        expanded[0]["inputs"][0]["files"].clear()
        self.assertEqual(expanded[1], original["dispatch"][1])
        self.assertEqual(concise.expand_dispatch(reply), original["dispatch"])

    def test_mixed_requirements_peers_sources_and_retry_do_not_leak_across_orders(self):
        full = self.reserve(mixed=True)
        first = full["dispatch"][0]
        first.update(
            replaces="P01-A-0",
            previous_sources_for_reference_only=["old"],
            sources=[dict(key="merge-A-1", directory="archive", files=[dict(sha256=digest("draft"))])],
        )
        full.update(blocked={"X": "目录冲突"}, backup="backup", state_changed=True)
        reply = concise.project("reserve", full)
        self.assertIn("shared", reply)
        self.assertLess(len(dumps(reply).encode("utf8")), len(dumps(full).encode("utf8")))
        self.assertEqual(reply["dispatch"][0]["source_keys"], ["merge-A-1"])
        self.assertEqual(reply["dispatch"][1]["source_keys"], [])
        self.assertNotIn("old", reply["shared"]["manifests"])
        self.assertEqual(concise.expand_dispatch(json.loads(dumps(reply))), full["dispatch"])
        for key in ("blocked", "backup", "state_changed"):
            self.assertEqual(reply[key], full[key])

    def test_empty_single_and_conflicting_manifests_fall_back_to_originals(self):
        orders = self.reserve()["dispatch"]
        orders[1] = copy.deepcopy(orders[1])
        orders[1]["inputs"][0]["files"][0]["sha256"] = digest("changed")
        for batch in ([], orders[:1], orders):
            with self.subTest(count=len(batch)):
                full = {"dispatch": batch, "blocked": {}}
                expected = copy.deepcopy(full)
                self.assertEqual(concise.project("reserve", full), expected)
                self.assertEqual(concise.expand_dispatch(full), expected["dispatch"])

    def test_incomplete_catalog_cannot_silently_drop_an_input(self):
        reply = concise.project("reserve", self.reserve())
        original = copy.deepcopy(reply)
        reply["shared"]["manifests"].clear()
        with self.assertRaises(ValueError):
            concise.expand_dispatch(reply)
        self.assertEqual(len(concise.expand_dispatch(original)), 8)

    def test_status_keeps_budget_balance_without_trial_history_or_worker_inference(self):
        state = dict(
            plan=dict(version="V1", budget=dict(limit=4, evaluator="meter.py")),
            rows=[],
            trials=[dict(tag="T1", result="done"), dict(tag="T2")],
            evaluator_file=dict(path="meter.py"),
            coordination={},
        )
        brief = concise.project("status", state)
        self.assertEqual(brief["budget"], dict(limit=4, used=2, left=2, pending="T2"))
        self.assertNotIn("trials", brief)
        self.assertNotIn("evaluator_file", brief)
        worker = concise.project("status", dict(plan=state["plan"], rows=[]))
        self.assertNotIn("budget", worker)
        self.assertNotIn("meter.py", dumps(worker))

    def test_status_removes_only_identical_message_routes(self):
        route = dict(id="M1", sender="API-X-1", recipient="main", status="pending")
        message = dict(route, version="V1", text="请核验")
        edge = dict(route, actor="main")
        view = dict(edges=[edge], actions=[dict(id="M1", actor="main", kind="receipt")])
        state = dict(plan=dict(version="V1"), rows=[], messages=[message], coordination=view)
        result = concise.project("status", state)
        self.assertEqual(result["messages"], [message])
        self.assertEqual(result["coordination"], {"actions": view["actions"]})
        watch = concise.project("watch", {"coordination": view})
        self.assertEqual(watch["coordination"]["edges"], [route])
        for change in (dict(affected=["Test"]), dict(status="rejected")):
            view["edges"] = [edge | change]
            result = concise.project("status", state)
            self.assertEqual(result["coordination"]["edges"], [route | change])
