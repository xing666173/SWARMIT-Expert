# SWARM_IT architecture

This page describes the `0.1.0+review.2` project baseline. The [user-level architecture](user-scope.md) covers the entry points, dual indexes, separate state, and authorization boundaries added in `0.2.0+user.1`. The design draws on the [V3.1 specification](../SWARM_IT.md), [supplementary notes](../SWARM_IT_Notes.md), and [design diagram](../design.png). The following diagram shows control and data flow. Each planned run also has its own HTML/SVG diagram, as shown in this [illustrative example](evidence/plan.png).

```text
User request  -->  Codex main agent  <--  Project skill, guides, host signals
                       |     |
                       |     +-- Native tools to create, interact, wait,
                       |         interrupt, and assign follow-up work
                       |             |
                       |        Native worker threads --> Files and evidence
                       |             |
                       v             v Limited reports
                   swarm.py --> controller / model / quality
                                     |
Trusted Codex hooks --> runtime --> Store --> SQLite transactions, receipts,
                                     |       and archived plan versions
                                     +--> Four Markdown records and plan diagram
                                     +--> Read-only local HTTP --> Live dashboard
```

## Roles and trust boundaries

| Participant | Authority and evidence |
| --- | --- |
| User | Decides whether to trust the project and individual commands. Confirms the final diagram and assignments. Can request revision, pause, or cancellation. |
| Codex main agent | Chooses a planning method, checks tools for each subtask, asks about unresolved decisions, and uses the collaboration tools the host actually exposes. Publishes the dashboard, monitors native state and task evidence, integrates results, corrects deviations, and verifies revisions. |
| Worker | Receives one round and designated read-only inputs. Places files in a separate directory and reports only on its own round through the coordinator. Other operations belong to the main agent, which can record ordinary progress after checking it. Only the bound worker can submit formal results. |
| Python coordinator | Validates requirement coverage, dependency graphs, capacity, versions, receipts, and files. Serializes control operations and concurrent reports. It cannot infer user intent, assess semantic quality, or call native desktop agents on its own. |
| Local App Server | For `doctor` and critical operations, a separate process requests only initialization, `hooks/list`, and `skills/list` to check installation paths, commands, synchronous execution, and trust. This process cannot establish whether the current session has loaded the handlers. |
| Browser | The read-only service listens only on `127.0.0.1` with a random 192-bit viewing token in the URL. It offers no directory browsing, arbitrary downloads, or write API. The browser reads this run's data under the same-origin policy. Keep the URL private because it grants local viewing access. |

The runtime uses only the Python standard library. The separate `install.py` entry point writes to the specified target only with explicit `--apply`. The package, project hooks, and installation manifest are cross-checked. Hook commands use isolated Python to verify the script tree digest before loading code. Changes to scripts or the interpreter require reinstallation and manual review.

## Stages and invariants

1. **Intake and planning.** `intake` saves the original goal and creates the four records. Unknown capacity is 0 and no assignment diagram exists yet. `discover --phase plan` searches for a planning method. `--phase task` checks plugins, dependencies, and alternatives for each deliverable. Draw the diagram directly if requirements are clear. Ask targeted questions only about ambiguities that affect delivery or acceptance. The grill-me skill is optional. `revise` requires a new version ID and an acyclic task graph covering every requirement. Use `init` directly for a complete plan.
2. **Confirmation.** `plan.html` presents the diagram called for by the archify step. `confirm` checks both the full plan's SHA-256 fingerprint and the page awaiting confirmation, then records evidence of the user's decision. Changes to assignments, format, or criteria require a new diagram and confirmation. Use `plans` for version history.
3. **Dispatch.** `preflight` checks the current confirmed version, capacity, persistent mode, dashboard, registrations, and receipts. Under a write lock, `reserve --slots N` reserves separate rounds against available slots. In-flight work and host limits also constrain concurrency. Fill one slot at a time, prioritizing tasks with fewer active rounds. Break ties by the number of variants already covered, then by original plan order. Version 0.3 requires at least eight distinct native subagents per formal run. For indivisible tasks, use independent drafts in separate directories. See [communication and corrections](interaction.md).
4. **Registration and supervision.** Even unstarted reservations consume capacity. Each recognized creation or follow-up call takes a slot at `PreToolUse`. An initial start requires a matching creation permit, `SubagentStart`, and `identify`. For out-of-order reports, match by identity and move the permit timestamp and sequence with it. Waking an old agent with an ordinary message requires an unused reservation, the original thread's start receipt, and the previous round's stop receipt. `watch` runs once. The main agent reruns it on messages and dependency changes and before and after waiting. Derive progress from checkpoints, real reports, and files. Flag timeouts for verification.
5. **Corrections.** Record the instruction with `correct`. The main agent separately sends a native message. The worker acknowledges each correction with `report <round> --ack-id C1 --ack "Acknowledgement"` and supplies current work and next steps. Open acknowledgements and blockers prevent submission. The main agent checks files and records acknowledgements and independent review. A failed submission goes to a new round through `retry`. For an invalid merged draft already in progress, notify the worker to stop and verify the stop before archiving it.
6. **Comparison and integration.** Each candidate requires submission and independent review. On failure, reassign the work or select another passing candidate. If a planned route failed to start, dispatch it again or revise the plan. `merge` adds a candidate and preserves source references. Adopt a merge only if it improves on the best passing individual version. `select` publishes a single result. Trace upstream and original merge fingerprints before dispatch, submission, and integration. Keep independent branches moving when a local input becomes invalid.
7. **Overall acceptance.** `integrate` copies files to a new directory and compares their bytes. `assemble` registers custom deliverables under `_final/` and clears previous overall conclusions. `accept` records evidence by requirement. `rework` invalidates the failed item and its transitive dependents while preserving unrelated branches. `deliver` rechecks evidence, sources, stop receipts for reviewed rounds, and restoration of settings. Before cancellation, stop in-flight work and restore temporary changes. Both terminal states preserve history.

