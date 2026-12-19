"""Real SQLite, filesystem and process tests. No host, credentials or Codex threads.

python tests/test_store.py --evidence .lab/new-store.json
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import bootstrap
from swarm_it import model, records, store
from swarm_it.common import SwarmError, now

RUN = "store-test"
OWNER = store.principal("synthetic-owner")
OTHER = store.principal("different-owner")
WRITERS, READERS, WRITES, READS = 4, 2, 8, 16
OBSERVED = {}


def state():
    plan = {
        "version": "V1",
        "goal": "four-file sync",
        "planner": "independent test",
        "clarifications": ["keep existing record"],
        "requirements": [{"id": "R1", "text": "café | title", "acceptance": "verify files"}],
        "tasks": [
            {
                "id": "T",
                "title": "check records",
                "depends": [],
                "requirements": ["R1"],
                "acceptance": "checksums match",
                "variants": [{"id": "A", "tool": "local", "reason": "isolated system test", "checks": []}],
            }
        ],
    }
    return model.initial(RUN, plan, WRITERS)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def expected(s):
    return {name: sha(data.encode("utf8")) for name, data in records.project(s).items()}


def wait_for(condition, seconds=20):
    limit = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= limit:
            raise TimeoutError("process synchronization timed out")
        time.sleep(0.01)


def child(root, role):
    """The crash is deliberately confined to the disposable child interpreter."""
    db = store.Store(root)
    if role == "crash":
        publish = store.atomic
        written = 0

        def interrupt(path, value, **options):
            nonlocal written
            publish(path, value, **options)
            if path.parent == db.directory(RUN) and path.name in records.NAMES:
                written += 1
                if written == 2:
                    os._exit(73)

        store.atomic = interrupt
        with db.edit(RUN, owner=OWNER) as (s, *_):
            model.event(s, "report", "committed-before-crash")
        raise RuntimeError("expected the second file write to terminate this process")

    root = Path(root)
    (root / ("ready-" + role)).touch()
    wait_for((root / "go").exists)
    if role.startswith("w"):
        for iteration in range(WRITES):
            with db.edit(RUN, owner=OWNER) as (s, *_):
                model.event(s, "report", f"{role}-{iteration}")
            if iteration == 0:
                (root / ("first-" + role)).touch()
                wait_for(lambda: len(list(root.glob("seen-r*"))) == READERS)
            time.sleep(0.003)
    else:
        # Force readers to sample at least one intermediate generation.
        wait_for(lambda: any(root.glob("first-w*")))
        seqs = []
        for iteration in range(READS):
            s, checksums = db.checked(RUN)
            if checksums != expected(s):
                raise RuntimeError("mixed projection generations")
            seqs.append(s["seq"])
            if iteration == 0:
                (root / ("seen-" + role)).touch()
            time.sleep(0.008)
        print(json.dumps(seqs))


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="swarm-store-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = store.Store(self.root)
        self.db.create(state(), OWNER)
        self.home = self.db.directory(RUN)

    def process(self, role):
        # -I isolates site configuration. The child imports only this test and its bootstrap.
        entry = (
            "import sys; sys.path.insert(0,sys.argv[1]); from test_store import child; child(*sys.argv[2:])"
        )
        proc = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                "-c",
                entry,
                str(Path(__file__).resolve().parent),
                str(self.root),
                role,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        def cleanup():
            if proc.poll() is None:
                proc.terminate()
            proc.communicate(timeout=5)

        self.addCleanup(cleanup)
        return proc

    def projections(self):
        return {f: (self.home / f).read_bytes() for f in records.NAMES}

    def consistent(self):
        s, stored = self.db.checked(RUN)
        self.assertEqual(set(stored), set(records.NAMES))
        self.assertEqual(stored, expected(s))
        self.assertEqual(stored, {k: sha(v) for k, v in self.projections().items()})
        return s

    def crash(self):
        prior = self.projections()
        proc = self.process("crash")
        _, errors = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 73, errors)
        with self.db.connect() as conn:
            (dirty,) = conn.execute("SELECT dirty FROM runs WHERE name=?", (RUN,)).fetchone()
        self.assertEqual(dirty, 1)
        self.assertEqual(self.db.read(RUN)["seq"], 2)
        written = [k for k, data in self.projections().items() if data != prior[k]]
        self.assertEqual(len(written), 2)
        OBSERVED["crash"] = dict(exit_code=proc.returncode, dirty=dirty, replaced=written, total=len(prior))

    def test_concurrent_checked_processes(self):
        jobs = [f"w{i}" for i in range(WRITERS)] + [f"r{i}" for i in range(READERS)]
        procs = {role: self.process(role) for role in jobs}
        wait_for(lambda: len(list(self.root.glob("ready-*"))) == len(jobs))
        (self.root / "go").touch()
        reads = {}
        for role, proc in procs.items():
            output, errors = proc.communicate(timeout=40)
            self.assertEqual(proc.returncode, 0, f"{role} / {errors}")
            if role.startswith("r"):
                seqs = reads[role] = json.loads(output)
                self.assertEqual(len(seqs), READS)
                self.assertEqual(seqs, sorted(seqs))
                self.assertGreater(seqs[0], 1)
                self.assertLess(seqs[0], WRITERS * WRITES + 1)
        final = self.consistent()
        reports = [e["message"] for e in final["events"] if e["kind"] == "report"]
        self.assertCountEqual(reports, [f"w{i}-{j}" for i in range(WRITERS) for j in range(WRITES)])
        self.assertEqual(final["seq"], len(reports) + 1)
        OBSERVED["concurrent"] = dict(
            writers=WRITERS,
            writes_per_writer=WRITES,
            readers=READERS,
            checked_sequences=reads,
            unique_reports=len(set(reports)),
            final_seq=final["seq"],
            projection_count=len(records.NAMES),
        )

    def test_exit_mid_projection_recovers_exact_committed_state(self):
        self.crash()
        committed = self.db.read(RUN)
        restored = self.consistent()
        self.assertEqual(restored, committed)
        self.assertEqual(restored["events"][-1]["message"], "committed-before-crash")
        self.assertEqual(self.consistent(), restored)
        with self.db.connect() as conn:
            (dirty,) = conn.execute("SELECT dirty FROM runs WHERE name=?", (RUN,)).fetchone()
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(dirty, 0)
        OBSERVED["recovery"] = dict(dirty=dirty, seq=restored["seq"], sha256=expected(restored))

    def test_dirty_external_edit_is_backed_up_before_replay(self):
        self.crash()
        note = self.home / "progress.md"
        edited = note.read_bytes() + "manual note | important record after interruption\n".encode()
        note.write_bytes(edited)
        with self.assertRaises(SwarmError), self.db.edit(RUN, owner=OTHER):
            self.fail("unbound writer was granted access")
        self.assertEqual(note.read_bytes(), edited)
        self.assertEqual(self.consistent()["seq"], 2)
        copies = [p.read_bytes() for p in self.home.glob("backups/*/progress.md")]
        self.assertIn(edited, copies)
        self.assertNotEqual(note.read_bytes(), edited)
        OBSERVED["orphan_backup"] = dict(input_sha256=sha(edited), matching_backups=copies.count(edited))

    def test_repair_after_each_missing_record_and_all_four(self):
        baseline = self.projections()
        removed = []
        for missing in [(name,) for name in records.NAMES] + [records.NAMES]:
            for name in missing:
                (self.home / name).unlink()
            with self.assertRaises(SwarmError):
                self.db.checked(RUN)
            with self.assertRaises(SwarmError):
                self.db.repair(RUN, OTHER)
            self.db.repair(RUN, OWNER)
            self.assertEqual(self.projections(), baseline)
            self.assertEqual(self.consistent()["seq"], 1)
            removed.append(list(missing))
        OBSERVED["repairs"] = removed

    def test_owner_transfer_restores_projection_and_retains_historical_stop(self):
        with self.db.edit(RUN, owner=OWNER) as (s, conn, hashes, _):
            self.db.log_hook(conn, s, hashes, "PreToolUse", OWNER)
            self.db.log_hook(conn, s, hashes, "SubagentStop", "synthetic-worker")
        (self.home / "subExcel.md").unlink()
        with self.assertRaises(SwarmError), self.db.edit(RUN, owner=OTHER, restore=True):
            self.fail("ordinary restore bypassed owner")
        with self.db.edit(RUN, owner=OTHER, takeover=True, restore=True) as (_, conn, _, bound):
            self.assertEqual(bound, OWNER)
            self.db.bind(conn, RUN, OTHER)
        self.assertEqual(self.db.lookup(OTHER), RUN)
        self.assertIsNone(self.db.lookup(OWNER))
        retained = [r["event"] for r in self.db.receipts(RUN)]
        self.assertEqual(retained, ["SubagentStop"])
        with self.assertRaises(SwarmError), self.db.edit(RUN, owner=OWNER):
            self.fail("previous owner can still edit")
        self.consistent()
        OBSERVED["takeover"] = dict(retained=retained, previous_owner_denied=True)

    def test_utf8_pipes_markup_and_multiline_reports(self):
        note = "receipt | Needs verification\nnext line <tag>"
        with self.db.edit(RUN, owner=OWNER) as (s, *_):
            model.event(s, "report", note)
            s["rows"][0]["evidence"].append(note)
        s = self.consistent()
        self.assertEqual(s["events"][-1]["message"], note)
        for name in ("subExcel.md", "progress.md"):
            body = (self.home / name).read_text("utf8")
            self.assertIn(r"receipt \| Needs verification / next line &lt;tag&gt;", body)
        self.assertIn(r"café \| title", (self.home / "task_plan.md").read_text("utf8"))

    def test_exception_rolls_back_database_and_projection(self):
        before = self.consistent()
        with (
            self.assertRaisesRegex(ValueError, "cancel"),
            self.db.edit(RUN, owner=OWNER) as (s, conn, hashes, _),
        ):
            model.event(s, "report", "must never commit")
            self.db.log_hook(conn, s, hashes, "Stop", OWNER)
            raise ValueError("cancel")
        self.assertEqual(self.consistent(), before)
        self.assertFalse(self.db.receipts(RUN))

    def test_hardlinked_projection_and_database_refused(self):
        tested = []
        for target in (self.home / "task_plan.md", self.db.db):
            alias = self.root / "alias"
            os.link(target, alias)
            try:
                before = alias.read_bytes()
                with self.assertRaises(SwarmError):
                    self.db.checked(RUN)
                with self.assertRaises(SwarmError):
                    self.db.repair(RUN, OWNER)
                self.assertEqual(alias.read_bytes(), before)
            finally:
                alias.unlink()
            tested.append(target.name)
        OBSERVED["hard_links_rejected"] = tested
        self.consistent()

    def test_redirected_backup_directory_is_refused(self):
        src = self.root / "original"
        src.mkdir()
        link = self.home / "backups"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(src), str(link))
        else:
            link.symlink_to(src, target_is_directory=True)
        note = self.home / "findings.md"
        note.write_text("user file", encoding="utf8")
        with self.assertRaises(SwarmError):
            self.db.checked(RUN)
        with self.assertRaises(SwarmError):
            self.db.repair(RUN, OWNER)
        self.assertEqual(note.read_text("utf8"), "user file")
        self.assertEqual(list(src.iterdir()), [])
        OBSERVED["directory_redirect_rejected"] = "Windows junction" if os.name == "nt" else "symlink"

    def test_clean_conflict_preserves_manual_bytes_and_recovers(self):
        note = self.home / "findings.md"
        manual = "additional material | preserve line breaks\r\n".encode("utf8")
        note.write_bytes(manual)
        with self.assertRaises(SwarmError), self.db.edit(RUN, owner=OWNER):
            self.fail("ordinary edit overwrote manual changes")
        self.assertEqual(note.read_bytes(), manual)
        backup = Path(self.db.repair(RUN, OWNER))
        self.assertTrue(backup.is_relative_to(self.home / "backups"))
        self.assertEqual((backup / note.name).read_bytes(), manual)
        self.consistent()

    def test_owner_and_run_name_are_unique(self):
        other = state()
        other["id"] = "another"
        with self.assertRaises(SwarmError):
            self.db.create(other, OWNER)
        other["id"] = RUN.upper()
        with self.assertRaises(SwarmError):
            self.db.create(other, OTHER)
        self.assertEqual(self.db.lookup(OWNER), RUN)
        self.assertIsNone(self.db.lookup(OTHER))
        self.assertEqual(self.consistent()["seq"], 1)

    def test_bad_checksum_does_not_replace_projections(self):
        prior = self.projections()
        with self.db.connect() as conn:
            conn.execute("UPDATE runs SET checksum='mismatch' WHERE name=?", (RUN,))
        with self.assertRaises(SwarmError):
            self.db.repair(RUN, OWNER)
        self.assertEqual(self.projections(), prior)


def evidence(path):
    bootstrap.check_output(path)
    started = now()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StoreTests)
    names = [case._testMethodName for case in suite]
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    report = {
        "scope": "Temporary SQLite database, Markdown projections and isolated Python processes. No Codex host.",
        "command": "python tests/test_store.py --evidence <new-json-path>",
        "os": platform.system(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "started_utc": started,
        "finished_utc": now(),
        "tests": names,
        "passed": result.testsRun - len(result.skipped),
        "skipped": {case._testMethodName: reason for case, reason in result.skipped},
        "observed": OBSERVED,
    }
    bootstrap.save_evidence(
        {path: (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")}
    )


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--evidence":
        evidence(Path(sys.argv[2]))
    else:
        unittest.main()
