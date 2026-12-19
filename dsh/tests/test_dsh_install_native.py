"""Opt-in real DSH installer test. A local scripted provider drives two native tools."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def install(home: Path, *args: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(ROOT / "install_dsh.py"), "--home", str(home), *args],
        capture_output=True,
        timeout=60,
        check=True,
    )
    return json.loads(result.stdout)


def smoke(launcher: Path, base: Path) -> dict:
    sys.path.insert(0, str(ROOT / "tools/native"))
    from loopback import launch

    work = base / "work"
    work.mkdir()
    home = base / "home/.dsh"
    plan = install(home, "--root", str(work), "--apply")
    skill = Path(plan["skill"]) / "SKILL.md"
    # Compare the instruction body with the actual response, not just the skill catalog.
    expected = skill.read_text(encoding="utf-8").split("---", 2)[-1].strip()
    observations = {}
    steps = [("skill", {"name": "swarm-it"}), ("swarm_it", {"args": ["doctor"]})]

    def reply(request):
        tools = {tool["name"] for tool in request["tools"]}
        outputs = [
            part
            for message in request["messages"]
            for part in message["content"]
            if part.get("type") == "tool_result"
        ]
        if not all(name in tools for name, _ in steps) or any(out.get("is_error") for out in outputs):
            return "INSTALL_PROBE_FAILED"
        if len(outputs) == 1:
            text = outputs[-1]["content"][0]["text"]
            observations["body"] = bool(expected and expected in text)
            observations["source"] = str(skill.parent) in text
        if len(outputs) == 2:
            try:
                report = json.loads(outputs[-1]["content"][0]["text"])
            except (KeyError, IndexError, TypeError, ValueError):
                return "INSTALL_PROBE_FAILED"
            observations["doctor"] = (
                report.get("host") == "dsh" and report.get("ok") is True and report.get("skill") is True
            )
            observations["capacity"] = report.get("capacity")
            observations["persistent"] = report.get("persistent")
            return "INSTALL_PROBE_DONE"
        if len(outputs) >= len(steps):
            return "INSTALL_PROBE_FAILED"
        return [steps[len(outputs)]]

    result = launch(
        base, launcher, reply, "Inspect the isolated SWARMIT installation.", patches=[plan["patch"]]
    )
    if result.returncode or not all(observations.get(k) for k in ("body", "source", "doctor")):
        raise RuntimeError(
            f"Native DSH install check failed. Exit {result.returncode}. Observed {observations}"
        )
    install(home, "--check")
    removed = install(home, "--uninstall", "--apply")
    if not removed["applied"] or skill.exists() or Path(plan["patch"]).exists():
        raise RuntimeError("Failed to remove the isolated test installation")
    return {**observations, "uninstalled": True, "provider": "scripted-loopback"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsh", required=True, type=Path, help="Trusted path to the DSH launcher")
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(smoke(parser.parse_args().dsh.resolve(strict=True), Path(directory).resolve())))