## Native permits and out-of-order reports

`reserve` records the reservation sequence. `PreToolUse` records the permit sequence and directories unavailable at that point. Transaction sequences link `SubagentStart` and `SubagentStop` receipts. The first stop evidence for an earlier round is kept separately. Takeover clears previous start receipts and uses run history to detect duplicate start notifications. Historical short IDs help rule out duplicates and cannot authorize new dispatch.

An individual `start` can adjust only unbound slots. Prefer `start --also` once every valid reservation has an explicit native permit, an identity, and the required receipts. The program matches permits on one side with tasks associated with actual identities on the other. It uses augmenting paths to find a one-to-one match subject to reservation timing, directory availability, and start and stop sequences. If no match exists, the batch rolls back. Message wake-ups, bound work, and unknown identities are excluded. A single follow-up can declare a message wake-up or an explicit native permit. When several older threads, blank reservations, and follow-up permits coexist, the program rejects ambiguous registrations that omit the method.

If a merge source fails review, the coordinator records when an unregistered merged candidate holding a permit first became invalid. Notify the worker to stop immediately. The reservation still occupies a slot. Other valid branches can reclaim a misplaced receipt only while that candidate remains unarchived, the record predates the first invalidation, and reservation, directory, permit, and start constraints hold. After stop verification and archival, the coordinator no longer infers historical identities for unregistered work.

## Storage, readback, and failures

`.swarm-it/control.sqlite3` stores full run state, checksums, record digests, archived plans, and event receipts for the current scope. At runtime, the SHA-256 digest of a local Codex thread ID binds the run to one controller. `CODEX_SESSION_ID` helps verify worker thread ownership. These identifiers coordinate participants. A local user with permission to change the database or process environment directly can bypass these checks.

`BEGIN IMMEDIATE` serializes writes. Use `--expect <seq>` to guard against operating on an old snapshot. A commit first sets `dirty`. Under lock, the program then writes temporary files, flushes them to disk, and replaces records one by one. It clears the flag only after verifying that all four records reflect the same generation. Text editors may briefly see mixed generations. Automated readers should use `verify` and `status`. The dashboard refuses to publish an unsynchronized generation.

Control commands check authority, the expected sequence, and operation-specific conditions before repairing interrupted writes. If a subsequent writer gets ahead after a commit, the original writer cannot publish a newer version on behalf of a new controller. Before rebuilding, the program checks all records and backs up conflicts. It compares the originals with the verified bytes again after flushing temporary files and before every retry after a sharing violation. Automatic callbacks and workers cannot take over external edits. Editors and the program share no common file lock. Avoid editing during the interval between the last check and replacement.

| File | Contents |
| --- | --- |
| `task_plan.md` | Original goal, current plan, version fingerprint, confirmation evidence, requirements, assignees, and final acceptance |
| `findings.md` | Evidence for tool choices, clarifications, constraints, findings, and selection decisions |
| `progress.md` | Current checkpoints and UTC history, including corrections, reassignments, comparisons, and integration |
| `subExcel.md` | One row per task, variant, and round with directory, evidence, instructions, acknowledgements, review, and sources |

After a process interruption, `verify` can rebuild incomplete records. When external edits conflict, examine the content first and use `recover --preserve` to save copies of the differences. If the control database remains writable, a separate entry records readback failure and invalidates the main thread's pre-tool and post-tool receipts. The next successful write logs the failure in progress and pauses the run. A new main thread taking over clears receipts tied to old authority and retains historical stop evidence. See the [hook guide](../skills/swarm-it/references/hooks.md).

