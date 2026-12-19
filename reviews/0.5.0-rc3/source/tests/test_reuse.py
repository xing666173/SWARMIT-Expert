"""Synthetic V2/V3 events, with SQLite/HTTP integration and in-memory interleavings."""

import copy
import itertools
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_runtime
import test_scheduling
from swarm_it import model, runtime
from swarm_it.common import SwarmError, now
from swarm_it.store import principal


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire
        self.flow.ready()
        (first,) = self.flow.dispatch()
        self.flow.finish(first)
        self.worker = first["key"]
        self.orders = {r["key"]: r for r in self.cmd("reserve", "--slots", 2)["dispatch"]}
        # Native callbacks provisionally use plan order, which may differ from grant order.
        self.reuse, self.new = [r["key"] for r in self.rows().values() if r["status"] == "reserved"]

    def rows(self):
        return {r["key"]: r for r in self.flow.store.read("alpha")["rows"]}

    def start(self, key, worker):
        token = self.cmd("identify", as_child=worker)["subject"]
        self.cmd("start", key, "/root/" + worker, "--subject", token)

    def pre(self, name):
        result = self.fire("PreToolUse", tool_name="collaboration" + name)
        self.assertNotIn("permissionDecision", result["hookSpecificOutput"])
        return self.flow.store.read("alpha")["seq"]

    def no_extra_spawn(self):
        result = self.fire("PreToolUse", tool_name="collaborationspawn_agent")
        self.assertEqual(result["hookSpecificOutput"].get("permissionDecision"), "deny")

    def mixed(self, *, late=False, new_first=False):
        self.pre("send_message")  # V3 can wake an idle worker. Messages never grant spawn permits.
        self.assertFalse(any(self.rows()[k].get("permitted") for k in self.orders))
        spawn_seq = self.pre("spawn_agent")
        if not late:
            self.fire("SubagentStart", child=self.new)
        if new_first:
            self.start(self.new, self.new)
        self.start(self.reuse, self.worker)
        if late:
            self.no_extra_spawn()
            self.fire("SubagentStart", child=self.new)
        if not new_first:
            self.start(self.new, self.new)
        self.no_extra_spawn()
        rows = self.rows()
        self.assertFalse(rows[self.reuse].get("permitted"))
        self.assertFalse(rows[self.reuse].get("launch_seen"))
        self.assertEqual(rows[self.new]["dispatch_seq"], spawn_seq)
        self.assertEqual(rows[self.new]["launch_seen"], rows[self.new]["subject"][:16])
        self.flow.finish(self.orders[self.new])
        order = self.orders[self.reuse]
        (Path(order["directory"]) / "note.txt").write_bytes(b"fixture")
        self.cmd(
            "report",
            self.reuse,
            "--current",
            "done",
            "--next",
            "submit",
            "--done",
            len(order["checks"]),
            as_child=self.worker,
        )
        self.cmd("submit", self.reuse, "--file", "note.txt", "--evidence", "check", as_child=self.worker)
        self.cmd("review", self.reuse, "pass", "--evidence", "verified")

        def missing():
            db = self.flow.store
            return [r["key"] for r in runtime.missing_stops(db.read("alpha"), db.receipts("alpha"))]

        self.assertEqual(missing(), [self.reuse])
        self.fire("SubagentStop", child=self.worker)
        self.assertEqual(missing(), [])

    def test_reuse_registers_after_new_thread_event(self):
        self.mixed()

    def test_reuse_registers_before_new_thread_event(self):
        self.mixed(late=True)

    def test_new_worker_registers_before_reuse(self):
        self.mixed(new_first=True)

    def test_v2_reverse_registration_keeps_each_dispatch_sequence(self):
        spawn = self.pre("spawn_agent")
        followup = self.pre("followup_task")
        self.fire("SubagentStart", child=self.new)
        self.start(self.reuse, self.worker)
        self.start(self.new, self.new)
        rows = self.rows()
        self.assertEqual(rows[self.reuse]["dispatch_seq"], followup)
        self.assertEqual(rows[self.new]["dispatch_seq"], spawn)
        self.no_extra_spawn()

    def test_no_reuse_when_every_slot_already_issued_for_spawn(self):
        self.pre("spawn_agent")
        self.pre("spawn_agent")
        before = self.rows()
        with self.assertRaises(SwarmError):
            self.start(self.reuse, self.worker)
        self.assertEqual(before, self.rows())
        self.no_extra_spawn()

    def test_followup_permit_cannot_authorize_first_launch(self):
        self.pre("followup_task")
        self.fire("SubagentStart", child=self.new)
        with self.assertRaisesRegex(SwarmError, "PreToolUse"):
            self.start(self.new, self.new)
        self.start(self.reuse, self.worker)
        self.no_extra_spawn()


