"""Observe the explicitly selected project's SWARM_IT skill in a live read-only turn."""

import argparse
import hashlib
import json
from pathlib import Path
from native_probe import Client


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run-live", action="store_true", required=True)
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument(
        "--instructions-only", action="store_true", help="Ask a planning question with no tool calls"
    )
    a = p.parse_args()
    if (
        a.output.suffix.lower() != ".json"
        or not a.output.parent.is_dir()
        or any(f.exists() or f.is_symlink() for f in (a.output, a.output.with_suffix(".txt")))
    ):
        p.error("Choose a new .json output and unused sibling .txt in an existing directory")
    root = a.root.resolve(strict=True)
    target = root / ".agents/skills/swarm-it/SKILL.md"
    log = []
    c = Client(root, log)
    try:
        skills = c.request("skills/list", {"cwds": [str(root)], "forceReload": True})["data"][0]["skills"]
        found = [
            s for s in skills if s["name"] == "swarm-it" and s.get("enabled") and Path(s["path"]) == target
        ]
        c.note("discovery", matches=len(found), scope=found[0]["scope"] if found else None)
        if len(found) != 1:
            raise ValueError("Project skill was not uniquely discovered")
        c.note(
            "explicit-skill",
            sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
            instructions_only=a.instructions_only,
        )
        c.start()
        before = c.request("hooks/list", {"threadId": c.tid})["data"][0]
        ours = [h for h in before["hooks"] if (h.get("statusMessage") or "").startswith("SWARM_IT / ")]
        c.note(
            "hook-registration",
            project_count=len(ours),
            trusted=sum(h["trustStatus"] == "trusted" for h in ours),
        )
        prompt = (
            "Use $swarm-it to plan a local project with an offline statistical chart and an English explanation. Compare two approaches for each. "
            "This turn is read-only research. Do not create files, install anything, go online, change settings, delegate or assume confirmation. "
            "Inspect the current environment. Explain the workflow, prerequisites for starting work and decisions I need to make next. Limit your reply to 360 characters."
        )
        if a.instructions_only:
            prompt = (
                "Use $swarm-it to explain the actual steps for a statistics project whose metric definitions are still open. "
                "This is a read-only question. Do not use tools, go online, create files, delegate or make decisions for me. "
                "List key command names, visible pages and some stop conditions from intake through dispatch, integration and closure. "
                "Which decisions are mine? Use the skill's terminology. Do not claim to have completed any checks. Limit your reply to 450 characters."
            )
        reply = c.ask(prompt, target)
        result = "\n".join(reply)
        c.note(
            "skill-response",
            mentions_workflow="swarm" in result.lower(),
            mentions_trust="trust" in result.lower() or "hook" in result.lower(),
            mentions_persistent="persistence" in result.lower() or "persistent" in result.lower(),
            mentions_confirmation="confirm" in result.lower(),
        )
        with a.output.with_suffix(".txt").open("x", encoding="utf-8") as response:
            response.write(result)
        print(result)
    finally:
        c.close()
        with a.output.open("x", encoding="utf-8") as trace:
            json.dump(log, trace, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
