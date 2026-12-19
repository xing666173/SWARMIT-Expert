# SWARM_IT user installation and desktop verification

This guide covers `0.4.0-rc1`, developed independently on top of the second-round fixes. It targets a local Windows system with PowerShell 7, Python 3.11+, and Codex. The original release directory included a separate `REPORT.md` with the tested combinations and evidence. For a single project, use the [project installer](installation.md).

## Exclusive session bindings and earlier versions

When the two 0.3 entry points compete for the same session in one working directory, creation and takeover run one at a time. Two different sessions can use the user and project installations separately. Earlier entry points do not participate in the newer lock. Mixing versions can still create duplicate runs. The newer version blocks formal dispatch for sessions with conflicting bindings. Use one entry point per session. Preserve the original database, verify versions, stop work safely through the original entry point, and remove the incorrect binding. Never rewrite the indexes to bypass a conflict.

## Invoke the skill after installation

Start a new conversation in Codex desktop. Select your project if you have one, or leave the project unselected. Type `$swarm-it`, select the user-level skill, and describe the task. For example, enter `$swarm-it Design and test an offline tool for removing duplicate text`. The first response should check the scope and working directory before planning according to the [workflow](../skills/swarm-it/SKILL.md). Diagram confirmation, persistent mode, and pre-dispatch checks still apply.

- Use the initial working directory assigned by the host. Even a conversation without a selected project needs a writable local workspace. If writing is blocked, explain the permission limit first. Avoid guessing the previous project, switching to the user configuration directory, or temporarily disabling the sandbox.
- Ordinary projects need no project-level skill or configuration. User runs live under `.swarm-it-user/runs/<run-id>/` in the workspace. Use the `directory` returned when the run is created. Keep it for recovery and exclude private records, outputs, and board URLs from commits.
- If a project skill has the same name, typing plain text may fail to expand the skill body. Select the user path `<CODEX_HOME>/skills/swarm-it/SKILL.md` from the suggestions. If the interface cannot distinguish the two, specify the path explicitly, as in `[$swarm-it](C:/Users/Example/.codex/skills/swarm-it/SKILL.md)`. Replace the example path with your own. The App Server trial verified path disambiguation. A user-level `UserPromptSubmit` hook you have personally trusted can also supply a conditional routing hint for an unbound prompt beginning with a standalone `$swarm-it`. Existing bindings or explicit path choices take priority.
- Older project versions may require a unique enabled skill of that name. Their `doctor` check may fail after enabling the user installation. Finish older tasks first or retain the older release in a separate environment. The newer version permits a known copy in the other scope only when its path is unambiguous. Keep the two entry points separate in each session.

## Reproduce the checks in isolation

Run these commands from the extracted release root. For each scenario the first script creates temporary user and Codex profiles and starts the real local Codex App Server. A fixed response on the loopback interface lets the trial check whether the outbound model request contains the full skill body. The trial needs no login, approvals, paid model calls, or access to everyday sessions.

```powershell
python -I -S -B -X utf8 tools/probe_user_turns.py
python -I -S -B -X utf8 -m unittest discover -s tests -p 'test_user*.py' -v
```

To check all 12 command categories and the local board, use a disposable test terminal and set `$env:SWARM_IT_TEST_HOOK_REPLAY='1'` before the second command. These tests consume synthetic events. Never inject them into a real session to fill gaps in receipts. The ordinary-conversation negative control should list the skill name without inserting its body.

To inspect file changes alone, use a clean temporary directory. These commands leave the active desktop configuration directory unchanged.

```powershell
$testHome = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString()))).FullName
python -I -S -B -X utf8 install_user.py --home $testHome
python -I -S -B -X utf8 install_user.py --home $testHome --apply
python -I -S -B -X utf8 install_user.py --home $testHome --uninstall --apply
```

## Deploy, review trust, and remove

1. Check the ZIP digest and installation source. Specify an absolute path to an existing local directory. The installer previews by default. When `hooks.json` already exists, explicitly add `--merge-hooks` and review conflicts and backups first. Writing to the default user directory also requires both `--allow-profile` and `--apply`. The isolated trial left the everyday directory untouched.
2. The installer writes `skills/swarm-it/`, `hooks.json`, and installation and recovery information under `.swarm-it/install-user/`. It leaves `config.toml`, login state, permissions, agent limits, and trust decisions unchanged. An unknown existing skill, manifest mismatch, or hook conflict blocks replacement.
3. User hooks affect all projects. Once you decide to deploy, personally review the 12 commands prefixed with `SWARM_IT User /` in desktop settings. Check the fixed interpreter, absolute script path, script digest, and trailing `user-hook`. Review user hooks independently of prior project approvals. Command startup and integrity checks take time even without an active task. The desktop may show that they are running. Keep the interpreter and installation paths stable.
4. In a new conversation, run `doctor` with the same absolute interpreter path. Check `scope=user`, the skill path, and each trust decision. After creating a run, make a normal tool call and inspect `receipts`, `verify`, and `preflight`. For a read-only check in the original environment, run `python -I -S -B -X utf8 tools/verify_host.py --user --root <workspace> --run <run-id> --json` with the actual workspace and run ID. Exit code 2 indicates a blocker and 3 indicates missing evidence. See the [event guide](../skills/swarm-it/references/hooks.md).
5. Before removal, stop dispatch, verify that all active work has ended, stop the board, back up the runs, and close sessions using the skill. Preview `--uninstall` with the original installer and interpreter, then apply it to the same target. The default user directory still requires both write flags. Preserve any later edits you find before allowing rollback. Removal retains workspace runs and host-managed trust records.

## Routing and recovery

The actual installation path and active `CODEX_HOME` determine the entry point. User runs use a separate `.swarm-it-user/control.sqlite3` in the workspace. The project installation's `.swarm-it/` stays in place. Two empty index files locate bindings using the configuration directory, workspace, and session digest. Only when the event directory matches the actual local process directory does a user hook search the current directory and its ancestors for these indexes. It then verifies ownership in the control database. Hooks never load another script dynamically from the workspace. Unrelated unbound sessions leave the ledger untouched and echo no prompts, command contents, or model output.

- The lead and workers use the same entry point, initial workspace, and run ID. Tracking does not follow a switch to an unrelated directory. If nested workspaces have multiple valid bindings, pause, identify the original owner, and unbind safely.
- Stop dispatch if either index is damaged. If both are missing, a standalone hook may be unable to distinguish the session from an unbound one, but the lead's readiness check will still fail. Return to the original workspace. Check `CODEX_HOME`, `status`, and `verify`. If needed, have the original lead thread run `--run <run-id> recover --preserve`, then collect fresh pre-tool and post-tool receipts. Preserve and address unexpected nonempty files, links, or permission errors first.
- When resuming, recheck all four files, the confirmed version, unfinished rounds, and actual agents. After final verification, use `unbind` once no work is in flight. Binding checks guard against accidental writes. Other processes running under the same operating system account remain outside this protection.

Verify host behavior locally. See [OpenAI Skills](https://learn.chatgpt.com/docs/build-skills) and [OpenAI Hooks](https://learn.chatgpt.com/docs/hooks).
