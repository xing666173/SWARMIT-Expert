"""离线基准的真实 CLI、环回评分器和预算测试，不调用模型。"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
CLI = BENCH / "bench.py"
PYTHON = [sys.executable, "-B", "-X", "utf8"]
SPEC = importlib.util.spec_from_file_location("test_score", BENCH / "scoring.py")
score = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(score)

# 独立实现用于验证判分方向，未放入 A/B 模板。
FIX = {
    "buckets.py": """
from datetime import datetime, timezone, timedelta

def day(at):
    return str(datetime.fromisoformat(at).astimezone(timezone(timedelta(hours=8))).date())
""",
    "money.py": """
from decimal import Decimal

def signed_cents(row):
    n = round(Decimal(row["amount"]) * 100)
    return -n if row["kind"] == "refund" else n
""",
    "records.py": """
def current(rows):
    streams = {}
    for row in rows:
        versions = streams.setdefault((row["site"], row["order"]), {})
        if versions.setdefault(row["rev"], row) != row:
            raise ValueError
    return [v[max(v)] for v in streams.values() if v[max(v)]["kind"] != "void"]
""",
    "ledger.py": """
from .money import signed_cents
from .buckets import day
from .records import current

def summarize(rows):
    groups = {}
    for row in current(rows):
        groups.setdefault((day(row["at"]), row["site"]), []).append(signed_cents(row))
    return [dict(day=d, site=s, count=len(v), cents=sum(v)) for (d,s), v in sorted(groups.items())]
