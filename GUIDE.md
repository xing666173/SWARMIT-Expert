# SWARM_IT user guide

SWARM_IT is a multi-agent coordination skill for Codex. This guide covers the isolated release candidate `0.4.0-rc1`. The lead agent turns your requirements into a task diagram for confirmation, matches local tools to each deliverable, and dispatches independent assignments and competing variants. It follows up on corrections, rechecks results, and integrates the work. One local board shows every round.

## What changed

New threads start by default with an independent context and inputs for the current round. Use the global `--brief` option for routine checks. Record completed reviews and selections in separate batches, with evidence or a reason for each item. The system suppresses duplicate routine tool summaries while retaining the four-file checks and event receipts. Peer and lead-to-worker communication follow the same rules as in 0.3.0. See the [operations manual](skills/swarm-it/references/operations.md).

**Participation.** Every formal plan requires at least eight distinct native subagents, excluding the lead. Host capacity limits how many can run at once. For work that cannot be split, use [eight variants of one task](skills/swarm-it/assets/plan.single.json). Recheck them against the same criteria, then select a winner or create a separate merged draft. Delivery requires actual submissions and independent rechecks for the current confirmed version. Launch records alone are insufficient.

The user-level configuration for this setup specifies `max_concurrent_threads_per_session = 8` under `[agents]`. If the current conversation still uses an earlier value, check again in a new conversation.

**Clarification.** When the requirements are clear, proceed directly to the diagram. You can skip both `grill-me` and `grilling` and omit `clarifications` or set it to `[]`. Ask specific questions when ambiguity affects delivery, scope, or permissions. Confirm the diagram and verify persistent mode before dispatch.

**Coordination.** The [coordination module](docs/coordination.md) distinguishes planned assignments, recorded messages, and who owes a response. Select an agent in the tree to filter messages. Blue connects the lead and workers, teal connects peers, and orange marks corrections. Expand a message to inspect file fingerprints, acknowledgments, and rechecks. Select the lead to show all messages again. The tree covers the current version. Expand the coordination history to trace earlier versions.

Read the [interaction and correction design](docs/interaction.md) and the [eight-agent plan](skills/swarm-it/assets/plan.eight.json). Declare `peers` in both directions on the confirmed diagram. Use `depends` for ordered dependencies. Important messages and file handoffs have separate IDs. Recipients check each item before accepting or rejecting it. The lead records corrections, workers acknowledge their own instructions, and each recheck is tied to the submission fingerprint. The board distinguishes these events. The older four-assignment example remains a regression fixture and cannot be confirmed in this release.

**Desktop use.** Start with the [user installation and isolated acceptance guide](docs/user-scope.md). The user-level entry point is designed to accept `$swarm-it <task>` from new projects, ordinary directories, and conversations with no project selected. It uses the conversation's actual working directory without requiring a separate installation in each project. If an older project skill uses the same name, select the desired path. The project installation below is a separate option.

**Verification scope.** Historical RC2 notes report eight concurrent workers, peer and lead communication, and corrections in an isolated desktop project. Version 0.3.0 introduced the minimum of eight participants for each confirmed version and brief read retries while the four files are being published. Integrity checks remain in force. The [historical integration report](docs/test-report.md) covers the original release. See the [handoff guide](HANDOFF.md) for the scope of each trial.

![Expanded dashboard row showing a correction and the evidence submitted for review](docs/evidence/live-review.png)

*Example from a local browser test with synthetic data. The [test report](docs/test-report.md) documents the original measurements.*

To inspect the historical run, execute `python -B tools/verify_evidence.py --view` from the extracted release directory. After the archive passes verification, open the local link printed in the terminal. Press Ctrl+C to stop the viewer. For ongoing updates, start a new board as described below.

## Try the release

The runtime needs Python 3.11+ and uses only the standard library. A formal run also requires a Codex client you can sign in to, the `codex` CLI on the same machine, and a local browser. Run the following commands from the extracted project root in PowerShell 7.

### 1. Preview in a new directory

Use an ordinary terminal to preview a plan and board without changing Codex settings or making model calls. Each preview creates a separate project. The example sets capacity to eight for the demo.

