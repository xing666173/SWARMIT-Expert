# Project installation, verification, and removal

For desktop conversations across projects or with no project selected, see the [user installation guide](user-scope.md). The two installers maintain separate installation records.

Project installation requires a local Codex project and Python 3.11+ with the standard library. The original local checks covered Windows, PowerShell 7, Python 3.11.8 / 3.13.11 / 3.14.9, and Codex CLI 0.178.0-alpha.5. The installer generates PowerShell commands on Windows and commands compatible with `sh` on POSIX. Verify other combinations separately.

## Preview the installation

Both preview and installation check the source against `SKILL_CONTENTS` in `install.py`. Regular `__pycache__` directories are skipped. Other unlisted directories, extra files, and missing items cause an error before the installer writes to the target. Save drafts separately and verify the source first. Removal checks the original installation record against the installer's built-in file and directory lists. An older record containing unlisted files stops removal even if the digests match. Preserve the local files and check the original release.

The packaging tool includes only files listed in `REQUIRED` in `tools/package.py`. Update both lists for new files that will be installed. Update the release list for new documentation and tests. Rebuilding skips identical outputs. If writing or final verification fails, the tool attempts to restore the ZIP and digest files it changed while preserving any subsequent local edits it detects. After recovery, use `python -B tools/package.py --verify` to compare the package with the corresponding source version.

The builder holds an exclusive lock at `dist/.swarm-it-package.lock`. If the lock is busy, wait for the other process to finish and retry. The `--verify` option is read-only. If another process is replacing files, repeat the check when it finishes. On Windows the system removes the lock when the handle closes. On other platforms a forced exit can leave the lock behind. Before removing a stale lock, verify that no build is running and that the file is empty and belongs to this tool.

Extract the entire release and enter the directory containing both `install.py` and `skills/`. Keep this release and the interpreter used for installation so you can uninstall with the same tools. In PowerShell, set `$Project` to an existing local project directory you have permission to change.

```powershell
python --version
codex --version
python install.py --help
$Project = 'D:\Projects\MyProject'
python install.py --root $Project
```

By default, the installer only checks files and conflicts. Avoid your home directory, `CODEX_HOME`, `.codex`, `.agents`, system directories, drive roots, and symbolic link directories. On Windows, avoid `%`, `!`, and double quotation marks or their variants in paths. The generated commands use absolute paths. Uninstall before moving the project or changing interpreters.

## Install

If the project has no `.codex/hooks.json`, run the following command.

```powershell
python install.py --root $Project --apply
```

If a project-level `hooks.json` already exists, check it and any other hooks in the adjacent `config.toml` first. The merge retains all existing handlers and appends 12 definitions. Preview the merge and review it before applying.

```powershell
python install.py --root $Project --merge-hooks
python install.py --root $Project --merge-hooks --apply
```

| Target | Changes |
| --- | --- |
| `.agents/skills/swarm-it/` | Installs a separate skill and its scripts. An unregistered directory with the same name blocks installation. |
| `.codex/hooks.json` | Appends definitions in the original group order. Serialization changes formatting. The backup preserves the original bytes. |
| `.swarm-it/install/` | Stores the installation manifest and, when needed, `hooks.before.json`. Keep the backup local because it may contain sensitive information from other commands. |

The installer leaves global settings, trust decisions, `config.toml`, and the project's Git configuration unchanged. Repeating installation with identical content is safe. Keep local installation paths, backups, databases, task artifacts, and board URLs that grant access out of public commits.

## Required user review

1. Review the project source, interpreter, `SKILL.md`, `scripts/`, and generated commands yourself. Trust the project only after checking its safety. Review each hook through `/hooks` in the CLI or the desktop Hooks settings. Contact your administrator if organization policy limits these choices.
2. Restart Codex and open a new session in the project. Use the same Python interpreter as before and run these commands from the project root.

   ```powershell
   Set-Location -LiteralPath $Project
   $Swarm = '.agents/skills/swarm-it/scripts/swarm.py'
   python $Swarm --version
   python $Swarm --root . doctor
   ```

3. A passing `doctor` result establishes only that a separate local App Server discovered a matching, trusted configuration. If the CLI is missing or you see `count=0`, `modified`, or `untrusted`, follow the [hook verification guide](../skills/swarm-it/references/hooks.md).
4. In Codex, enter `$swarm-it` followed by a real task. For the first acceptance run you can ask, "Check the inputs, acceptance criteria, and two candidate approaches first. Show me the task diagram and wait for my confirmation before dispatch." Check that the model actually uses the skill. After binding the run, inspect `receipts` and `preflight`. Verify each hook before claiming complete coverage.

