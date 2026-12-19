# SWARM_IT 0.1.0 test report and evidence

**The archived run tested native collaboration and the workflow in isolation.** The host did not have user trust for the new project and its 12 hooks. The [host probe](evidence/host-discovery.json) confirms that the application refused a reservation under those conditions. Positive hook execution, model readback, personal confirmation and end-to-end behavior during real persistent mode changes remain unverified.

The tests ran on **2026-12-17** on Windows with PowerShell 7 and Codex CLI `0.178.0-alpha.5`. Native event times use UTC. Dashboard labels use the browser's time zone. Test counts, coverage, probe results and skill fingerprints describe the original 0.1.0 archive. The [English edition](#english-edition-and-checksums) keeps the recorded outcomes and supplies translated text and new illustrations.

## Results

- With both optional checks enabled, Python 3.11.8, 3.13.11 and 3.14.9 each passed 152 tests without skips. On Python 3.13.11, `coverage.py` counted 2,096 of 2,240 Python statements in `skills/swarm-it/scripts` in the main test process, or 94% rounded. This excludes the frontend, model judgments and subprocesses. See the [test output](evidence/tests.txt).
- Native Codex runs demonstrated parallel turns, in-flight contact, follow-up on the same agent, compaction, deliberate interruption and recovery in another process. Independent checks verified field artifacts by hash. A browser observed status changes while the same dashboard row stayed expanded.
- The host experiments, native collaboration run and simulated gate checks each have separate results. Combining them cannot establish a single authorized run. Synthetic events cannot show that a user granted trust or a hook fired on the host.

## Ten test areas

| Area | Method and observation | Evidence |
| --- | --- | --- |
| 1. Skill discovery and invocation | App Server reported one matching enabled repository skill. The first explicit invocation explained the workflow, though eight commands failed in the read-only Windows sandbox. An explicit instructions-only request after a fresh installation of the final build explained intake, diagram generation, confirmation, dispatch and cancellation without tool calls. Implicit selection remains untested. | [First events](evidence/skill-activation.json), [response excerpt](evidence/skill-response.txt), [final fingerprint and events](evidence/skill-final.json), [final response](evidence/skill-final.txt) |
| 2. Creating, updating and recovering the four records | Four writer processes each wrote eight entries alongside two readers, producing 32 unique reports at sequence 33. A forced exit with code 73 after writing two projections left all four recoverable and verifiable on restart. Other cases covered missing files, backups of conflicting edits, hard links and Windows junctions. | [Storage report](evidence/store.json), [tests](../tests/test_store.py) |
| 3. Hook registration, execution and readback | A real installation and independent App Server discovery showed refusal in an unapproved project. Synthetic standard input exercised the 12 installed handlers 13 times initially and once after changing the lead. Checks covered pre-action denial, pausing, summaries and identity. Native project events still require authorization. | [Discovery](evidence/host-discovery.json), [command replay](../tests/test_install.py), [hook capabilities and limits](research/hooks.md) |
| 4. Native parallelism | Each of two rounds used three independent conversations to compare storage approaches, analyze corrections and examine rework in a dependency graph. In the second round two child turns overlapped by 16.680 seconds. The separate field run involved three concurrent workers. | [First comparison](evidence/native-compare.json), [second trace](evidence/trace-compare.json) |
| 5. Independent variants | One worker used standard library functions and another sorted values directly. A third calculation by hand provided an independent check. The merged version C had a separate row and was selected after recalculation. Both originals were retained. | [A](evidence/field/work/P01-A-1/compute.py), [B](evidence/field/work/P01-B-1/compute.py), [manual calculation](evidence/field/work/P02-A-1/reference.md), [C](evidence/field/work/P01-C-1/compute.py) |
| 6. Corrections during execution | The test deliberately truncated B's JSON input. The worker reported a parse error. The lead repaired the input and sent instructions on what to keep and how to retest. The worker acknowledged and reran the task. A separate probe also recorded `interacted` before the child turn ended. | [Parse failure](evidence/field/work/P01-B-1/parse_failure.txt), [field events](evidence/field.json), [first intervention](evidence/native-steer.json), [second intervention](evidence/trace-steer.json) |
| 7. Dashboard refresh | One browser navigation, 386 polls and 25 samples captured the same expanded P01-B-1 row moving from Running through Blocked and Correcting to Awaiting review. Fixtures separately tested focus, stale state, disconnects, regressions, foreign runs and viewport widths from 320 to 1,366 pixels. | [Browser observations](evidence/field-browser.json), [UI regression](evidence/tests-browser.json), [plan checks](evidence/plan-browser.json) |
| 8. Interruption and reassignment | After P03-A-1 saved its checkpoint the lead interrupted the worker, verified the interrupted state and assigned a different agent to A-2. A separate native trace shows a follow-up in two turns on one thread. | [Checkpoint](evidence/field/work/P03-A-1/checkpoint.txt), [successor review](evidence/field/work/P03-A-2/verification.md), [follow-up](evidence/trace-resume.json) |
| 9. Compaction, interruption and recovery | Both native compaction tests recalled a random marker. Explicit resume after interrupting a temporary thread returned `-32600`. The next turn on that thread still recalled the marker exactly. For a persistent thread, a second App Server process resumed the same thread after the first closed and recovered its marker. Only the new test thread was archived. Pairing project compaction events used synthetic inputs. | [First compaction](evidence/native-resume.json), [second compaction](evidence/trace-resume.json), [interruption](evidence/native-interrupt.json), [cold resume](evidence/native-restart.json), [missing receipt tests](../tests/test_controls.py) |
| 10. Rework after integration | Altering `P03/verification.md` in the first integrated copy made `accept R2` detect a hash mismatch. The lead kept P01 and P02, dispatched P03-A-3, reintegrated the work and retested both requirements. | [Rejection](evidence/field-failure.json), [altered copy](evidence/field/releases/34-88a34f6b20/P03/verification.md), [final check](evidence/field/releases/42-36c3a9d324/P03/verification.md) |