```powershell
$Project = (New-Item -ItemType Directory -Path (Join-Path $PWD ('try-' + [guid]::NewGuid().ToString('N')))).FullName
$Skill = 'skills/swarm-it'
$Cli = "$Skill/scripts/swarm.py"
python -B $Cli --root $Project --run demo init "$Skill/assets/plan.eight.json" --capacity 8
python -B $Cli --root $Project --run demo verify
python -B $Cli --root $Project --run demo board start
```

Open the `plan.html` path returned by `init` and the local URL returned by `board start`. The first shows the task diagram. The second reads the latest state every second. The demo stays in draft. Add a finding and check that the snapshot number and timestamp change in the browser. Run the final command when you are ready to stop the board.

```powershell
python -B $Cli --root $Project --run demo finding observation "Checked the sample and retained duplicates"
python -B $Cli --root $Project --run demo watch
python -B $Cli --root $Project --run demo board stop
```

### 2. Install in a Codex project

Keep the new directory from step 1 or set `$Project` to another existing project. The first command previews the changes. Review them before running the second.

```powershell
python -B install.py --root $Project
python -B install.py --root $Project --apply
```

The installer targets `.agents/skills/swarm-it/`, `.codex/hooks.json`, and `.swarm-it/install/` inside the project. If the project already has hooks, first read about [installation, merging, conflicts, and removal](docs/installation.md). The installer never grants trust.

Review the project and all 12 hook definitions yourself. Decide whether to trust them in the client using the [Codex hooks guide](https://learn.chatgpt.com/docs/hooks). Reopen the project and check what the host discovers using the interpreter you installed with.

```powershell
python -B "$Project/.agents/skills/swarm-it/scripts/swarm.py" --root $Project doctor
```

The field `skill=true` indicates discovery only. If `ok=false`, keep the draft and check the installation path, commands, enablement, and trust. Track events that have yet to occur with the [hook and readback checklist](skills/swarm-it/references/hooks.md).

### 3. Use the skill in Codex

Start with a new run ID and invoke the skill explicitly. For example, submit this request in the target project.

> $swarm-it Produce a reproducible JSON summary of [2, 8, 2, 4]. Use at least eight distinct subagents, including independent approaches, a manual calculation for comparison, and a downstream acceptance check. Clarify the calculation rules and show me the task diagram first. Wait for my confirmation before dispatching work. Send me the board link when the first group starts.

If you already have a `demo` run, you can ask the lead to check all four records and resume it. Confirming the diagram, enabling persistent mode, and trusting hooks are separate actions. If the lead cannot verify the mode during execution, it should pause dispatch and ask you. Whenever a message arrives or a slot opens, the lead checks evidence, handles corrections, and assigns more work. See the [operations manual](skills/swarm-it/references/operations.md).

## Data and verification

Project runs live in `.swarm-it/runs/<id>/`. Each run contains four Markdown records, `plan.html`, per-round `work/` directories, and versioned `releases/`. Keep local URLs, installation backups, and task databases private. Stop writes before backing up the entire `.swarm-it/` tree. The four generated Markdown files alone are insufficient for recovery.

```powershell
python -B tools/verify_evidence.py
python -B tools/smoke.py
python -B -X utf8 -m unittest discover -s tests -v
python -B tools/package.py
python -B tools/package.py --verify
```

Default tests use temporary projects. Host and browser tests require explicit opt-in. Run `python -I -S -B -X utf8 -m unittest discover -s tests -p 'test_r2_*.py'` for the second-round cross-version cases. The full suite also includes newer interface tests. The [historical report](docs/test-report.md) preserves observations from 0.1.0 and describes experiments that consume model quota. The original second-round release included separate comparison materials in `REVIEW.md` and `results.json` alongside the local package.

## Further reading

- [Architecture and trade-offs](docs/architecture.md) · [Data contract](docs/contract.md) · [Requirements mapping](docs/requirements.md)
- [Native agents and persistent mode](docs/research/agents.md) · [Hook research](docs/research/hooks.md) · [Existing implementations](docs/research/ecosystem.md) · [Two-stage discovery trial](docs/research/discovery.md)
- [Limitations and open questions](docs/limitations.md) · [Contributor guide](AGENTS.md) · [Design specification](SWARM_IT.md) · [Design notes](SWARM_IT_Notes.md) · [Workflow diagram](design.png)
