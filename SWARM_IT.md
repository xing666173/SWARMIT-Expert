# SWARM_IT V3.1 design and 0.3 release candidate addendum

This edition incorporates the requirements of December 18, 2026 for at least eight subagents, optional clarification, and communication. The [V3.1 diagram](design.png) preserves the earlier design for comparison. Follow this document and the [interaction specification](docs/interaction.md) for formal runs.

**Design the work first, then match local tools to each subtask.** Run independent work in parallel wherever possible. Even a single deliverable can benefit from several independent approaches. Have subagents produce separate drafts, then choose the best or combine their strengths.

## 01 Turn requirements into assignments

When accepting or resuming a task, first check the four primary records and all required hooks. Look for independent pieces of work and consider whether it is worth exploring several ways to solve the same problem. Every formal run requires at least eight distinct native subagents. Dependencies determine the order of work. If there are too few separate subtasks, commission independent drafts of the same task. Apply the same criteria to all drafts, then choose a winner or merge and recheck the result.

### Two kinds of skills

| Stage | Lead agent's responsibility | Output |
| --- | --- | --- |
| Plan the overall task | Use Superpowers' brainstorming skill or a planning skill that better fits the domain. Define the goal, break down the work, map dependencies, and identify both independent tasks and alternative approaches. | Tasks, dependencies, deliverables, and initial acceptance criteria |
| Choose tools for each subtask | Find local skills, plugins, or tool combinations for each deliverable. Check inputs, outputs, runtime dependencies, permissions, and ways to verify the results. | Tools for each task, reasons for choosing them, output format, and verification method |

For example, a product launch might need a 3D model, a promotional animation, a poster, and a website. First decide which assets they will share, then choose tools for each deliverable.

| Subtask | Local tools to consider first | What to check |
| --- | --- | --- |
| 3D modeling | Blender skills or plugins | Whether downstream tasks can use the dimensions, materials, and export format |
| Programmatic animation | Remotion skills or plugins | Aspect ratio, duration, keyframe timing, and successful rendering |
| Poster design | canvas-design or another graphic design tool | Required text, composition, dimensions, and export quality |
| Web design | Taste Skill (design-taste-frontend) or a similar front-end design tool | Information hierarchy, responsive layout, and appearance in a real browser |

These tools are examples. Prefer tools verified locally and look for alternatives when necessary. If a substitution changes an agreed format, quality level, or schedule, explain the difference and ask the user to confirm the revised arrangement.

### Clarification and confirmation

1. **Clarify only when needed.** If the goal, constraints, and acceptance criteria are clear, proceed directly to the diagram. Ask the user only about consequential questions you cannot resolve independently. The `grill-me` skill is optional. If it is unavailable, skip installation and the interview. Revise affected tasks when new details change the breakdown or tool choices.
2. **Use archify to draw the architecture.** Show the final requirements, assignments, tools, dependencies, parallel work, planned variants, review process, and integration steps.
3. **Get the user's confirmation.** Revisit the design steps affected by feedback and redraw the diagram. Once the user confirms the plan, enter the requirement IDs, diagram version, and terms of confirmation in `task_plan.md`. Wait for confirmation before dispatch.

## 02 Four primary records and hooks

| File | What it records | When to update it |
| --- | --- | --- |
| `task_plan.md` | What the user confirmed, who owns each assignment, and how to check acceptance | Clarification, confirmation, changes of scope, and phase transitions |
| `findings.md` | Evidence, constraints, and assumptions that still need testing | New evidence, trade-offs, or conflicts |
| `progress.md` | Completed work, verification steps, and the point from which to resume | Checkpoints, corrections, pauses, resumption, and rechecks |
| `subExcel.md` | Who owns each variant, tools in use, and which version was chosen and why | Dispatch, correction, comparison, merging, and rechecks |

The first three records come from the original workflow. SWARM_IT adds the fourth as a Markdown table. Subagents keep outputs and evidence in their own working directories and report to the lead. The lead alone updates the four records and refreshes the board by task ID to prevent concurrent edits to the same table.

Each row of `subExcel.md` represents one task ID and variant ID. Record the requirement ID, confirmed version, agent, tools, dependencies, directory, status, checkpoints, deviations, instructions and acknowledgments, round, evidence, and review outcome. Keep the task ID when reassigning work. Give a merged draft its own row, identify its sources, and preserve the history in `progress.md`.

### Messages and handoffs

- For peer feedback on interfaces, declare both sides in `peers` on the diagram. Link only active rounds of the current version. Keep competing variants independent. Downstream tasks receive only the selected versions of their declared `depends` inputs.
- Register important messages before notifying the recipient through an available native tool. Recipients verify the file and its hash, then personally acknowledge receipt or record a specific reason for rejection. The lead links rejection, correction, the sender's own acknowledgment, and the recheck by ID. Close the original rejection only after the recipient accepts a new revision.
- Earlier rounds cannot acknowledge messages on behalf of later ones. Hold submissions affected by an open handoff while other work continues. When work stops, verify which tasks are affected.

