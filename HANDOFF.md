# SWARM_IT 0.4.0-rc1 handoff guide

This isolated candidate had not been deployed to the everyday environment at handoff. It retains the 0.3.0 communication contract and adds dispatch guidance for independent contexts, the global `--brief` option, `--also` batches for `review` and `select`, and duplicate summary suppression within a version. Use full records during recovery or when investigating errors. Historical verification results apply to the versions named in each report.

Every confirmed plan version now requires at least eight distinct native subagents. See [eight variants of one task](skills/swarm-it/assets/plan.single.json) and [assignments with dependencies](skills/swarm-it/assets/plan.eight.json). For an unfinished older run with fewer participants, preserve its records, revise the diagram, and obtain confirmation again. Completed historical runs need no rerun.

Before a user-level upgrade, use the original release to preview the installation, back it up, and uninstall it. Follow the [user installation guide](docs/user-scope.md) for the new version. The installer leaves host concurrency settings and trust decisions for changed commands to the user. Use scripts and the board from the same release to avoid mixing in old project copies. The board briefly retries reads during publication. Investigate any persistent discrepancy.

## Historical RC2 checks

RC2 added [analysis of peer and lead communication](docs/coordination.md) and a filterable live assignment tree. Clear requirements can proceed without an interview. In one isolated task, five native workers checked message counts. Each of two independent solutions passed the same 24 cases, and the lead selected B. An intentionally omitted source field led to rejection, a linked correction, a new revision, acceptance, and a recheck. A real worker thread found that progress responses exposed details for the whole team. The same thread verified the fix.

The trial recorded real activity in an isolated fixture. The original release directory included a separate `REPORT.md`. The skill leaves plan confirmation, hook trust, and persistent mode approval to the user.

## Historical RC1 checks

Five real native workers ran the five-agent example of that release in batches, with three active at peak. The schema and sample owners exchanged their files. The first version contained a deliberately negative time difference. After rejection, the responsible worker acknowledged correction C1 directly, issued a revision, and obtained acceptance and independent verification. Two statistics scripts ran against the same ten test sets. B was selected. The fifth worker acknowledged each of the three selected inputs and reran the check.

The trial used a fixture in which the diagram and dispatch state were entered separately. It exercised real messages, files, the worker CLI, HTTP, and the browser. The run stopped at integration. No host receipts or formal delivery were fabricated. See the [interaction design](docs/interaction.md).

These RC1 and RC2 records retain their original participant counts and verification scope. They predate the current eight-agent minimum.

## Windows user-level candidate handoff on December 18, 2026

1. Read the [user installation and acceptance guide](docs/user-scope.md). Use `install_user.py` for a user installation and `install.py` for a project installation. Preview either installation first. If an existing project skill has the same name, identify the current run before proceeding. Use one entry point per session.
2. After extraction, run `python -I -S -B -X utf8 skills/swarm-it/scripts/swarm.py --version` and check for `0.4.0-rc1`. Repeat the isolated host experiment with `python -I -S -B -X utf8 tools/probe_user_turns.py`. Inspect the skill body and source markers for every case, including the expected results for negative controls.
3. This package had not been deployed to the everyday environment. Writing to the default user directory requires an additional flag. The new hooks had not been authorized. Desktop selection, live event callbacks, persistent mode, and fresh dispatch still needed separate verification. User hooks affect every workspace. Check their impact before reviewing them. The reports and evidence alongside the original candidate release applied to that candidate.
4. The remaining sections cover the second review round and original project release. Their screenshots, test counts, and native trials belong to those versions. See [project installation](docs/installation.md), [recovery and delivery checks](docs/contract.md), and [operations](skills/swarm-it/references/operations.md).

## Second-round review priorities

1. Use the old release to check and remove any earlier installation. Preserve the database, original project hooks, and all four records. Prefer a new temporary project to avoid mixing installers and boards from different releases.
2. Review `watch` alongside concurrent reports. Look for `state_changed`, conflict backups, readback failures, and late files. Check receipts and native threads before handling unfinished rounds.
3. If several reports arrive out of order during `active`, check the permits, receipts, and working directories. Register old threads awakened by messages individually with `--via-message` first. Collect the actual IDs for the remaining explicit assignments, then register them together with `start --also`. If the run is already `paused`, check each remaining reservation for stopped work and record a normal `stop` for each. Resume and reassign eligible tasks afterward. For readback failures while the main database is busy, inspect pending markers as described in the [event guide](skills/swarm-it/references/hooks.md).
4. Run `python -I -S -B -X utf8 -m unittest discover -s tests` in an isolated project. The separate second-round delivery directory included a script for reviewing three versions, a patch, and the results.