If neither the main transaction nor the failure log can write, the callback tries to leave a zero-byte marker in `.swarm-it/hook-failures/` in a project with existing records. A session digest separates directories. File names identify only the run scope, failure type, and a random ID. Reads show the block. A write transaction invalidates old receipts, records the pause, and stores the marker digest in `hook_marker_acks`. Files are removed after commit. A rollback leaves the block in force. An acknowledged marker awaiting cleanup cannot trigger another pause. A new binding does not inherit preexisting unattributed markers.

After committing a permit, the callback for the main agent's native dispatch rechecks the current identity, permit sequence, gates, main thread readback, and dashboard. A concurrent report or use of the last slot alone leaves the permit valid. The callback blocks dispatch if a new failure, pause, or binding change invalidates the permit. If a reservation was committed but execution is uncertain, a person must verify that work has stopped.

The `trigger` fields before and after main thread compaction identify the trigger type. Local evidence of a pair requires matching types in the correct order and a post-compaction readback from the main session. Legacy records missing both types retain a prompt for verification. A separate `hook_session_faults` table records whether readback failure obscured an interruption, session change, or completed compaction. A later ordinary tool fault cannot overwrite this critical event. The coordinator evaluates main and worker threads separately.

After scanning files, `watch` rechecks the current commit, the four records, and gates. If another transaction commits, it rereads at most once. If the snapshot no longer applies, `state_changed` distinguishes stale state from gate failure. Recommendations after a successful write must never trigger an automatic rewrite. To check the current service, the dashboard uses a `HEAD` response scoped to the directory, random path, and run ID. This avoids false offline reports from truncated reads.

## Stopping, revision, and cancellation

A worker can submit before its turn ends. `missing_stops` checks dispatch time, sequence, and identity for each round, including unreviewed and historical rounds. Verify that earlier work ended before revising a plan or unbinding early. Workers paused at a safe checkpoint are still in flight. After abnormal interruption, record evidence with `stop`, preserve the round's files, and dispatch a replacement. A thread without a native stop receipt cannot be reused. If the user cancels, a submitted round missing a receipt can receive independent evidence of its stop. Record each such round separately. This evidence permits closure only. It cannot authorize further work or a passing review.

## Design decisions

| Original design | Problem | Decision and rationale | Evidence | User decision or remaining check |
| --- | --- | --- | --- | --- |
| Keep planning-with-files throughout and add a fourth table | The local version has patches. Modifying it would affect other work. Concurrent writes to four files are hard to recover. | Create a separate `swarm-it` package. Keep the three original record roles and generate all four from a single transaction. Preserve the original skill. | [Existing implementation](research/ecosystem.md) and [forced-exit tests](evidence/store.json) | Review the installation target before running. The original skill was untouched. |
| Keep clarification optional and still produce a diagram | The local clarification tool may dispatch early. Discovery found no matching diagram tool. | Ask only when needed. Generate deterministic local HTML/SVG without external services and link the confirmation fingerprint directly to the plan. | [Candidate research](research/discovery.md) and [browser checks](evidence/plan-browser.json) | Confirm the diagram and assignments for every live run. |
| Keep persistent mode enabled throughout | No stable public interface for general status reads was found. | The main agent records the current host signal or the user's confirmation for this session. Recheck after 15 minutes and pause sooner if the mode turns off. | [Protocol, source, and limitations](research/agents.md) | User confirmation is required without a reliable signal. The time limit is a conservative choice in this release. |
| Keep hooks effective throughout | Configuration alone cannot prove trust. Some events occur only after dispatch. | Check each directory, command, and trust state. Require pre-tool and post-tool receipts within five minutes. Check events as they occur. Unobserved events cannot count as passed. | [Live result without authorization](evidence/host-discovery.json) and [replay method](research/hooks.md) | The user decides whether to grant trust and checks actual readback. |
| Fill slots promptly and correct work in progress | Python cannot control the current desktop agent tree. Host events omit task progress. | The main agent makes native calls. The program provides scheduling advice, permits, evidence, and one-second polling. Stale reports have a separate flag. | [Concurrency](evidence/trace-compare.json), [intervention](evidence/trace-steer.json), and [dashboard](evidence/field-browser.json) | End-to-end verification in an authorized live session is still pending. |
| Restore temporary settings on delivery or cancellation | Writing user settings across platforms risks overwriting existing values. | Leave settings unchanged by default. The main agent restores and records any authorized external changes. Missing restoration records block closure. | [Control tests](../tests/test_controls.py) | Changing settings requires separate authorization. |
