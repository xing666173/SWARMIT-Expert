# SWARM_IT 0.3 data contract

The runtime requires only the Python 3.11+ standard library. Before installation, run `python -B skills/swarm-it/scripts/swarm.py` from the repository root. After a project installation, run `python -B .agents/skills/swarm-it/scripts/swarm.py` from the target project root. Place global options `--root <directory> --run <id>` before the subcommand. Ordinary commands emit UTF-8 JSON. Invalid input, a failed gate, or `ok=false` results in exit code 2. Check the state, supporting evidence, and actual deliverables together.

After verifying each item separately, the main agent can record a batch with `review KEY pass --evidence EVIDENCE --also KEY2 EVIDENCE2` or `select KEY --reason REASON --also KEY2 REASON2`. If any item fails validation, the entire operation rolls back. Record failed reviews separately. Use `--brief` before the subcommand to retain current rounds and pending items. Use the default format for full history.

## Plan input

A formal plan requires at least eight routes. Only distinct native threads that submit work and receive independent review by the main agent count toward the final minimum. A run can have fewer than eight concurrent slots. The `participation` field distinguishes registered participants, reviewed participants, peak concurrency over the run, and the number still needed. `init` and `revise` can save a draft below the minimum. `validate`, `confirm`, and `reserve` enforce it.

Tasks may optionally declare each other in `peers`. Each must have exactly one route and neither may depend on the other. Required inputs still come from `depends`. See [handoffs, rejection, and corrections](interaction.md).

Start with the [complete, valid JSON example](../skills/swarm-it/assets/plan.eight.json). Run `validate plan.json` for the normalized SHA-256 fingerprint. UTF-8 with a BOM is accepted. The validator rejects duplicate or extra fields, unknown or repeated references, dependency cycles, and requirements that no task covers.

| Object | Fields and constraints |
| --- | --- |
| Plan | `version`, `goal`, `planner`, `requirements`, `tasks`, and optional `clarifications`. The goal is limited to 16,000 characters. Requirements and tasks must be nonempty lists. If the requirements are clear, omit `clarifications` or supply an empty list. Record only actual clarifications. The fingerprint uses the fields as submitted. |
| Requirement | `id`, `text`, `acceptance`. Describe an observable result that meets the requirement. |
| Task | `id`, `title`, `requirements`, `depends`, `acceptance`, `variants`. List prerequisite task IDs in `depends`, or use `[]` for no dependencies. |
| Variant | `id`, `tool`, `reason`, `checks`. If the checkpoint list is empty, the dashboard shows only the stage. |

IDs are 1 to 48 ASCII characters drawn from letters, digits, periods, underscores, and hyphens. Begin with a letter or digit, avoid a trailing period, and exclude reserved Windows device names. Duplicate checks within a group ignore case. References must match exactly. Give each revised plan a distinct version ID. The task, variant, and round form a unique key such as `P01-A-1`.

## State and writes

