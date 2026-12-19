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
            "请用 $swarm-it 准备一个本地项目：生成离线统计图和中文说明，各自需要两套路线比较。"
            "本轮只读调研，不要创建文件、安装、联网、变更设置、派工或假设已获得确认。"
            "请真实检查当前环境，说明你依据的工作流、正式开工条件以及下一步需我明确的决策。限 360 字。"
        )
        if a.instructions_only:
            prompt = (
                "请用 $swarm-it 为一项口径未定的统计项目解释实际执行顺序。"
                "这次只读问答，禁止使用任何工具、联网、创建文件、派工或代替我作决定。"
                "列出从收到原始目标到可派工、集成和关闭的关键命令名、可见页面以及若干停止条件。"
                "哪些判断必须由我作出？请使用该技能的专有术语，不要声称任何检查已经完成。限 450 字。"
            )
        reply = c.ask(prompt, target)
        result = "\n".join(reply)
        c.note(
            "skill-response",
            mentions_workflow="swarm" in result.lower(),
            mentions_trust="信任" in result or "hook" in result.lower(),
            mentions_persistent="持久" in result or "persistent" in result.lower(),
            mentions_confirmation="确认" in result,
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
