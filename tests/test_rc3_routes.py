"""Two installed entrypoints, real local processes and synthetic session IDs only."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import bootstrap
from swarm_it import hooks, model, user_routes
from swarm_it.store import Store, principal
from test_user_install import user


class ConcurrentBindingTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "new workspace"
        self.home = base / "home"
        self.root.mkdir()
        self.home.mkdir()
        self.session = "synthetic-shared-session"
        self.owner = principal(self.session)
        self.enterContext(
            patch.dict(
                os.environ,
                CODEX_HOME=str(self.home),
                CODEX_THREAD_ID=self.session,
                CODEX_SESSION_ID=self.session,
            )
        )
        self.python = [sys.executable, "-I", "-B", "-S", "-X", "utf8"]

    def invoke(self, script, *cmd):
        result = subprocess.run(
            [*self.python, script, "--root", ".", "--run", "same", *cmd],
            cwd=self.root,
            capture_output=True,
            timeout=20,
        )
        return result.returncode, json.loads(result.stdout or result.stderr)

    def test_all_claims_hold_the_same_os_lock_even_before_first_run(self):
        script = bootstrap.SCRIPTS / "swarm.py"
        plan = bootstrap.SCRIPTS.parent / "assets/plan.eight.json"
        with user_routes.binding_lock(self.root, self.owner), ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [
                pool.submit(self.invoke, script, "init", plan, "--capacity", "3"),
                pool.submit(self.invoke, script, "intake", "--goal", "fixture"),
                pool.submit(self.invoke, script, "bind", "--evidence", "fixture"),
            ]
            for job in jobs:
                code, data = job.result()
                self.assertEqual(code, 2)
                self.assertIn("binding is in progress", data["error"])
        self.assertFalse(list(self.root.iterdir()))

    def test_abrupt_exit_releases_lock_without_a_recovery_file(self):
        child = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from swarm_it import user_routes, store
with user_routes.binding_lock(Path.cwd(), store.principal()):
    os._exit(19)
"""
        result = subprocess.run([*self.python, "-c", child, bootstrap.SCRIPTS], cwd=self.root, timeout=15)
        self.assertEqual(result.returncode, 19)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(self.invoke(bootstrap.SCRIPTS / "swarm.py", "intake", "--goal", "fixture")[0], 0)

    def test_simultaneous_installed_claims_have_one_winner_and_allow_rebinding(self):
        user.run(self.home, apply=True)
        user.installer.run(self.root, apply=True)
        scripts = (hooks.user_entry(self.home), hooks.entrypoint(self.root))
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.invoke, script, "intake", "--goal", "fixture") for script in scripts]
            outcomes = [job.result() for job in jobs]
        codes = [r[0] for r in outcomes]
        self.assertEqual(sorted(codes), [0, 2], outcomes)
        winner, loser = codes.index(0), codes.index(2)
        self.assertIn("other scope", outcomes[loser][1]["error"])
        self.assertEqual(self.invoke(scripts[winner], "unbind")[0], 0)
        self.assertEqual(self.invoke(scripts[loser], "intake", "--goal", "retry")[0], 0)
        self.assertEqual(self.invoke(scripts[winner], "bind", "--evidence", "fixture")[0], 2)

    def test_legacy_double_claim_blocks_both_routes_but_not_a_different_owner(self):
        # Older entrypoints can commit without acquiring the new lock.
        project, account = Store(self.root), Store(self.root, user=True)
        for store in (project, account):
            store.create(model.intake("same", "legacy"), self.owner)
        self.assertFalse(project.routed(self.owner))
        self.assertFalse(account.routed(self.owner))
        self.assertTrue(project.routed(principal("unrelated")))
        self.assertTrue(project.routed(None))
        self.assertFalse(account.routed(None))
