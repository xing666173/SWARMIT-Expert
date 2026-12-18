"""Seeded model tests with in-memory artifacts, plus real competing SQLite writers.

No Codex calls, runtime gate changes or credentials are needed.
"""

import copy
import multiprocessing
import os
import random
import tempfile
import unittest
from collections import Counter
from unittest.mock import patch

import bootstrap  # noqa: F401
from swarm_it import model, quality, records, store
from swarm_it.common import digest

RUN = "schedule"
OWNER = store.principal("synthetic-scheduler")
OCCUPIED = {"reserved", "running", "blocked", "correcting", "paused"}


def graph(seed, size=24):
    """Four independent roots, a required join and chain, then randomized edges."""
    rng = random.Random(seed)
    tasks, ancestors = [], {}
    for i in range(size):
        tid = f"P{i:02}"
        if i < 4:
            deps = []
        elif i < 6:
            deps = [["P00", "P01"], ["P04", "P02"]][i - 4]
        else:
            deps = rng.sample(list(ancestors), rng.randint(1, 4))
        ancestors[tid] = set(deps).union(*(ancestors[dep] for dep in deps))
        width = 3 if i < 4 else rng.randint(1, 4)
        tasks.append(
            {
                "id": tid,
                "title": tid,
                "depends": deps,
                "requirements": ["R1"],
                "acceptance": "match",
                "variants": [
                    {"id": name, "checks": ["done"], "tool": "fixture", "reason": "independent solution"}
                    for name in "ABCD"[:width]
                ],
            }
        )
    rng.shuffle(tasks)  # The plan order need not be topological.
    return tasks, {"P00"} | {name for name, parents in ancestors.items() if "P00" in parents}


def active(tasks, capacity):
    plan = {
        "version": "V1",
        "goal": "schedule the DAG",
        "planner": "test",
        "clarifications": ["fixed seed"],
        "requirements": [{"id": "R1", "text": "complete the graph", "acceptance": "each node selected"}],
        "tasks": tasks,
    }
    state = model.initial(RUN, plan, capacity)
    model.confirm(state, records.plan_hash(plan), "unit fixture")
    return state


def artifact(row):
    return [{"path": "result.txt", "sha256": digest(row["key"])}]


def contend(root, barrier, output):
    """Each independent interpreter opens its own connection after meeting the barrier."""
    db = store.Store(root)
    barrier.wait(timeout=15)
    with db.edit(RUN, owner=OWNER) as (state, *_):
        seq = state["seq"]
        granted = [r["key"] for r in model.reserve(state, 1)]
    output.put((os.getpid(), seq, granted))