- `intake` records the original request and creates the four records. Capacity starts at 0 and there is no task diagram yet. `revise` or a direct `init` produces a `draft`. `confirm` requires the full current fingerprint, explicit user confirmation, and supporting evidence. Every revision invalidates the previous confirmation.
- `phase` can be `intake`, `draft`, `active`, `paused`, `integrating`, `delivered`, or `cancelled`. The last two are terminal. `plans` lists earlier designs. `status` returns the current run and all rounds. Timestamps such as `updated_at` use timezone-aware UTC.
- `seq` orders committed state changes for a run. On an existing run, place `--expect <seq>` before a control subcommand to guard against stale state. If the sequence is stale, reread the state. A receipt may leave `seq` unchanged. `verify` checks the four records. `receipts` lists the latest readback summaries and counts by event and subject. Use [verify_host.py](../tools/verify_host.py) for strictly read-only checks.
- `watch` returns one set of scheduling recommendations. `dependency_ready` reflects dependencies. `ready` also accounts for free slots and known gate status. `queued` means waiting for capacity. `checks` alerts the main agent to anomalies. Both `preflight` and `reserve` recheck the environment. `reserve` produces dispatch instructions with acceptance criteria, tools, inputs, and a separate working directory. The main agent makes the native calls.
- If another write commits during plan page verification, `watch` and `verify` normally reread once. If changes continue, `--expect` was specified, or a recovery backup already exists, they return `state_changed=true`. In this case, `watch` clears recommendations and `verify` returns `ok=false` with an empty `verified` list. Preserve the backup and reread state and check results.
- If another update arrives while `init`, `revise`, `confirm`, or `bind` prepares its post-commit summary, the response keeps the original commit's `seq` and fingerprint and omits the plan link. The link is also withheld if the sequence cannot be verified after commit. Reread `status` and `verify`. Do not automatically repeat a committed write.
- Use `start KEY AGENT --subject ID --also KEY2 AGENT2 ID2` to register all valid native reservations together. Repeat `--also` for more items. Each requires a distinct actual thread ID and an explicit permit. If any item cannot be matched, the whole batch remains unregistered. Register message-based follow-ups separately. A formal run requires native assignments and cannot substitute a serial local agent.
- For one native follow-up, supply `--subject ID`. Use `--via-message` for an ordinary message wake-up or `--via-followup` for an explicit permit. The flags are mutually exclusive. When empty reservations and explicit follow-up permits coexist, specify the method if multiple threads are reusable or an invalid merged candidate still holds a follow-up permit. Message wake-ups need an empty directory and cannot claim new stop receipts that arrived before registration.
- Use `stop KEY --not-started --reason <evidence>` only in the active phase. The main agent must independently confirm that the reservation never started, holds a creation permit, remains unregistered, and has an empty directory. Other threads' receipts can move only among pending registrations that satisfy permit and start ordering. Uncertainty blocks the operation. If a source becomes invalid during `active`, register the valid threads in that batch first. Then verify the invalid worker has stopped and record a normal `stop`. During `paused`, verify each retained reservation has stopped and record a normal `stop` for each before `resume`. Invalid merged candidates are archived automatically. Use `retry` only for valid tasks that still need work.

### Recovery and delivery checks

- `recover`, `bind`, `verify`, and `watch` check `--expect` before rebuilding records. `backup` identifies the first copy of conflicting data. If `backups` is also present, check each copy. `diagram_issue` indicates that the page or sequence needs separate verification. The post-commit summary temporarily leaves `diagram` empty. Consider recovery only after the latest sequence stabilizes and you confirm that the page differs or is missing. `verified` covers only the four records.
- `watch.checks` flags working directory conflicts and changes to registered deliverables. Include every file under `_final/` in the custom manifest. `progress.md` retains each custom file's path, length, and digest. On a retry after rework, `previous_sources_for_reference_only` points to earlier drafts. These references do not authorize their use as selected upstream inputs.
- After unbinding a terminal run, use `--run` to inspect historical receipts. At that point, `verify_host.py` counts them as `unattributed` and cannot verify the main session.

## Dashboard data

`board start` creates a randomized local URL. Every second the browser issues a GET request to the relative path `state`. [runtime.snapshot](../skills/swarm-it/scripts/swarm_it/runtime.py) reads a consistent snapshot. The page has no write API and treats all text as data. `HEAD state` checks the same snapshot, response type, and corresponding `X-Swarm-Run` value to detect directory mix-ups. This digest cannot authenticate a viewer.

| Field | Meaning |
| --- | --- |
| `id`, `seq`, `plan`, `fingerprint`, `confirmed` | Run and confirmed version. Staleness and gate freshness can change without a change to the sequence number. |
| `gates` | `hooks` can be `unknown/blocked/verified`. `persistent` can be `unknown/off/user/host`. The object also contains `board` and `issues`. The page cannot verify events that have yet to occur. |
| `rows` | Current and historical rounds. Each row contains `key`, `version`, `agent`, `directory`, `status`, `current`, `next`, `reported_at`, `blocker`, and `stale`. Fields may be empty before assignment or reporting. |
| Progress and corrections | `done/total` counts actual checkpoints only. `correct` returns `ack_id`. `corrections` stores each instruction, ID, acknowledgement, and review. Workers respond in order with `report --ack-id C1 --ack "Restatement of the instruction"`. |
| Evidence and selection | `artifacts` contains relative paths, sizes, and SHA-256 hashes. `evidence`, `review`, `history`, and `sources` record evidence, review, row history, and sources. `selected` maps each task ID to its sole selected round. `integration` and `acceptance` record integration and requirement-level acceptance. |

The page omits the copy of the original request, verbatim confirmation, discovery list, temporary settings, dispatch permits, and underlying identity fields. `events` shows only the latest 150 filtered events. Plans, agent display names, and artifact evidence can still contain sensitive information. View the dashboard locally and keep the URL private. See the [operations guide](../skills/swarm-it/references/operations.md) and [known limitations](limitations.md) for the full procedure and scope.
