# Codex subagents, context and Persistent mode

This study, dated 2026-12-17, covers V3.1 sections 01–03. It distinguishes official documentation, source code for the matching version, observations on this Codex desktop installation and behavior that remains unverified. The active session's declarations take precedence over general defaults.

## 1. Versions and reproducible observations

| Subject | Observation | Limits |
| --- | --- | --- |
| Local Windows app | Package version 26.1212.4238.0. `codex --version` returned `codex-cli 0.178.0-alpha.5`. | We checked the [matching openai/codex tag](https://github.com/openai/codex/tree/rust-v0.178.0-alpha.5). Source links below point to commit `9776d3c2ab8e0f822058177ea4db70103e76fcd6`. The private desktop components may differ from the open-source build. |
| Local `codex features list` | `multi_agent` deprecated/true, `multi_agent_v2` stable/false, `hooks` stable/true, `wake_on_agent_messages` under development/false. | These values apply to this CLI invocation. [Model and session settings can affect the active multi-agent version](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L1907-L1925). Feature flags alone cannot establish hook trust or execution. |
| Native collaboration during this study | A research agent received a task from the parent thread, accessed the shared project, sent interim findings to the main agent and then received the scope and interface requirements for the UI implementation. | We observed two-way communication, additional requirements during execution and shared files. The observations do not establish how quickly idle agents wake or whether the main agent sees every tool call. |
| App Server | We exported v2 schemas with the installed CLI, once with defaults and once with experimental fields. Neither contained `persistentMode`, `persistent_mode` or `persistent mode`. | We examined only the protocol surface and left the desktop session under its existing control. `persistentApproval`, saved threads and `thread/goal/get` cannot establish whether Persistent mode is on. |

To repeat the inspection, run these commands from the repository root using the isolated cache directory. They do not start model tasks.

```powershell
codex --version
codex features list | Select-String 'multi_agent|wake_on_agent_messages|hooks'
codex app-server generate-json-schema --out .lab/agents-research/schema
codex app-server generate-json-schema --experimental --out .lab/agents-research/schema-full
Get-FileHash .lab/agents-research/schema*/codex_app_server_protocol.v2.schemas.json
Select-String .lab/agents-research/schema*/codex_app_server_protocol.v2.schemas.json -Pattern 'persistent[ _]?mode'
```

These SHA-256 digests identify the v2 schema bundles observed in the study. Different generators or platforms may produce different bytes.

- Default `7FF933F0B2690465848C50D69E18EE2A3064A62491793BE3C38DD19F9C2D1224`
- Experimental `2EA5B778092B6E31C42FF5EDB3A7FC2190CFEDF88C7E1028F53D0D7C5D20DD8D`

## 2. Scheduling and evidence

The [official subagent guide](https://learn.chatgpt.com/docs/agent-configuration/subagents) supports explicit delegation requests from the user, project instructions or a skill. Subagents inherit relevant permissions. Separate directories help prevent conflicting writes without providing a permission boundary. On the host studied here only the model in the session could invoke `collaboration` tools. Python persists plans and checkpoints. It never constructs shell commands from tool names. The following table describes the interfaces available during the study.

| Operation | Runtime behavior and limits | How SWARM_IT handles it |
| --- | --- | --- |
| [Creation](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/spawn.rs#L161-L222) | `spawn_agent` takes a task name and message. It can return a canonical path without the underlying UUID. | Reserve a directory for the task, variant and round first. Register the real path once available. If startup fails, release or reclaim the reservation and keep the status out of “running.” |
| [Context fork](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/spawn.rs#L231-L257) | The contract allows `fork_turns=all/none` and defaults to `all`. [Inherited history is processed](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/history.rs#L47-L120). Parent and child contexts do not stay synchronized in real time. | Competing variants can use `none` with complete acceptance criteria. Each assignment must explicitly include the version, inputs, output directory, dependencies, checkpoints and reporting rules. |
| [Intervention during execution](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_spec.rs#L225-L282) | `send_message` delivers to a running agent without starting a turn. `followup_task` can start a turn for an idle non-root agent. A running agent usually receives the update at a message boundary or after a tool completes. | Record “sent” and “received” separately. Ask the agent to confirm the instruction ID, what to preserve and the repair steps. Block affected downstream tasks and wait for revalidation before merging. |
| [Waiting](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/wait.rs#L51-L107) | A message, terminal state, new user input or timeout can wake `wait_agent`. Its summary does not contain the result itself. This session allowed 10–3600 seconds, with a 30-second default. | Fill open slots before waiting. On waking, read the actual messages and current state. A timeout calls for checking dependencies, artifacts and the latest reports. |
| [Monitoring](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/list_agents.rs#L42-L94) | `list_agents` returns agent names and native states. Completed entries may include a final message. [State changes](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/status.rs#L4-L31) reflect turn start, completion, interruption and errors. | Native state alone cannot establish task checkpoints or acceptance. Request intermediate artifacts, checkpoints and verification records for each variant. Mark stale reports as pending verification. |
| [Interruption](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/interrupt.rs#L16-L58) | `interrupt_agent` returns a snapshot taken before interruption. External processes or writes may still be running. | Ask for a safe checkpoint first. Inspect the directory before resuming an assignment or starting a new round. Distinguish unloaded agents from missing ones, as the [inspection interface](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/inspection.rs#L11-L31) does. |
| [Handoff and rework](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/completion.rs#L73-L106) | This interface forwards a subagent's final response to the main agent. A separate V3 branch requires workers to report success themselves and [handles message wakeups differently](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_v2/send_message.rs#L35-L46). | Explicitly require files, evidence and unresolved questions. Completion moves the result to pending revalidation. Preserve previous rounds on reassignment. Recheck native agents after compaction or session changes. Start a new round if the association cannot be established. |

The [official configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference) may still mention `send_input`, `resume_agent` and `close_agent`. The [older wait interface](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents_spec.rs#L292-L331) collects terminal states by target ID. This session waited for mailbox updates. Check the available tools before choosing how to proceed, and explain any limitations if a tool is missing.

## 3. Concurrency limits

- The public `agents.max_concurrent_threads_per_session` counts only child threads. `agents.max_threads` is a compatibility alias. This session reported four total slots including the main thread, allowing up to three simultaneous subagents in the tree. Slots occupied by other tasks remain unavailable.
- The [defaults in the matching source](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L287-L297) distinguish six legacy child threads from a V2 internal total of four. [Configuration conversion](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L3043-L3054) adds one to the public child-thread count. The [effective subagent count](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/config/mod.rs#L1927-L1939) then excludes the main thread. Runtime [capacity checks](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/agent/control/execution.rs#L33-L65) and overrides also apply. The legacy [depth check](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/tools/handlers/multi_agents/spawn.rs#L75-L85) does not establish a universal limit across hosts.
- Dispatch only into verified open slots. Count pending launches first, then assign ready tasks and independent variants worth comparing. If the platform rejects a launch for lack of capacity, reconcile the count and dispatch again as slots become available. Never change user configuration on your own to increase concurrency.

## 4. Persistent mode and sources of progress data

The [official long-running work guide](https://learn.chatgpt.com/docs/long-running-work?surface=app) distinguishes Persistent mode on desktop from Goal mode where available. The same slash command may enable different mechanisms across clients. The open-source implementation shows that [state changes can update or remove instructions in the main model's context](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/context/world_state/persistent_mode.rs#L95-L120) and includes [recovery tests](https://github.com/openai/codex/blob/9776d3c2ab8e0f822058177ea4db70103e76fcd6/codex-rs/core/src/context/world_state/persistent_mode_tests.rs#L54-L109). This implementation evidence provides no general shell query for the mode.

Rely only on a verifiable host signal in the current session or the user's explicit confirmation for that session. Model names, time limits, configuration text, an online page, old files and inherited subagent text are insufficient. If the mode becomes inactive or uncertain, save a checkpoint, pause dispatch and merging, ask active agents to pause safely and verify again before resuming. A confirmation source recorded by the main agent through a script remains that agent's statement and lacks independent verification.

The [official App Server protocol](https://learn.chatgpt.com/docs/app-server) lets custom clients subscribe to threads they connect to and manage. The exported schema included `thread/status/changed`, `item/started`, `item/completed`, `turn/completed` and subagent activity for startup, interaction, interruption and completion. `turn/steer` requires `threadId`, a matching `expectedTurnId` and `input`. These events cannot establish a completion percentage for a design task or grant unrestricted access to existing desktop sessions.

Update the board from actual records the main agent has collected and checked. Polling frequency is independent of agent reporting frequency. Show synchronization failures, last reports and stale indicators separately. Show only the phase when there are no measurable checkpoints. Do not rely on unverified automatic client reconnection, visibility into all background activity, intervention latency or cross-process recovery as evidence for delivery.

## 5. Cross-checks in three independent live sessions

The [native probe](../../tools/native_probe.py) created three read-only sessions in separate directories. The table uses the second set of logs, which included activity categories and anonymized child-thread IDs. All times are UTC. Conclusions are limited to the events and comparisons recorded.

| Trial | Observation | What it establishes |
| --- | --- | --- |
| [Parallel comparison of file locking and SQLite](../evidence/trace-compare.json) | Turns in two distinct child threads overlapped by 16.680 seconds, from 08:56:58.698 to 08:57:15.378. | The turns ran concurrently. Elapsed time cannot establish computing power or percentage complete. |
| [Adding a requirement about earlier rounds during execution](../evidence/trace-steer.json) | The same child thread showed started, interacted and completed. Interaction occurred at 08:56:57.680 and the turn completed at 08:57:18.529. | Interaction occurred during execution. The event contains no acknowledgment text, so the corrected artifact still requires inspection. |
| [Reassigning the same agent and compacting context](../evidence/trace-resume.json) | The same anonymized child thread completed two turns with an interacted event between them. After contextCompaction completed, the main thread's next response contained the random verification token. | Native reassignment and token recall after compaction worked in that thread. This does not establish a SWARM_IT PostCompact trigger, readback of all four files or recovery after a process restart. |

A separate [browser test](../evidence/browser-ui.json) used an isolated fixture to verify UI refresh and recovery after disconnection. Its [expanded view](../evidence/browser-ui-fixture.png) illustrates the interface only and provides no evidence of native agent execution.