class MemoryLedger:
    """Synthetic records for a finished worker w and three reserved slots."""

    def __init__(self, seed):
        self.state = copy.deepcopy(seed)
        self.events = [
            dict(event=kind, subject=principal("w"), at=now(), seq=1)
            for kind in ("SubagentStart", "SubagentStop")
        ] + [
            dict(event=kind, subject=principal("root"), at=now(), seq=1)
            for kind in ("PreToolUse", "PostToolUse")
        ]

    @contextmanager
    def edit(self, name, *, owner):
        yield self.state, None, {"subExcel.md": "fixture"}, owner

    def directory(self, name):
        return None  # Only the four independent roots run in this interleaving.

    def log_hook(self, db, state, hashes, kind, actor):
        self.events.append(dict(event=kind, subject=actor, at=now(), seq=state["seq"]))

    def receipts(self, name, db):
        return self.events


class InterleavingTests(unittest.TestCase):
    def test_all_mixed_callback_orderings(self):
        """See docs/research/hooks.md §5. Host, clock ordering, storage and board are simulated."""
        # One reused identity needs a ninth assignment to leave eight distinct workers feasible.
        tasks, _ = test_scheduling.graph(17, size=9)
        for task in tasks:
            task["variants"] = task["variants"][:1]
        seed = test_scheduling.active(tasks, 3)
        seed["gates"].update(
            hooks="verified", inspected_at=now(), persistent="host", persistent_at=now(), board=True
        )
        (old,) = model.reserve(seed, 1)
        model.start(seed, old["key"], "/root/w", principal("w"))
        model.report(seed, old["key"], "done", "submit", done=1)
        model.submit(seed, old["key"], test_scheduling.artifact(old), "fixture")
        model.review(seed, old["key"], True, "checked")
        keys = dict(zip("wab", (r["key"] for r in model.reserve(seed, 3)), strict=True))
        seed["seq"] = 2
        # New workers a,b need pre → start event → bind. Reuse w needs pre → bind.
        # 8! / (3! × 3! × 2!) = 560 valid orders for each delivery mode.
        steps = ("pa", "sa", "ba", "pb", "sb", "bb", "pw", "bw")
        count = 0
        with (
            patch.object(runtime, "principal", lambda key="root": principal(key)),
            patch.object(runtime.board, "live_url", lambda *_: "fixture"),
            patch.object(runtime, "_empty_directory", lambda *_: True),
        ):
            for order in itertools.permutations(steps):
                if order.index("pw") > order.index("bw"):
                    continue
                if any(
                    not order.index("p" + w) < order.index("s" + w) < order.index("b" + w) for w in "ab"
                ):
                    continue
                for action in ("followup_task", "send_message"):
                    with self.subTest(order=order, action=action):
                        ledger = MemoryLedger(seed)
                        state = ledger.state
                        for step, worker in order:
                            if step == "b":
                                runtime.bind_agent(
                                    ledger,
                                    state,
                                    None,
                                    keys[worker],
                                    "/root/" + worker,
                                    principal(worker)[:16],
                                )
                            else:
                                event = {"session_id": "root"}
                                if step == "p":
                                    tool = action if worker == "w" else "spawn_agent"
                                    event.update(
                                        hook_event_name="PreToolUse", tool_name="collaboration" + tool
                                    )
                                else:
                                    event.update(hook_event_name="SubagentStart", agent_id=worker)
                                result = runtime._apply_event(ledger, state["id"], principal("root"), event)
                                self.assertFalse(result["deny"])
                            if (step, worker, action) != ("p", "w", "send_message"):
                                state["seq"] += 1
                        rows = {w: model.lookup(state, key, {"running"}) for w, key in keys.items()}
                        self.assertEqual(len({r["dispatch_seq"] for r in rows.values()}), 3)
                        self.assertFalse(runtime.eligible_slots(state))
                        for w in "ab":
                            self.assertEqual(rows[w]["launch_seen"], principal(w)[:16])
                        expected = "followup" if action == "followup_task" else None
                        self.assertEqual(rows["w"].get("dispatch_kind"), expected)
                        count += 1
        self.assertEqual(count, 1120)
