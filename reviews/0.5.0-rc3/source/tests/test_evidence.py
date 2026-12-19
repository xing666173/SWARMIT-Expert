"""Exercise the read-only verifier against disposable copies of the archived run."""

from contextlib import redirect_stderr, redirect_stdout
import http.client
from io import StringIO
import json
from pathlib import Path
import shutil
from socketserver import BaseServer
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

import bootstrap
from swarm_it import board, runtime

sys.path.insert(0, str(bootstrap.ROOT / "tools"))
import verify_evidence as evidence


class OutputTests(unittest.TestCase):
    def test_later_report_collision_preserves_earlier_images_and_user_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            image, report = out / "plan.png", out / "plan-browser.json"
            report.write_bytes(b"previous run")
            with self.assertRaises(FileExistsError):
                bootstrap.save_evidence({image: b"image", report: b"new report"})
            self.assertFalse(image.exists())
            self.assertEqual(report.read_bytes(), b"previous run")


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in evidence.LOGS:
            shutil.copyfile(evidence.DEFAULT / (name + ".json"), self.root / (name + ".json"))
        self.field = self.root / "field"
        shutil.copytree(evidence.DEFAULT / "field", self.field)

    def mutate(self, name, change, expected):
        path = self.root / (name + ".json")
        raw = path.read_bytes()
        data = json.loads(raw)
        change(data)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        try:
            with self.assertRaisesRegex(evidence.EvidenceError, expected):
                evidence.verify(self.root)
        finally:
            path.write_bytes(raw)

    def test_archived_copy_and_offline_cli(self):
        def contents():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = contents()
        result = evidence.verify(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual((result["work_files"], result["release_files"]), (13, 4))
        self.assertEqual(result["overlap_ms"], 16680)
        self.assertEqual(result["browser_polls"], 386)
        args = [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(Path(evidence.__file__).resolve()),
            "--root",
            str(self.root),
            "--json",
        ]
        output = subprocess.run(args, cwd=self.root, capture_output=True, timeout=15)
        self.assertEqual(output.returncode, 0, output.stderr)
        self.assertEqual(json.loads(output.stdout), result)
        self.assertEqual(before, contents())
        (self.root / "trace-steer.json").unlink()
        output = subprocess.run(args, cwd=self.root, capture_output=True, timeout=15)
        self.assertNotEqual(output.returncode, 0)
        self.assertFalse(json.loads(output.stdout)["ok"])

    def test_view_requires_verified_default_and_exclusive_mode(self):
        with patch.object(evidence, "_view") as viewer, redirect_stderr(StringIO()):
            for other in (["--root", str(self.root)], ["--json"]):
                with self.subTest(other=other), self.assertRaises(SystemExit) as error:
                    evidence.main(["--view", *other])
                self.assertEqual(error.exception.code, 2)
            (self.root / "trace-resume.json").unlink()
            with patch.object(evidence, "DEFAULT", self.root):
                self.assertEqual(evidence.main(["--view"]), 1)
            viewer.assert_not_called()

    def test_view_real_http_only_checked_snapshot_until_interrupt(self):
        raw = (evidence.DEFAULT / "field.json").read_bytes()
        expected = json.loads(raw)
        label = "归档快照 · 2026-12-17 · 历史联测，非当前派工"
        expected["gates"]["issues"].insert(0, label)
        # The legacy archive predates receipt-linked corrections. Preserve uncertainty.
        expected["coordination"] = dict(
            version="V1",
            seq=45,
            edges=[],
            actions=[],
            peers=[],
            counts=dict(peer=0, up=0, down=0, source=0, open=0, corrections=1, stale=0),
            corrections=[
                dict(id="C1", key="P01-B-1", message=None, status="unverified", actor="", action="")
            ],
            competitions=[dict(task="P01", keys=["P01-A-1", "P01-B-1"])],
        )
        output = StringIO()

        def exercise(server):
            self.assertEqual(server.server_address[0], "127.0.0.1")
            match = board.ADDRESS.fullmatch(server.url)
            self.assertIsNotNone(match)
            prefix = match[2]
            self.assertTrue(server.url in output.getvalue(), "缺少本机查看地址")

            def get(path, status, **headers):
                client = http.client.HTTPConnection(*server.server_address, timeout=3)
                try:
                    client.request("GET", path, headers=headers)
                    response = client.getresponse()
                    self.assertEqual(response.status, status)
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    return response.read()
                finally:
                    client.close()

            thread = Thread(target=BaseServer.serve_forever, args=(server, 0.02), daemon=True)
            thread.start()
            try:
                self.assertIn(b"app.js", get(prefix, 200))
                self.assertTrue(get(prefix + "app.js", 200))
                get("/state", 404)
                get(prefix + "field.json", 404)
                get(prefix + "state", 404, Origin="https://example.invalid")
                for _ in range(2):
                    self.assertEqual(json.loads(get(prefix + "state", 200)), expected)
            finally:
                server.shutdown()
                thread.join(timeout=3)
            raise KeyboardInterrupt

        with (
            patch.object(board._LoopbackServer, "serve_forever", exercise),
            patch.object(runtime, "public_state", wraps=runtime.public_state) as project,
            redirect_stdout(output),
        ):
            self.assertEqual(evidence.main(["--view"]), 0)
        project.assert_called_once()
        self.assertTrue(label in output.getvalue(), "缺少归档标记")
        self.assertEqual((evidence.DEFAULT / "field.json").read_bytes(), raw)

    def test_missing_and_modified_artifacts_in_all_groups(self):
        files = [p for p in self.field.rglob("*") if p.is_file()]
        self.assertEqual(len(files), 18)
        for path in files:
            with self.subTest(path=path.relative_to(self.field)):
                raw = path.read_bytes()
                path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
                with self.assertRaisesRegex(evidence.EvidenceError, "SHA-256"):
                    evidence.verify(self.root)
                path.unlink()
                with self.assertRaises(evidence.EvidenceError):
                    evidence.verify(self.root)
                path.write_bytes(raw)

    def test_unlisted_file_and_unsafe_manifest_path(self):
        self.mutate("field", lambda d: d["rows"][0].update(directory="../outside"), "目录")
        self.mutate("field", lambda d: d["integration"]["artifacts"][0].update(path="C:/x"), "清单")
        self.mutate("field", lambda d: d["rows"][0]["artifacts"].pop(), "清单")
        alias = self.root / "outside.txt"
        alias.hardlink_to(self.field / "work/P01-B-1/parse_failure.txt")
        with self.assertRaisesRegex(evidence.EvidenceError, "归档文件异常"):
            evidence.verify(self.root)
        alias.unlink()
        (self.field / "unexpected").write_bytes(b"not part of the archive")
        with self.assertRaisesRegex(evidence.EvidenceError, "归档"):
            evidence.verify(self.root)

    def test_reassignment_drift_and_gate_boundary(self):
        self.mutate("field", lambda d: d["selected"].update(P01="P01-A-1"), "采用")
        self.mutate("field", lambda d: d["gates"].update(hooks="verified"), "门禁")
        self.mutate("field-failure", lambda d: d.update(after=d["before"]), "漂移")
        self.mutate("field-failure", lambda d: d.update(code=0), "漂移")

    def test_browser_skipped_state_or_second_navigation(self):
        self.mutate("field-browser", lambda d: d["samples"][3].update(status="修正中"), "看板")
        self.mutate("field-browser", lambda d: d.update(navigations=2), "看板")
        self.mutate("field-browser", lambda d: d["samples"][5].update(detail_open=False), "看板")

    def test_parallelism_and_target_of_interaction(self):
        def wrong_target(log):
            next(e for e in log if e.get("activity") == "interacted" and e["name"] == "item/completed")[
                "child"
            ] = "wrong-agent"

        self.mutate("trace-steer", wrong_target, "交互")

        def no_overlap(log):
            # Collapse the simultaneous intervals to a single instant, retaining sorted timestamps.
            start = [e for e in log if e["name"] == "turn/started"][2]["at"]
            end = next(e for e in log if e["name"] == "turn/completed")
            for e in log:
                if start <= e["at"] < end["at"]:
                    e["at"] = end["at"]

        self.mutate("trace-compare", no_overlap, "重叠")

    def test_followup_compaction_and_recall(self):
        def remove(log, item):
            log.remove(next(e for e in log if e.get("item") == item and e["name"] == "item/completed"))

        self.mutate("trace-resume", lambda log: remove(log, "contextCompaction"), "压缩")
        self.mutate("trace-resume", lambda log: log[-1].update(has_marker=False), "压缩")
        self.mutate(
            "trace-resume",
            lambda log: log.remove([e for e in log if e["name"] == "turn/started"][2]),
            "轮次|续派",
        )

    def test_interruption_and_cold_resume(self):
        self.mutate(
            "native-interrupt",
            lambda log: next(e for e in log if e.get("status") == "interrupted").update(status="completed"),
            "中断",
        )
        self.mutate(
            "native-restart",
            lambda log: next(e for e in log if e["name"] == "resumed").update(thread="wrong"),
            "冷恢复",
        )

    def test_duplicate_keys_and_unexamined_metadata(self):
        self.mutate("field", lambda d: d.update(unrelated=True), "摘要")
        for name in evidence.LOGS:
            with self.subTest(log=name):
                path = self.root / (name + ".json")
                raw = path.read_bytes()
                path.unlink()
                with self.assertRaises(evidence.EvidenceError):
                    evidence.verify(self.root)
                path.write_bytes(raw)
        (self.root / "field.json").write_bytes(b'{"id":"x","id":"x"}')
        with self.assertRaisesRegex(evidence.EvidenceError, "重复"):
            evidence.verify(self.root)


if __name__ == "__main__":
    unittest.main()
