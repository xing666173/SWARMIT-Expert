"""An interrupted, unbound worker cannot consume a later slot by repeating a callback."""

import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_review_runtime
import test_runtime
from swarm_it import common


class LaunchReplay(unittest.TestCase):
    def test_abandoned_identity_cannot_be_registered_as_a_new_thread(self):
        test_review_runtime.Clock.seconds = 0
        self.enterContext(patch.object(common, "datetime", test_review_runtime.Clock))
        flow = test_runtime.Workflow()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.ready()
        cmd = flow.run_cmd

        def launch(worker):
            (order,) = cmd("reserve", "--slots", 1)["dispatch"]
            reply = flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
            self.assertNotIn("permissionDecision", reply["hookSpecificOutput"])
            flow.fire("SubagentStart", child=worker)
            return order["key"]

        first = launch("abandoned")
        cmd("stop", first, "--reason", "verified interruption before identification")
        cmd("retry", first, "--reason", "new worker")
        second = launch("abandoned")
        before = flow.store.read("alpha")
        token = cmd("identify", as_child="abandoned")["subject"]
        with self.assertRaises(common.SwarmError):
            cmd("start", second, "/root/abandoned", "--subject", token)
        self.assertEqual(flow.store.read("alpha"), before)
        flow.fire("SubagentStart", child="new")
        fresh = cmd("identify", as_child="new")["subject"]
        cmd("start", second, "/root/new", "--subject", fresh)
        rows = {row["key"]: row for row in flow.store.read("alpha")["rows"]}
        self.assertEqual(rows[first]["launch_seen"], token)
        self.assertEqual(rows[second]["launch_seen"], fresh)
        self.assertEqual(rows[second]["agent"], "/root/new")


if __name__ == "__main__":
    unittest.main()
