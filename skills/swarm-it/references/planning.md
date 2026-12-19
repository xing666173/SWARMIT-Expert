# Planning, tool selection, and user confirmation

Use this guide only in the SWARM_IT workflow in Codex. The skills named here are examples. Prefer local capabilities you can verify for this task. If a skill is missing, follow the steps below independently. If you need to change an existing skill, first check its origin and license, then create a separately named copy. Leave the original files and configuration intact.

## Stage 1. Design the tasks

Plan directly when the requirements are clear. **Both grill-me and grilling are optional interview tools.** If they are absent, there is no need to find replacements, install skills, or run a separate interview.

Work in the initial workspace. The PowerShell examples use `$python`, `$cli`, and `$workspace` as verified during [intake and recovery](../SKILL.md#intake-and-recovery). Replace the example ID and goal. Skip `intake` if the run already exists.

```powershell
$skill = Split-Path -Parent (Split-Path -Parent $cli)
$base = @('-I', '-S', '-B', '-X', 'utf8', $cli, '--root', $workspace)
& $python @base --run demo intake --goal "Compute message delivery intervals offline and keep a reproducible script, data dictionary, samples, and independent verification report"
& $python @base --run demo verify
& $python @base discover "offline statistics task planning" --phase plan
```

1. Extract the use case, inputs, deliverables, constraints, unacceptable outcomes, and acceptance criteria for each item from the original request. Inspect existing materials and distinguish facts, inferences, and open questions.
2. Choose a planning method by comparing each candidate's domain coverage and verified track record. Check facts you can establish independently first. Ask the user only about significant ambiguities that could change the deliverable, permissions, or acceptance criteria. Explain your recommendation and its impact. If the user requests an interview, use an appropriate tool according to the host's invocation rules. Do not dispatch workers at this stage.
3. Record user conditions as requirements such as `R1` and identify tasks with IDs such as `P01`. List each task's inputs, outputs, checkpoints, and verification method. For every root run, plan for at least 8 distinct native subagents on the current confirmed version. Exclude the lead. The tasks must have at least 8 `variants` in total. Count actual participants by unique native thread.
4. Aim to start at least 8 workers together. If there are too few separate tasks, assign different approaches to the same problem. The [eight-solution plan](../assets/plan.single.json) has just one task, `P01`. Variants A-H compute the same median using methods such as standard library functions, sorting, and two heaps. Assign each to a different subagent in its own directory with the same inputs, interface, and acceptance criteria. Candidates must never inspect one another's work, and the lead must never relay competing drafts. The lead independently retests each solution and selects the best, or assigns one worker to combine their strengths. Retest the merge against the original criteria and compare it with the best individual solution.

### How to declare collaboration

In the [eight-worker plan](../assets/plan.eight.json), the plan uses task IDs. Actual exchanges use keys that include the variant and round, such as `P02-A-1`.

| Relationship | Plan and handoff |
| --- | --- |
| Peer review | P01 and P02 list one another in `peers`. This requires two different tasks with one variant each and no direct or indirect dependency between them. Specify what each will send, how to check it, and how to acknowledge it. Keep both active together until they have checked the data dictionary and samples against one another. Then each submits its own work. |
| Competing solutions | P03 variants A-E each create test data and implement the solution independently. Do not declare peer relationships. The lead applies the same criteria to select the best or retest a merge. Publish one version. |
| Required upstream inputs | P04 lists P01, P02, and P03 in `depends`. Dispatch it only once all three selections are final. Registering its start creates three handoffs automatically. The downstream worker verifies each source, file content, and digest and acknowledges each handoff. |

In this example, 7 workers are ready initially. The eighth, P04, needs the selected script and samples for verification. If another approach is worth pursuing in parallel, add it to the first group and assign P04 later. The total can exceed 8. Dependencies and host concurrency limits affect the starting order only. The cumulative minimum stays the same.

With 3 available slots, start P01, P02, and P03-A. Fill slots with P03-B through P03-E as they open. Start P04 as soon as all its upstream versions are selected. With just 1 slot, simultaneous peer review is impossible. Plan independent solutions that can run in batches or model genuine dependencies. Changing a confirmed arrangement requires a new diagram and confirmation. The lead still checks the evidence of what both workers sent, received, and acknowledged against the acceptance criteria.

## Stage 2. Find tools for each deliverable

Search separately for each task. Use specific formats, domain terms, or tool names. Try other terms and cross-check results against the tools, skills, and plugins exposed in this session.

```powershell
& $python @base discover "Python" --phase task --limit 12
& $python @base discover "JSON" --phase task --search-root .agents/skills
```

| Status | Interpretation |
| --- | --- |
| `available` | The capability is built in or an executable was found on PATH. Still check the version, environment permissions, and actual sample output. |
| `discovered` | Skill or plugin metadata was found. Check the source, namespace, host enablement, and permissions. A directory name alone cannot establish that it can run. |
| `manual` | The tool requires explicit invocation, or the search found no match and needs manual follow-up. Respect its invocation policy. |
| `missing` | A command or dependency mentioned in the compatibility text was absent from PATH. Check whether it is optional and look for alternatives. |

For name searches, `exact_name` means the entire query matches the candidate's full or short name, ignoring case. Distinguish identical names by `source`, namespace, and `version`. Skills bundled in plugins show their own version when available, otherwise the plugin version. If the plugin version is readable, the skill row also shows `plugin_version` so you can compare cached versions. If there is no exact match, search by deliverable before concluding anything about local installation. Ranking reflects keyword relevance. The first result may be unsuitable.

Inspect each item in `dependencies`. A status of `unknown` means compatibility requirements, MCP services, or apps, services, and hooks declared by the parent plugin still need verification. An empty list can reflect incomplete declarations. Compatibility text may mention both mandatory and optional tools. When a dependency is missing and invocation must be explicit, `status` shows `missing` and `reason` retains the restriction. Verify host policy and the required permissions before acting. Never run a script just because a search found it. Test tools only after confirming the source and authorization, using a minimal nonsensitive sample. Check the actual output against the acceptance criteria.

By default, discovery reads only the project's `.agents/skills`, `.codex/skills`, `skills`, and plugin directories, along with user skills and the Codex plugin cache. Repeat `--search-root` to replace the default metadata search locations with trusted local directories. PATH checks still run. The search limits depth and size, skips links and reparse points, and reads only common skill header, invocation policy, and plugin manifest fields. Check complex YAML, unusual paths, remote-only tools, and actual permissions with the host. Discovery never runs scripts, installs tools, or uploads materials.

Overlapping search roots count each physical entry once. Verify the source directory, plugin name, and version. Treat an unreadable invocation policy as `manual`. If dependencies are also missing, look for restrictions in the reason for `missing`. Discovery establishes only that metadata exists.

First check inputs, outputs, runtime dependencies, available permissions, data destinations, and verification methods. Then compare recent test evidence, quality, and cost. If nothing fits, suggest an alternative that meets the same criteria and explain the differences. For example, check a video plugin with a short sample to verify encoding, resolution, and duration. Put the tool and source in `tool`, selection rationale and limitations in `reason`, and verification steps in `checks`. Use an empty list when there are no measurable checkpoints. Record alternatives and unverified items. Avoid including credentials, private paths, complete configuration files, or raw conversation logs.

## Task diagram and confirmation

Write the plan for the actual goal. If there are no clarifications, omit `clarifications` or use `[]`. Never invent questions, answers, or confirmation. Record each actual clarification as a nonempty string. Use `finding clarification "Verified interpretation"` to preserve supporting evidence as needed. List unresolved assumptions separately and never attribute them to the user.

Use `validate` to check the plan structure, dependencies, and assignment count and obtain a fingerprint. Record concurrency based on verified host capacity, excluding the lead thread. The files, capacity, and evidence below are illustrative.

```powershell
& $python @base validate "$skill/assets/plan.eight.json"
& $python @base --run demo capacity 3 --evidence "This session supports three simultaneous subagent threads in addition to the lead"
& $python @base --run demo revise "$skill/assets/plan.eight.json" --reason "Defined peer schema checks, solution comparison, and independent verification of selected files"
```

If you have a complete plan and no run directory, use `init plan.json --capacity <slots>` directly. Never repeat `intake` or `init` for the same ID. The legacy `plan.example.json` is for drafts and regression tests only. Its 4 assignments are insufficient for formal confirmation.

Show the user the `plan.html` file identified by `diagram` in the result of `revise` or `init`. Review the version, goal, clarifications (if any), requirements, peer handoffs, dependency direction, parallel groups, tools, and acceptance criteria. Explain how to compare and integrate solutions. The offline diagram can substitute for archify at this stage. Parallel groups show dependencies. Ready work can start without waiting for an entire group to finish.

**Record confirmation only after the user explicitly approves the current diagram and assignments.** Silence, search results, generated files, and agent judgment cannot substitute for confirmation. When the user requests changes, revisit the affected design and tool choices, assign a new version, and regenerate the diagram. After explicit approval, verify the full SHA-256 digest and run `confirm <full-digest> --evidence <confirmation-evidence>` based on the user's actual response. Never present examples or assumptions as approval. Before dispatch, also check persistent mode, all four records, the hooks, and the board.