""",
}


def invoke(cwd, *args, code=0):
    result = subprocess.run([*PYTHON, *args], cwd=cwd, capture_output=True, timeout=30, encoding="utf8")
    if result.returncode != code:
        raise AssertionError((args, result.returncode, result.stdout, result.stderr))
    return json.loads(result.stdout) if result.stdout else None


class Benchmark(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name, "测试 A&B").resolve()
        self.seed = "731283"
        self.baseline = self.command("prepare", "--seed", self.seed)["baseline"]

    def command(self, cmd, *args, code=0):
        return invoke(ROOT, CLI, cmd, "--out", self.out, *args, code=code)

    def test_reproducible_separate_groups(self):
        self.assertEqual(self.baseline["debug"]["passed"], 2)
        self.assertEqual(self.baseline["debug"]["total"], 20)
        self.assertAlmostEqual(self.baseline["research"]["final"]["rmse"], 39.29973438)
        other = self.out.parent / "copy"
        saved = invoke(ROOT, CLI, "prepare", "--out", other, "--seed", self.seed)
        self.assertEqual(saved["baseline"], self.baseline)
        self.command("prepare", code=1)
        for task in ("debug", "research"):
            a = self.out / task / "A"
            for orig in a.rglob("*"):
                if orig.is_file():
                    for replica in (other, self.out):
                        b = replica / task / "B" / orig.relative_to(a)
                        self.assertEqual(orig.read_bytes(), b.read_bytes())
        table = (self.out / "research/A/test.csv").read_text().splitlines()
        self.assertNotIn("units", table[0])
        self.assertEqual(len(table), 337)
        self.assertIsNone(self.command("report")["groups"]["A"]["debug"])

    def test_refuse_tampered_inputs(self):
        (self.out / "research/B/train.csv").write_bytes(b"changed")
        self.command("serve", "--group", "B", "--seconds", "1", code=2)
        (self.out / "debug/A/public.py").write_bytes(b"changed")
        self.command("grade", "--group", "A", "--reviewed", code=2)
        groups = self.command("report")["groups"]
        self.assertEqual(groups["B"]["input_changes"]["research"], ["train.csv"])
        self.assertEqual(groups["A"]["input_changes"]["debug"], ["public.py"])

    def test_debug_accepted_then_stale(self):
        args = ("grade", "--group", "A")
        self.command(*args, code=2)
        self.assertEqual(self.command(*args, "--reviewed", code=1), self.baseline["debug"])
        debug = self.out / "debug/A"
        invoke(debug, "public.py", code=1)
        for name, source in FIX.items():
            (debug / "solution" / name).write_text(source, encoding="utf8")
        invoke(debug, "public.py")
        result = self.command(*args, "--reviewed")
        self.assertEqual(result["passed"], 20)
        (debug / "solution/ledger.py").write_text("def summarize(rows): return []")
        self.assertTrue(self.command("report")["groups"]["A"]["debug"]["stale"])

    def test_live_local_service_and_client(self):
        work = self.out / "research/A"
        invoke(work, "baseline.py", "train.csv", "test.csv", "base.csv")
        digest = score.digest((work / "base.csv").read_bytes())
        ids = (work / "test.csv").read_text().splitlines()[1:]
        zeros = "id,units\n" + "".join(line.split(",")[0] + ",0\n" for line in ids)
        (work / "zero.csv").write_text(zeros, encoding="utf8")
        command = [*PYTHON, CLI, "serve", "--out", self.out, "--group", "A", "--seconds", "60"]
        with subprocess.Popen(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            encoding="utf8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            try:
                self.assertTrue(json.loads(proc.stdout.readline())["ready"])
                self.assertFalse((self.out / "research/B/judge/endpoint.json").exists())
                invoke(work, "judge/score.py", "base.csv", "bad", "explore", code=1)
                first = invoke(work, "judge/score.py", "base.csv", digest, "explore")
                self.assertEqual(first["id"], 1)
                second = invoke(work, "judge/score.py", "zero.csv", "explore")
                self.assertGreater(second["rmse"], first["rmse"])
                final = invoke(work, "judge/score.py", "base.csv", digest, "final")
                self.assertEqual(final["rmse"], self.baseline["research"]["final"]["rmse"])
                self.assertEqual(proc.wait(timeout=12), 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()
        self.assertFalse((work / "judge/endpoint.json").exists())
        groups = self.command("report")["groups"]
        self.assertEqual(groups["A"]["research"]["trials"], [first, second, final])
        self.assertEqual(groups["A"]["research"]["remaining"], {"explore": 0, "final": 0})
        self.assertEqual(first["sha256"], digest)
        self.assertEqual(final["sha256"], digest)
        self.assertEqual(final["stage"], "final")
        self.assertEqual(final["rows"], 168)
        self.assertTrue((self.out / "_judge/A.sqlite").is_file())
        self.assertFalse((self.out / "_judge/B.sqlite").exists())
        self.assertEqual(groups["B"]["research"]["trials"], [])
        self.assertEqual(groups["B"]["research"]["remaining"], {"explore": 2, "final": 1})


class ResearchBudget(unittest.TestCase):
    truth = [("x", "explore", 7), ("y", "final", 4)]
    best = b"id,units\nx,7\ny,2\n"
    other = b"id,units\nx,8\ny,4\n"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name, "budget.sqlite").resolve()

    def submit(self, body, stage="explore"):
        return score.submit(self.db, self.truth, stage, body)

    def test_bad_values_or_order_fail(self):
        for field in ("NaN", "-1", "Inf", "1_e3", "", "2,4"):
            body = f"id,units\nx,7\ny,{field}\n".encode()
            self.assertIn("error", score.evaluate(body, self.truth, "explore"))
        for body in (b"\xfa", b"id,units\ny,4\nx,5", b"id,units\nx,9", self.best + b"x,1"):
            self.assertIn("error", score.evaluate(body, self.truth, "explore"))

    def test_reserve_and_replay(self):
        first = self.submit(self.best)
        self.assertEqual(first["rmse"], 0)
        with self.assertRaises(ValueError):
            self.submit(self.best)
        with self.assertRaises(ValueError):
            self.submit(self.best, "final")
        second = self.submit(self.other)
        with self.assertRaises(ValueError):
            self.submit(self.other, "final")
        receipt = self.submit(self.best, "final")
        self.assertEqual(receipt["rmse"], 2)
        with self.assertRaises(ValueError):
            self.submit(self.best, "final")
        self.assertEqual(score.history(self.db, self.truth), [first, second, receipt])

    def test_failed_trial_charged(self):
        self.assertIn("error", self.submit(b"bad"))
        self.assertEqual(self.submit(self.other)["id"], 2)
        with self.assertRaises(ValueError):
            self.submit(self.best)
        self.assertEqual(self.submit(self.other, "final")["id"], 3)

    def test_concurrent_limit(self):
        def attempt(n):
            try:
                return self.submit(f"id,units\nx,{n}\ny,3".encode())["id"]
            except ValueError:
                return 0

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(8))), [0] * 6 + [1, 2])
        self.assertEqual(len(score.history(self.db, self.truth)), 2)


if __name__ == "__main__":
    unittest.main()
