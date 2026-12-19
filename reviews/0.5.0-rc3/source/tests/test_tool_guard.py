"""Synthetic PreToolUse payloads. Never run the commands under inspection."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import bootstrap  # noqa: F401
from swarm_it import hooks, tool_guard


class ToolGuardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def inspect(self, tool_input, tool="Bash", name="PreToolUse", **extra):
        payload = dict(
            hook_event_name=name,
            session_id="synthetic",
            cwd=str(self.root),
            tool_name=tool,
            tool_input=tool_input,
            **extra,
        )
        events = []

        def record(root, event):
            events.append(event)
            if tool_guard.direct(event, "judge/score.py"):
                return {"deny": "请通过 trial 执行"}

        result = hooks.handle(self.root, payload, record)
        self.assertEqual(len(events), 1, result)
        self.assertNotIn("PRIVATE", repr(events) + repr(result))
        self.assertNotIn("tool_input", events[0])
        self.assertNotIn("_scripts", repr(result))
        denied = result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
        return events[0], denied

    def test_direct_launchers_and_shell_wrappers(self):
        cases = [
            ("exec_command", {"cmd": "python -I -S -B -X utf8 judge/score.py --token PRIVATE"}),
            ("shell_command", {"command": r"py -3.12 -u .\JUDGE\SCORE.PY"}),
            ("Bash", {"command": "/usr/bin/python3.11 -W ignore -- ./judge/score.py"}),
            ("Bash", {"command": "cd judge && ./score.py | tee results.txt"}),
            ("Bash", {"command": "echo ok # ready\nuv run python judge/score.py"}),
            ("Bash", {"command": r"python PRIVATE\ dir/score.py"}),
            ("Bash", {"command": r'cmd.exe /s /c ""D:\PRIVATE dir\python.exe" -B "D:\dir\score.py""'}),
            ("tools.exec_command", {"argv": ["python", "-B", "PRIVATE directory/score.py"]}),
            ("shell", {"command": ["/bin/bash", "-lc", "env KEY=PRIVATE python3 judge/score.py"]}),
            ("Bash", {"command": r"""& 'C:\Program Files\python.exe' -B "D:\PRIVATE judge\ScOre.py" """}),
            ("PowerShell", {"cmd": r"Set-Location judge; & .\score.py -x PRIVATE"}),
            ("Bash", {"command": ["pwsh.exe", "-NoProfile", "-Command", r"python .\judge\score.py"]}),
            ("Bash", {"argv": ["cmd.exe", "/d", "/c", "py", r".\judge\score.py"]}),
            ("functions.shell_command", json.dumps({"command": "python3 'PRIVATE path/score.py'"})),
            ("Bash", "python -B score.py"),
        ]
        expected = hashlib.sha256(b"score.py").hexdigest()
        for tool, data in cases:
            with self.subTest(tool=tool, data=data):
                event, denied = self.inspect(data, tool)
                self.assertTrue(denied)
                self.assertEqual(event["_scripts"], [expected])
                self.assertFalse(tool_guard.direct(event, "judge/score_v2.py"))

    def test_file_name_with_spaces_and_multiple_commands(self):
        command = (
            r"""python -B "PRIVATE\评测 评分.PY" --other score.py"""
            "\npython swarm.py trial KEY --file result --execute judge/score.py -- arg"
        )
        event, denied = self.inspect({"command": command})
        self.assertFalse(denied)
        self.assertTrue(tool_guard.direct(event, "评测/评测 评分.py"))
        self.assertEqual(len(event["_scripts"]), 2)
        self.assertTrue(self.inspect({"command": command + "; python judge/score.py"})[1])

    def test_references_and_plan_writes_are_not_launches(self):
        for command in (
            "cat judge/score.py",
            r"Get-Content -LiteralPath .\judge\score.py",
            "python -I -S -B swarm.py trial KEY --file ans --execute judge/score.py -- x",
            "python swarm.py intake --limit 3 --evaluator judge/score.py",
            "python swarm.py trial KEY --file ans --execute judge/score.py -- python judge/score.py",
            "python -m py_compile judge/score.py",
            '''python -c "print('python judge/score.py')"''',
            r'''python -c "print(\"data; python judge/score.py --value\")"''',
            r"echo data\; python judge/score.py",
            "python report.py --path judge/score.py",
            "echo 'python judge/score.py' > instructions.txt",
            """echo '{"budget":{"limit":3,"evaluator":"judge/score.py"}}' > plan.json""",
            "Set-Content plan.json @'\npython judge/score.py\n'@",
            "cat > plan.json <<'EOF'\npython judge/score.py\nEOF",
            "echo done # comment; python judge/score.py",
            ["python", "swarm.py", "--message", "message; python judge/score.py"],
        ):
            with self.subTest(command=command):
                self.assertFalse(self.inspect({"command": command})[1])

    def test_no_input_replay_or_stale_match(self):
        command = {"cmd": "python judge/score.py PRIVATE"}
        event, denied = self.inspect(command)
        self.assertTrue(denied)
        for tool, name in (
            ("Bash", "PostToolUse"),
            ("Bash", "PermissionRequest"),
            ("apply_patch", "PreToolUse"),
            ("mcp__unrelated__exec_command", "PreToolUse"),
        ):
            with self.subTest(tool=tool, name=name):
                other, denied = self.inspect(command, tool, name, _scripts=event["_scripts"])
                self.assertFalse(denied)
                self.assertFalse(other.get("_scripts"))
        self.assertFalse(self.inspect({"cmd": "pwd", "description": command["cmd"]})[1])
        self.assertFalse(self.inspect({"cmd": "pwd"}, tool_response=command)[1])

    def test_malformed_inputs_do_not_disrupt_receipts(self):
        for data in (
            None,
            [],
            7,
            {"cmd": "python 'PRIVATE"},
            {"command": [None]},
            {"argv": {}},
            {"cmd": "python PRIVATE\ud800.py"},
        ):
            with self.subTest(data=data):
                self.assertFalse(self.inspect(data)[1])
        self.assertTrue(self.inspect({"cmd": "python judge/score.py"})[1])

    def test_long_arguments_stay_data(self):
        blob = "PRIVATE " * 32768
        command = f'echo "{blob}; python score.py --arg"'
        self.assertFalse(self.inspect({"cmd": command})[1])
        self.assertTrue(self.inspect({"cmd": command + "\npython score.py"})[1])

    def test_routed_receipts_never_store_commands_or_script_digests(self):
        import test_runtime

        flow = test_runtime.Workflow()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        plan = json.loads(flow.plan.read_text(encoding="utf8"))
        plan.update(version="guard", budget={"limit": 3, "evaluator": "score.py"})
        path = flow.project / "plan.json"
        path.write_text(json.dumps(plan), encoding="utf8")
        (flow.project / "score.py").write_text("raise AssertionError", encoding="utf8")
        flow.run_cmd("revise", path, "--reason", "synthetic guard test")
        for child in (None, "worker"):
            for command, expected in (
                ("python score.py --token PRIVATE_MARKER", True),
                ("python swarm.py trial KEY --file out --execute score.py --arg PRIVATE_MARKER", False),
                ("type score.py", False),
                ("py PRIVATE_MARKER.py", False),
            ):
                result = flow.fire("PreToolUse", child=child, tool_name="Bash", tool_input={"cmd": command})
                decision = result.get("hookSpecificOutput", {}).get("permissionDecision")
                self.assertEqual(decision == "deny", expected, result)
                self.assertNotIn("PRIVATE_MARKER", repr(result))
        markers = [b"PRIVATE_MARKER", b"_scripts"]
        markers.extend(hashlib.sha256(s).hexdigest().encode() for s in (b"private_marker.py", b"score.py"))
        for file in flow.project.rglob("*"):
            if file.is_file():
                content = file.read_bytes()
                self.assertFalse(any(mark in content for mark in markers), file)