### Verifying hook registration and execution

| Stage | Required checks |
| --- | --- |
| Intake or resumption | All four files must be present, readable, writable, and associated with the same task. Check that each required hook is registered, enabled, and trusted. Pause dispatch if anything is missing, then repair and recheck. |
| Event and readback | Check each event separately. Verify access to the latest contents of all four files and detection of state changes in `subExcel.md`. Mark events that have yet to occur as pending. Configuration alone cannot establish success. |
| Dispatch and execution | Check the confirmed version and assignments before dispatch. Read back the latest instructions and task status as work progresses. If a hook fails, save progress and pause dispatch and merging. |
| Context compaction and recovery | Save a checkpoint before compaction. After recovery, read back the requirements version, unfinished work, and outstanding corrections to prevent obsolete instructions from taking effect again. |
| Stop and delivery | When a subagent stops, its work still needs review. The lead checks review results, consistency of the four files, and hook operation before accepting and delivering the result. |

The design requires every mandatory hook to be registered and to fire correctly. Use preflight results to assess coverage before initial dispatch, then inspect actual readbacks as events occur. For events that occur only after a subagent starts, first check registration and any prior verification records, then verify execution at the first occurrence.

## 03 Persistent mode and lead agent supervision

**Persistent mode must be on for the lead agent before the first dispatch and remain on through final delivery.** If it is off, pause and notify the user. When its state cannot be read reliably, ask the user to confirm that it is enabled for the current session. If it turns off or the status becomes invalid, save a checkpoint, pause dispatch and merging, and ask active agents to pause at safe checkpoints. After resuming, reread all four records and repeat the checks before proceeding.

### Launch as many subagents as possible

**Once the multi-agent workflow starts, the lead must launch as many subagents as possible and keep assigning work throughout execution.** Eight is the minimum. Use additional slots whenever suitable work is ready. If capacity is limited, dispatch in batches and record the distinct participant count separately from peak concurrency. Assign ready, independent work immediately whenever a slot is free. Saving calls or waiting for unrelated tasks to finish does not justify keeping slots idle.

- **Initial dispatch.** Launch all parallel work together until either the available slots or the ready tasks run out. Several agents may independently explore approaches to the same task under identical criteria.
- **Ongoing dispatch.** Check the queue immediately whenever work finishes, a dependency clears, or a slot opens. Once all independent tasks have owners, look for alternative approaches worth comparing.
- **Check utilization.** If free slots and unassigned work remain, the lead must identify the particular obstacle, such as a missing input, a write conflict, or pending user confirmation. Dispatch immediately when the obstacle clears.

Record original values before making any temporary changes to concurrency settings. Restore the settings after delivery or cancellation. Necessary exploration, verification, and rework take priority over saving calls.

| Parallel strategy | When to use it | How to assign work |
| --- | --- | --- |
| Separate subtasks | Outputs can be produced independently | Give each agent a task. While one builds the model, others can plan the animation timeline and poster layout. Only the final render needs to wait for the model. |
| Multiple variants of one task | Several viable approaches differ in quality, style, or effect | For example, give A and B the same requirements, inputs, and acceptance criteria. Have them work independently in separate directories, use different approaches, and submit separately. |
| Both strategies | Only some tasks in the project merit competing drafts | Have two agents prepare posters while the rest of the project proceeds. Release a poster to dependent tasks once a version has been selected. |

**One task may have several agents.** Two is just an example. Adjust the number to reflect meaningful differences between proposals and prevent agents from editing the same file. Check persistent mode and the confirmed plan version before initial assignments, subsequent assignments, and rework.

### Four responsibilities of the lead agent

These responsibilities retain their original numbering. Duties ① and ② run together from the first dispatch onward. Duty ③ starts as each result arrives. Duty ④ applies whenever execution or review reveals a deviation.

#### ① Show the user a live board

**When dispatching the first assignments, the lead must show the user a live board that remains available throughout the run.** List every subagent, its subtask, and its variant. Update the same page automatically so the user can follow progress without asking for updates, refreshing manually, or opening Markdown files.

| Board area | Required information |
| --- | --- |
| One row per subagent | Agent ID, task name, variant ID, current status, completed and total checkpoints, time of last report, and next step |
| Expanded task details | Requirements, dependencies, current outputs and evidence, reasons for blocking, corrective instructions, worker acknowledgments, and recheck results |
| Changes over time | Automatically reflect new assignments, additional dispatches, blocks, corrections, reassignments, submissions, integration, rework, and final acceptance. Keep completed and reassigned work traceable. |

The lead updates `subExcel.md` after each report, and the board synchronizes automatically. If a task has no measurable checkpoints, show its actual stage. When a report goes stale, show its last update time and flag it for verification. Never invent progress. Keep the latest status of every agent visible through final delivery.