class SchedulingTests(unittest.TestCase):
    def test_refill_covers_third_task_before_second_variant(self):
        tasks, _ = graph(0, size=3)
        first, second, third = tasks
        state = active(tasks, 2)
        one, two = model.reserve(state, 2)
        self.assertEqual([one["task"], two["task"]], [first["id"], second["id"]])
        for row in (one, two):
            model.start(state, row["key"], row["key"])
        model.report(state, one["key"], "done", "submit", done=1)
        model.submit(state, one["key"], artifact(one), "fixture")
        model.review(state, one["key"], True, "checked")
        (next_row,) = model.reserve(state, 1)
        self.assertEqual(next_row["task"], third["id"])

    def checked_reserve(self, s, slots, exclude):
        """Independently count occupied slots and rank eligible tasks after each grant."""
        current = [r for r in s["rows"] if r["status"] != "superseded"]
        live = Counter(r["task"] for r in current if r["status"] in OCCUPIED)
        tried = Counter(r["task"] for r in current if r["status"] != "pending")
        order = {task["id"]: i for i, task in enumerate(s["plan"]["tasks"])}
        eligible = {
            r["key"]: r["task"]
            for r in current
            if r["status"] == "pending"
            and r["key"] not in exclude
            and set(r["depends"]) <= s["selected"].keys()
        }
        expected = min(slots, len(eligible), max(0, s["capacity"] - live.total()))
        ready, waiting = model.available(s, slots, exclude=exclude)
        self.assertCountEqual([r["key"] for r in ready + waiting], list(eligible))
        granted = model.reserve(s, slots, exclude=exclude)
        self.assertEqual(granted, ready)
        self.assertEqual(len(granted), expected)
        for row in granted:
            tid = min(eligible.values(), key=lambda t: (live[t], tried[t], order[t]))
            self.assertEqual(eligible.pop(row["key"]), tid)
            self.assertEqual(row["inputs"], {k: s["selected"][k] for k in row["depends"]})
            self.assertEqual(row["status"], "reserved")
            tried[tid] += 1
            live[tid] += 1
            model.start(s, row["key"], row["key"], digest(row["key"]))
        return granted

    def drain(self, s, rng, *, retry):
        initial = sum(r["status"] == "pending" for r in s["rows"])
        # Complete one worker per step. The retry adds exactly one step.
        for tick in range(initial + int(retry)):
            s["capacity"] = (2, 2, 6, 1, 8)[tick] if tick < 5 else rng.randint(1, 8)
            slots = 8 if tick < 5 else rng.randint(1, 8)
            candidates = [
                r["key"]
                for r in s["rows"]
                if r["status"] == "pending" and set(r["depends"]) <= s["selected"].keys()
            ]
            exclude = (
                {rng.choice(candidates)} if tick > 4 and len(candidates) > 1 and tick % 3 == 0 else set()
            )
            granted = self.checked_reserve(s, slots, exclude)
            if retry and tick == 2:
                model.report(s, granted[0]["key"], "waiting", "check", blocker="fixture")
                model.correct(s, granted[1]["key"], "check again")
            live = [r for r in s["rows"] if r["status"] in OCCUPIED]
            if retry and tick == 3:
                self.assertGreater(len(live), s["capacity"])
                self.assertFalse(granted)  # Existing workers drain without replacement.
            if retry and tick == 4:
                self.assertTrue(granted)  # A capacity increase immediately admits new work.
            self.assertTrue(live, f"deadlock at step {tick} with {len(s['selected'])} nodes covered")
            row = rng.choice(live)
            key = row["key"]
            model.report(s, key, "done", "submit", done=1, ack="checked" if row["corrections"] else None)
            model.submit(s, key, artifact(row), "fixture")
            failed = retry and tick == 3
            model.review(s, key, not failed, "fixture result")
            if failed:
                replacement = quality.retry(s, key, "isolated retry")
                self.assertEqual(replacement["replaces"], key)
                self.assertEqual(replacement["round"], row["round"] + 1)
                self.assertEqual(row["status"], "superseded")
            else:
                pool = model.current(s, row["task"])
                if all(r["status"] == "passed" for r in pool):
                    quality.select(s, None, rng.choice(pool)["key"], "fixture winner")
        quality.verify_selected(s, None)
        for field in ("key", "directory"):
            self.assertEqual(len({r[field] for r in s["rows"]}), len(s["rows"]))
        self.assertFalse(any(r["status"] in OCCUPIED for r in s["rows"]))

    def test_seeded_random_dags_capacity_retry_and_partial_rework(self):
        def verify_memory(_home, row):
            self.assertEqual(row["artifacts"], artifact(row))

        # Exercise real dependency traversal and selection. Only disk proofs are simulated.
        with patch.object(quality, "verify_row", verify_memory):
            for seed in range(12):
                with self.subTest(seed=seed):
                    tasks, affected = graph(seed)
                    s = active(tasks, 2)
                    rng = random.Random(100 + seed)
                    self.drain(s, rng, retry=True)
                    previous = dict(s["selected"])
                    unaffected = copy.deepcopy([r for r in s["rows"] if r["task"] not in affected])
                    self.assertTrue({"P00", "P04", "P05"} <= affected < previous.keys())
                    quality.rework(s, "P00", "retest impacted paths")
                    self.assertEqual(s["selected"].keys(), previous.keys() - affected)
                    for tid in sorted(affected):
                        (new,) = model.current(s, tid)
                        self.assertEqual(new["replaces"], previous[tid])
                        self.assertEqual(new["status"], "pending")
                        self.assertEqual(model.lookup(s, previous[tid])["status"], "superseded")
                    self.drain(s, rng, retry=False)
                    self.assertEqual(
                        {tid for tid, key in previous.items() if s["selected"][tid] != key}, affected
                    )
                    self.assertEqual([r for r in s["rows"] if r["task"] not in affected], unaffected)

    def test_process_contention_cannot_double_reserve_or_exceed_capacity(self):
        count, capacity = 7, 3
        tasks, _ = graph(17, size=4)
        ctx = multiprocessing.get_context("spawn")
        gate, output = ctx.Barrier(count + 1), ctx.Queue()
        with tempfile.TemporaryDirectory(prefix="swarm-reserve-") as root:
            db = store.Store(root)
            db.create(active(tasks, capacity), OWNER)
            workers = []
            try:
                for _ in range(count):
                    child = ctx.Process(target=contend, args=(root, gate, output))
                    child.start()
                    workers.append(child)
                gate.wait(timeout=15)
                replies = [output.get(timeout=15) for _ in workers]
                for child in workers:
                    child.join(timeout=5)
                    self.assertEqual(child.exitcode, 0)
            finally:
                for child in workers:
                    if child.is_alive():
                        child.terminate()
                        child.join(timeout=5)
                    child.close()
                output.close()
                output.join_thread()
            self.assertEqual(len({pid for pid, _, _ in replies}), count)
            self.assertTrue(all(len(keys) <= 1 for _, _, keys in replies))
            granted = [key for _, _, keys in replies for key in keys]
            self.assertEqual(len(granted), capacity)
            self.assertEqual(len(set(granted)), capacity)
            self.assertCountEqual([seq for _, seq, keys in replies if keys], range(1, capacity + 1))
            self.assertTrue(all(seq == capacity + 1 for _, seq, keys in replies if not keys))
            state = db.read(RUN, require_clean=True)
            self.assertEqual(state["seq"], capacity + 1)
            selected = [r for r in state["rows"] if r["status"] == "reserved"]
            self.assertCountEqual([r["key"] for r in selected], granted)
            self.assertEqual([r["task"] for r in selected], [t["id"] for t in tasks[:capacity]])
            self.assertCountEqual([e["key"] for e in state["events"] if e["kind"] == "reserve"], granted)
            self.assertEqual(set(db.verify(state)), set(records.NAMES))


if __name__ == "__main__":
    unittest.main()