## Read-only verification

Run this from the release directory. Replace `case-1` with the actual run ID. You may add `--json`. When calling from the bound Codex lead thread, you may omit `--run`.

```powershell
python tools/verify_host.py --root $Project --run case-1
```

This tool uses the same host discovery interface as `doctor`. It opens a read-only connection to check run status, existing receipts, and the four files. It starts no model turns, sends no synthetic events, regenerates no files, and grants no approvals. Codex may record the tool invocation itself when run inside a session. The script checks readability and content only. Write access needs a separate check. If several versions coexist, use the tool matching the installed package.

An unobserved event lacks an applicable receipt and may still be in the future. A historical readback used a sequence number earlier than the current run sequence. Some events advance the sequence themselves.

| Exit code | Meaning |
| --- | --- |
| `0` | Required event categories were observed and current readbacks agree. |
| `3` | Some events remain unobserved. |
| `2` | A blocker or data inconsistency was detected. |

Even with code `0`, use the client to verify actual event sources, the order of compaction and recovery, the context received by the model, and delivery conditions.

## Uninstall or upgrade

The English edition retains the version label `0.4.0-rc1`. Its files and example plan fingerprints differ from those of the first build. Keep the previous installer for removal and compare the ZIP checksums before switching builds.

**Existing runs.** The English headings change the four generated Markdown files. Run `verify` on the selected run after upgrading. If it reports conflicts, review the files against your backup. When the differences come from generated wording, use `recover --preserve` on that run and then repeat `verify`. This saves the previous files and rebuilds the views from the stored state. It leaves user content in its original language.

Stop dispatch, let all active work reach a safe point, back up project data, run `board stop`, and close project sessions still using these hooks. Return to the original release directory and run `python -B install.py --root $Project` first. A healthy installation should report that the current version is already installed. The original release and the first review round both display `0.1.0`. Check the original ZIP digest and preview output. If the versions differ, stop and locate the matching release. For a known interruption, use the recovery procedure below.

Once the versions match, preview removal and then apply it.

```powershell
python install.py --root $Project --uninstall
python install.py --root $Project --uninstall --apply
```

Removal validates the manifest, backup, package contents, and existing hooks. If they agree, it restores the original hook file byte for byte or removes the file created during installation. It removes only the listed package files and installation records. The task database, history, existing user directories, and other settings remain in place. Restart the project session after removal. Codex manages global trust records. For upgrades, uninstall with the old release first, install the new one, and review the definitions again.

Version `0.1.0+review.2` introduced the `swarm-it/2` manifest with a recorded release version. It rejects older manifests. The original and first-round installers also reject the newer manifest. Older tools may report that the installation record belongs to another project. Never convert a manifest by hand. Only the installation record format changed. The task database retained its existing format. Once the old version has been removed and the new one installed, reopen the project, recheck hooks, and use the new board URL. For older tasks that lack newer dispatch sequence numbers, verify the old rounds before making fresh reservations. Never fabricate evidence.

For previously synchronized runs, first check `status`, `verify`, and `watch` with the newer release. For records with lone carriage returns, it checks all four digests from the same database generation and preserves the original bytes on an exact match. The next normal write uses the new format. Avoid manual line-ending conversions and mixing old and new projections. The lead session must resume unfinished runs, or a new lead must verify ownership before taking over. Bound terminal runs remain readable. Repairing conflicts still requires the original lead session because completed bindings cannot be reassigned.

## Resolve conflicts and interruptions

- Changes to directories, original backups, scripts, or definitions, as well as extra files in the installed directory, block automatic replacement. Save the current content and backups separately in a safe place and compare them manually. Restore the installation-time state before removal. Protect any user definitions added since the backup. Save open editor buffers and pause autosave. The installer rechecks originals after flushing temporary files and after retries, then stops on changes. A short interval still separates the final check from the operating system's actual replacement.
- The installer attempts rollback after ordinary copy errors. If an unexpected exit leaves an `installing` or `removing` manifest, use the uninstall commands above to check and continue recovery. If cleanup encounters open files, release them and repeat the uninstall preview and removal. If there is no valid manifest or the disk state differs from it, preserve the state for manual inspection.
- A forced exit may leave `.swarm-it/install.lock`. Check the process ID inside it. Confirm that no installer or uninstaller is active in this project and that the file is an ordinary stale lock from this tool before moving it aside. Keep the manifest and backups intact.
- The installer uses an exclusive project lock, path checks, and a final check before writing. Another process can still rename files concurrently or tamper with the project. Use a project with a verified source and no other active writers.