## How to read the field run

The lead used native tools in the development session to assign work, send messages, interrupt a worker and reassign the task. Files and worker reports drove an isolated test of the state, storage and quality modules. This test called the modules directly, outside the production dispatch path. The test supplied no trust credentials to the production controller and obtained no user confirmation.

In [field.json](evidence/field.json), `confirmed=true` denotes a fixed test plan and `phase=delivered` marks the end of workflow verification. Both `gates.hooks` and `gates.persistent` remain `unknown`. This archive predates later assignment columns and instruction IDs. Current regression tests cover those additions.

The [field archive](evidence/field/) contains 13 work files, four final copies and one deliberately altered copy. For `[2, 8, 2, 4]`, [P01-C-1](evidence/field/work/P01-C-1/summary.json) reports count 4, sum 16, mean 4 and median 3. The [offline verifier](../tools/verify_evidence.py) checks eight core JSON logs against a canonical digest and checks file bytes, agent timelines and dashboard samples. It never executes archived code. Its checks establish internal consistency without an external signature.

## English edition and checksums

The English edition translates plan text, agent reports, dashboard labels, diagnostics, manual calculations, verification notes and archived skill responses. It retains run identifiers, timestamps, counts, classifications, gate states and native traces. Message lengths and skill, host and storage fingerprints in the probes still describe the original runs. Translating the archive did not rerun the host experiments.

The [dashboard](evidence/live-review.png), [UI fixture](evidence/browser-ui-fixture.png) and [plan](evidence/plan.png) are new English illustrations from local fixtures. The original browser measurements remain in the JSON logs. The screenshot hash in [plan-browser.json](evidence/plan-browser.json) identifies the original capture.

### Checksum history

The original archive passed verification before translation. The English edition recalculates the plan fingerprint, manifest byte sizes and hashes, checkpoint entries, hashes embedded in review notes, and both hashes in the rejection record. The final P02 and P03 copies match their respective work files byte for byte. The first release still contains a deliberately altered P03 copy. The Python scripts, numeric inputs and result JSON files are unchanged.

The verifier pins the SHA-256 of the eight logs as a single JSON object keyed by file stem. Both editions use sorted keys, unescaped Unicode, UTF-8 and compact separators. The same canonical representation applies to the plan.

| Record | Original SHA-256 | English edition SHA-256 |
| --- | --- | --- |
| Eight logs | `ba94dc21670a4d3fc6f7bf8348f3134d81c22867c51e6027adf07d35c78a92bc` | `f0b6222f2e67e36923e5619dfb0388d3f60f2adbbab493b9453e35d8ebb1777b` |
| Field plan | `6bb51fd93aaec55fbd548f1ec76da44d41bf08b3a49a4fe9a76d644f436d2ac4` | `3767fd6914d46d1dff87639a0dbe9939ff3bd3acdf560696893d20561e56f0b7` |
| P02-A-1 reference, 567 to 632 bytes | `7f9fd6b5af51dae35bac8fddc389f9ca463854bc629ce816f329766aea53d87d` | `a362fd706070cf093b61c7ba167aa8b7cecb3ce6e1ff8a340a0824100f4f7659` |
| P03-A-1 checkpoint, 176 bytes in both editions | `98b4f7ce6a6f8c1242d15b71a9b0805a6a614e19e563b6aa74d7cf11e23658f2` | `faccea09c83b72c8881a0238794677cf0421db2e4046737b4dbcc7eda61f6e22` |
| P03-A-2 review, 882 to 969 bytes | `a899dae72aa20f39781bbf0089a11bbbcc71e3df49447c2ff381684763f66831` | `d5a68db2b3950d2a76cb01108c916f216d223de48743a234d992970acc93945e` |
| First release's altered review, 944 to 1,050 bytes | `9f9620a865b69d12429be2356f5adb162cc81afaaeb5def898ee15e86e8a9158` | `bb32a89e0cc2a34094b716e39f70450fa2f92932d3ae7e9cbb273b62a7d10d3a` |
| P03-A-3 review, 1,676 to 1,796 bytes | `9c856cfc402ffadb5da8284de29a078df46e25d8c8dc2042b770a4c63a2822a9` | `1e0dcbf421b97ac3356246389e0f919364fabe2573086eb2d22e4770c2942ac2` |