**Board acceptance test.** Leave the page open while a subagent moves from running to blocked, then to correcting and awaiting recheck. The same row should update at each transition without user action, and the user should be able to inspect the reason for every change.

#### ② Supervise parallel work continuously

Track each subagent's intermediate outputs, checkpoints, latest report, and dependencies. Compare the report with the actual work. Follow up immediately on timeouts, blocks, and conflicts. Assign extra help or reassign work when necessary. Keep other tasks running in parallel and continue supervision through integration and rework.

#### ③ Collect results and own the final merge

As each submission arrives, take over its artifacts, supporting evidence, and outstanding issues. Apply the same criteria to variants of a task, choose the strongest or combine their strengths, recheck the selected version, and integrate results across tasks. Return deficient work to the original agent or reassign it. Preserve accepted work and recheck affected downstream tasks. Follow the review and merge procedure in section 04.

#### ④ Correct deviations from the original requirements as they arise

During execution, compare the work with the user's original requirements and latest explicitly confirmed version. Intervene as soon as a deviation appears. Show the corrective instruction, acknowledgment, and recheck result on the board as they arrive.

Check the first reviewable artifact, every critical interface change, dependency handoff, and block, and the work just before submission. Trace each requirement ID to the confirmed requirement and then to the current evidence. A progress report alone is insufficient.

- **Work meets the requirement.** Update progress and the next checkpoint. Begin review when all agreed variants have arrived.
- **Local deviation.** Identify the deviation, what to keep, how to correct it, and how to recheck it. The worker acknowledges the instruction, makes the correction, and submits fresh evidence. Unrelated tasks continue in parallel.
- **Other tasks are affected.** Pause downstream tasks that rely on the incorrect result. Recheck the interface after the fix before allowing those tasks to proceed.
- **Confirmed requirements or arrangements would change.** Update the task design and tool choices, redraw the diagram with archify, and obtain the user's confirmation of the new version. The lead must never change the acceptance criteria unilaterally to make a result pass.

## 04 Choose or merge variants of one task

1. **Check mandatory requirements first.** Compare content, format, interfaces, and restrictions against the same confirmed requirements, even when only one variant exists. Withhold any version that fails.
2. **Compare actual results.** Use the user's priorities and evidence that reviewers can check. Adopt a clear winner directly. If none passes, identify the failures and return or reassign the work.
3. **Merge complementary strengths.** Assign one integrator to build on the selected version. Keep the originals and record provenance. Independently recheck the merged version against the original criteria and compare it with the best individual draft. If the merge performs worse, retain the best passing draft.
4. **Release one explicit version downstream.** Record the choice and rationale in `subExcel.md` and the verification process in `progress.md`. Mark other variants as unselected so they are not repeatedly dispatched as unfinished work.

### Example of two agents designing a poster for the same event

Both agents receive identical copy, product assets, dimensions, and acceptance criteria. Suppose A makes the product stand out while B makes the date, venue, and registration details easier to find. The lead can combine A's main image with B's information layout to produce C.

| Task and variant | Owner | Approach | Sample review note |
| --- | --- | --- | --- |
| P01-A | Agent A | A large product photo anchors the design | Keep the main image |
| P01-B | Agent B | The headline and schedule guide the reading order | Keep the layout for the time, venue, and registration details |
| P01-C | Assigned integrator | Main image from A, information layout from B | Awaiting recheck. Verify copy, thumbnail legibility, and visibility of the main image |

### Rework after the lead takes over

The lead acts as integrator. After integration, check the entire user-visible result against each confirmed requirement. Preserve passing work, record evidence of failures, and return failed items to the original agent or reassign them. Recheck the subtask, repeat integration, and run regression checks on the affected parts. If failures recur, investigate root causes, task boundaries, and interfaces before deciding whether to change agents or approaches.

## 05 Delivery criteria

- At least eight distinct native subagents have submitted real work for the current confirmed version, with independent rechecks on record. The lead, unused reservations, and duplicate threads add nothing to the count. All important messages and corrections have been resolved.
- Every requirement in the user-confirmed version has a verifiable result.
- Every required task has exactly one accepted version. All deviations are resolved, rework has been rechecked, and every affected downstream task has been covered.
- All four primary records agree and the required hooks have passed their applicable checks. After delivery, restore settings changed temporarily for this run.

## Design references

- [The original planning-with-files records](https://github.com/OthmanAdi/planning-with-files/blob/master/README.md)
- [Codex hooks and trust](https://learn.chatgpt.com/docs/hooks)
- [Persistent mode](https://learn.chatgpt.com/docs/long-running-work?surface=app)
- [Subagent concurrency settings](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- [When to use canvas-design](https://github.com/anthropics/skills/blob/main/skills/canvas-design/SKILL.md)
- [Front-end design with Taste Skill](https://github.com/Leonxlnx/taste-skill)
