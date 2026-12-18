"""Synthetic mixed waves exercising batch registration and verified launch failure."""

import test_r2_completion
from swarm_it import common, model, runtime
from swarm_it.store import principal


class FailedLaunch(test_r2_completion.MergeWave):
    def test_older_unbounded_record_cannot_gain_a_later_deadline_on_second_failure(self):
        self.reserve_retry()
        self.grant()
        self.fire("SubagentStart", child=self.merged)
        self.invalidate()
        self.grant()
        self.fire("SubagentStart", child=self.independent)
        # Reconstruct an older record lacking the first failure sequence in memory.
        legacy = self.flow.store.read("alpha")
        row = model.lookup(legacy, self.merged)
        row.pop("invalidated_seq", None)
        model.review(legacy, "P01-B-1", False, "second input failed")
        self.assertNotIn("invalidated_seq", row)
        worker = principal(self.merged)
        independent = model.lookup(legacy, self.independent)
        with self.assertRaisesRegex(common.SwarmError, "stop.*retry"):
            runtime._match_dispatch(legacy, independent, worker, None, self.flow.home)
        self.assertEqual(row["launch_seen"], worker[:16])

    def test_invalidated_merge_not_started_keeps_the_surviving_callback(self):
        self.reserve_retry()
        self.grant()
        self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.invalidate()
        self.cmd("stop", self.merged, "--not-started", "--reason", "editor failed to launch")
        retired = self.row(self.merged)
        self.assertEqual(retired["status"], "superseded")
        self.assertNotIn("launch_seen", retired)
        self.start(self.independent, self.independent)
        self.assertEqual(self.missing(), {self.independent})


class CombinedRegistration(test_r2_completion.MergeWave):
    def test_valid_batch_can_claim_a_callback_held_by_a_waiting_invalidated_merge(self):
        self.reserve_retry()
        granted = {self.grant(), self.grant()}
        for worker in (self.independent, self.merged):
            self.fire("SubagentStart", child=worker)
        self.invalidate()
        self.cmd("retry", "P01-A-1", "--reason", "new draft")
        (extra,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        granted.add(self.grant())
        self.fire("SubagentStart", child=extra["key"])
        self.cmd(
            "start",
            self.independent,
            "/root/" + self.independent,
            "--subject",
            self.token(self.independent),
            "--also",
            extra["key"],
            "/root/" + extra["key"],
            self.token(extra["key"]),
        )
        self.assertEqual(self.missing(), {self.independent, extra["key"]})
        self.assertEqual(self.row(self.merged)["launch_seen"], self.token(self.merged))
        self.assertEqual({self.row(key)["dispatch_seq"] for key in self.missing() | {self.merged}}, granted)