## Regression coverage

The first review added `tests/test_review_*.py` and the second added `tests/test_r2_*.py`. Both exercise behavior in temporary directories. Batch registration has separate coverage in `tests/test_batch*.py`. The original review kept `REVIEW.md`, `replay.py` and `results.json` alongside the archive.

| Tests | Checks |
| --- | --- |
| [State](../tests/test_model.py), [quality](../tests/test_quality.py) | Invalid dependencies, stale versions, missing receipts, fallback after a merge degrades quality, affected downstream tasks and custom delivery changes |
| [Controls](../tests/test_controls.py), [adversarial timing](../tests/test_adversarial.py), [workflow](../tests/test_runtime.py) | Simulated host with real disk and HTTP. Covers out-of-order registration, previous lead threads, late stops, expired permissions, conflicting readbacks, recovery and cancellation. |
| [Scheduling](../tests/test_scheduling.py) | Twelve dependency graphs with fixed seeds and simulated file evidence. Seven real processes competed for three reservations without duplicates or overbooking. |
| [Mixed dispatch](../tests/test_reuse.py) | Six synthetic host events used real SQLite and HTTP. In-memory tests separately enumerated 560 valid orderings for each of two collaboration interfaces and checked ticket ownership for two new threads and one reused thread. |
| [Dashboard](../tests/test_board.py), [discovery](../tests/test_discovery.py), [dependency graph](../tests/test_diagram.py) | Address and access restrictions, server restarts, tool and limit detection, rendering and content escaping |
| [Hooks](../tests/test_hooks.py), [installation](../tests/test_install.py), [archive](../tests/test_evidence.py), [release](../tests/test_package.py) | Trust detection, command replay, backup and rollback, archive tampering, extraction and installation |

### Cross-version checks

On Windows, Python 3.11 initially missed an executable specified without its extension. In a separate incident, a reader held `board.url` during dashboard shutdown. The fixes check candidates against a restricted `PATHEXT` list, check the server token before deleting the marker and retry brief sharing conflicts. Python 3.11 then completed five additional dashboard runs of 11 tests each, including two-process contention, forced termination and restart. The three-version totals above count the common suite once per version and exclude those extra runs.

### Checks after cross-review

The simulated host tests verified that forward and reverse listings of a strictly serial plan produce the same dependency layers. A plan that starts serially and later branches cannot run entirely locally. Windows multiline confirmation uses the original page bytes and rejects changed line endings. A terminal draft retains its fingerprint after first binding and resumption.

A started child thread cannot switch to local execution. A submitted thread that has yet to stop cannot be reused immediately, and a revision cannot clear an outstanding receipt check. Cancellation checks each independent reason for stopping work without manufacturing native receipts.

## Rerun locally

After extracting the release, open a terminal at its root.

```powershell
python -B -X utf8 -m unittest discover -s tests -v
python -B tools/verify_evidence.py --json
python -B tools/smoke.py
```

Host discovery and command replay require explicit opt-in. With Codex CLI and PowerShell 7 installed, use a separate terminal to run these checks and test refusal in a new project. These checks inspect installation state and replay commands without starting model turns.

```powershell
$env:SWARM_IT_TEST_CODEX = '1'
$env:SWARM_IT_TEST_HOOK_REPLAY = '1'
python -B -X utf8 -m unittest discover -s tests -v
python -B tools/smoke.py --with-host
```

The top-level `ok` from `smoke.py` indicates only that its assertions passed. For `--with-host`, inspect `registration.ok`, `gate_issues` and `denied_reservation` separately. An unbound terminal also reports a missing main session.

Browser tests require Python Playwright and an available Chromium, Chrome or Edge. Use fresh output paths. Since the second review, the storage report and browser outputs stop at a file name collision. They create files individually and exclusively. If a write fails partway through, keep the partial output for diagnosis and retry in a new directory.

```powershell
python -B tests/browser_board.py --out .lab/browser-local
python -B tests/browser_diagram.py --out .lab/diagram-local
python -B tests/test_store.py --evidence .lab/store-local.json
```

### Live conversation probes

**These commands use the signed-in account and consume model quota.** Run them only with permission. Use fresh paths and keep the client's permissions and trust settings unchanged. Set `$Project` to a separate project with the skill already installed as documented. The activation probe saves model responses. Check for personal information before publication.

```powershell
python -B tools/native_probe.py --run-live --output .lab/new-native
python -B tools/interruption_probe.py --run-live --output .lab/new-interrupt
python -B tools/restart_probe.py --run-live --output .lab/new-restart
python -B tools/activation_probe.py --run-live --root $Project --instructions-only --output .lab/new-skill.json
```

Model behavior and versions can change. Review actual child thread IDs, overlapping time intervals, interaction order, compaction events and recall results. A successful exit alone cannot establish these observations. See [HANDOFF.md](../HANDOFF.md) for manual acceptance in a trusted project.
