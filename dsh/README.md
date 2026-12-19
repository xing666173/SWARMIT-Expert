# SWARMIT for DeepSeek Harness

[Download ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip) · [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip.sha256) · [Test results](docs/dsh-validation.md)

English · [简体中文](README.zh-CN.md) · [Validation](HANDOFF.md)

This local preview adapts SWARM_IT 0.5.0-rc3 to DeepSeek Harness. DSH creates the agents and routes messages. SWARMIT binds each assignment to a native session, checks evidence against the approved plan and publishes the shared ledger to a live, read-only dashboard.

## Try it in isolation

Use Python 3.11+, a DSH installation and a model provider. The tested host is DSH 0.3.0-rc.3 on Windows. Run the following in PowerShell 7 from the extracted directory. Replace the example CLI path with your installed launcher.

```powershell
$cli = 'C:\Apps\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd'
$lab = Join-Path $PWD '.lab\first-run'
$base = Join-Path $lab 'profile'
$project = Join-Path $lab 'work'
$homePath = Join-Path $base 'dsh'
New-Item -ItemType Directory -Path $project -Force | Out-Null
python -I -S -B install_dsh.py --home $homePath --root $project --capacity 8
python -I -S -B install_dsh.py --home $homePath --root $project --capacity 8 --apply
python -I -S -B install_dsh.py --home $homePath --check
python -I -S -B tools/launch_dsh.py --base $base --root $project --cli $cli --execute
```

The last command opens a loopback DSH Web profile. Configure the provider in that profile's own UI. The launcher uses private home, app data, temporary and DSH directories. It does not copy credentials from the desktop app. Keep this directory private. Provider calls may cost money.

Ask DSH to “Load swarm-it and run doctor only.” Check that the native skill and the swarm_it tool are available. Registration and observed events are separate. Once a task starts, use receipts to check which callbacks actually ran.

## Run a task

1. Specify the deliverable, constraints and acceptance criteria. The lead plans the work and checks available skills and tools for each assignment.
2. Review the plan diagram and approve its exact version. If DSH lacks a verifiable continuous execution signal, explicitly authorize sustained work in this session. A stopped, stale or interrupted session needs review before dispatch resumes.
3. At least four different native workers must submit per approved version. Eight is the default configured ceiling. A lower host limit requires batches. Independent candidates work in separate directories. Eligible teammates can find one another with contacts and use native send_message.
4. Open the local link returned by board start. Track assignments, blockers, message direction, file receipts, corrections, reviews and observable usage. Keep this capability URL private. Use board stop when done.
5. The lead independently checks submissions, compares alternatives, validates the integrated result and delivers. SQLite projects the shared records into task_plan.md, findings.md, progress.md and subExcel.md. Agents use read, report and submit instead of editing generated files.

Enable managed scoring with --allow-trials only after reviewing the evaluator and its allowed budget. Evaluation attempts are recorded before launch. Reconcile interrupted attempts before submitting again. This budget does not control token charges.

For a headless API session, pipe the prompt on stdin to the same launcher with --profile headless --execute. Use --provider account only for the isolated account service. Use --resume with the original session ID. Without --execute the command only validates your selection.

## Verification and removal

```powershell
python -B -X utf8 -m unittest discover -s tests -p "test_dsh*.py" -v
$env:SWARM_IT_TEST_PYTHON = (Get-Command python).Source
node --test plugin/index.test.mjs plugin/stream.test.mjs
python -B tools/native/probe.py --launcher $cli --lab "$lab\checks"
python -B tools/native/workflow.py --launcher $cli --lab "$lab\checks"
python -I -B tools/package_dsh.py
python -I -B tools/package_dsh.py --verify
```

The two probes exercise the native host using scripted loopback responses. See [paired tasks](bench/README.md), [measurement](tools/measure.md) and [event boundaries](plugin/README.md) for details. Close the isolated host before removing the installation.

```powershell
python -I -S -B install_dsh.py --home $homePath --uninstall
python -I -S -B install_dsh.py --home $homePath --uninstall --apply
```

The installer verifies ownership and preserves local edits by refusing mismatches. It leaves projects, provider settings and session history in place. To upgrade, preview the original install command with --upgrade, then add --apply.

## Downloads by platform

| Platform | Version | Setup | Download | Checksum |
| --- | --- | --- | --- | --- |
| **Codex** | `0.5.0-rc3` | [Install](https://github.com/xing666173/SWARMIT-Expert/blob/main/README.md#install-in-codex) | [Download ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip.sha256) |
| **DeepSeek Harness (DSH)** | Preview | [Install](https://github.com/xing666173/SWARMIT-Expert/blob/main/dsh/README.md) | [Download ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip.sha256) |