## Inspect the recorded results

Use Python 3.11+ and PowerShell 7 in the extracted release root. These checks consume no model quota. Run `smoke.py` from an ordinary terminal or the lead Codex session. It needs to create a run in a temporary project and manage a board. Worker threads cannot create runs.

```powershell
python -B tools/verify_evidence.py --json
python -B tools/smoke.py
python -B tools/verify_evidence.py --view
```

1. The verifier should report 13 work files, four integrated copies, detection of the deliberately damaged earlier version, and 16,680 milliseconds of overlap between two native subagent turns.
2. The smoke test installs into a temporary directory, checks the four records and board through intake, draft, and cancellation, then uninstalls. Add `--with-host` to inspect real Codex discovery. For a new untrusted project, expect `registration.ok=false` and refused dispatch.
3. Open the local URL printed by `--view`. Expand `P01-B-1` to inspect the bad input and correction. Review the integration rationale for `P01-C-1`. Compare interruption, takeover, and rework across `P03-A-1` through `P03-A-3`. This is a completed archive. Press Ctrl+C to stop. Inspect the [final JSON](docs/evidence/field/releases/42-36c3a9d324/P01/summary.json) and [itemized verification](docs/evidence/field/releases/42-36c3a9d324/P03/verification.md).

For a live draft, follow the [preview instructions](GUIDE.md#1-preview-in-a-new-directory). Keep the page open while adding a finding and watch the sequence number and timestamp change.

The original development workspace retained a separate live integration directory. Run these commands only if `.lab/field` exists there, from that workspace root in an ordinary PowerShell terminal or the originally bound lead session. The first CLI call retrieves the URL. Run the last command only after review. Other Codex lead sessions can only query the board address for that run. The URL expires on shutdown. The ZIP omits the random URL and run database.

```powershell
$Cli = 'skills/swarm-it/scripts/swarm.py'
python -B $Cli --root .lab/field --run live board url
python -B $Cli --root .lab/field --run live board stop
```

## First formal acceptance run

Select an isolated project and preview changes as described in the [installation guide](docs/installation.md). Check these steps in a real Codex session for the target project. Leave events pending until observed.

- [ ] Review the project, package, interpreter, and 12 commands. Only after deciding to trust them, open a new session and inspect paths, commands, uniqueness, enablement, and trust with `doctor`. Never enter trust records manually or supply missing receipts.
- [ ] Explicitly invoke `$swarm-it` using the [statistics example](GUIDE.md#3-use-the-skill-in-codex). Check that `intake` creates all four files immediately. Check both stages of tool selection, clarification as needed, generation of `plan.html`, and diagram revision. Wait for confirmation before dispatch. Verify the version and full fingerprint after confirmation.
- [ ] Verify persistent mode for this session, events before and after lead tool calls, readback summaries, and a real board. Reserve slots only after `preflight` passes. After initial dispatch, check `SubagentStart`, `identify`, working directories, and actual artifacts. Follow one instruction through acknowledgment and recheck.
- [ ] In an interruptible test run, write a fresh checkpoint and trigger real compaction. Observe `PreCompact → PostCompact → SessionStart(compact)`. Ask the model to restate the confirmed version, outstanding work, and corrections. After recovery, check the mode, active assignments, and all four files again.
- [ ] Inspect `SubagentStop`, selection, integration, and delivery evidence for every requirement. Check interruption, normal exit, and recovery separately against the [B11 event checklist](docs/requirements.md#b11-verification-gaps-by-event). Preserve the current state for investigation if work remains or temporary settings have yet to be restored.

For a read-only check from the release root, set `$Project` and replace `case-1` with the actual run ID. Exit code 3 means some events remain unobserved. Code 2 indicates a block or error. Even with code 0, compare the model's reply with the actual deliverables.

```powershell
python -B tools/verify_host.py --root $Project --run case-1
```

## Future maintenance

Start with [ten categories of live and regression checks](docs/test-report.md), the [requirements mapping](docs/requirements.md), and [known limitations](docs/limitations.md). Focus on event coverage across hosts and recovery of in-flight work. See the [architecture decisions](docs/architecture.md) and [operations manual](skills/swarm-it/references/operations.md) for scheduling and dispatch checks. Local scripts cannot directly control the current native agent tree or continuously query persistent mode. The lead handles dispatch and corrective communication.

After source changes, run the tests in [AGENTS.md](AGENTS.md) and rebuild the package. Before an upgrade, preview removal with the original release and preserve the entire task database. Changes to the script tree affect integrity checks. Review the new scripts before use.
