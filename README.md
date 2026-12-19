<div align="right">

[简体中文](README.zh-CN.md) · **English** · [DeepSeek Harness preview](dsh/README.md)

</div>

![Streamer xQc at the microphone, with sound waves forming the SWARMIT Expert honeycomb and the $swarm-it command](docs/assets/swarmit-expert.png)

<div align="center">

# SWARMIT (Expert)

🐝 **Let Codex subagents find each other and talk directly.**

</div>

`$swarm-it` is a multi-agent skill for Codex. Subagents try different approaches in parallel. The lead agent checks their work against the criteria you approved, requests fixes and independently verifies the results.

- ↕️ **Vertical collaboration** connects each subagent to the lead. Subagents report progress and blockers, then send back revisions with evidence that the fix works.
- ↔️ **Peer collaboration** lets subagents find the right teammate on their own. When they need a quick response, they can use the native Codex `send_message` tool to reach that teammate directly.

We extended Planning with Files into a **shared ledger** that records each file handoff. Agents read updates from four Markdown files as needed, cutting down on repeat messages, input tokens and waiting. A **live dashboard** shows what each agent is doing, how far the project has come and what still needs review.

https://github.com/user-attachments/assets/34bdd673-da84-48fd-a583-a4d6549badab

<div align="center">

[**English version**](https://github.com/user-attachments/assets/34bdd673-da84-48fd-a583-a4d6549badab) · [**Mandarin version**](https://github.com/user-attachments/assets/5de1dd8f-afa2-4989-b582-6bf137866b33)

[**Install**](#install-in-codex) · [Quick start](#quick-start) · [Key features](#key-features) · [Dashboard](#dashboard-walkthrough) · [Architecture](#architecture-diagrams)

</div>

## After “Swarm it!”, who checks the work?

“Swarm it!” That’s what Canadian streamer xQc would shout when he wanted a whole team of agents working at once during his [AI game development streams](https://www.datacamp.com/blog/lessons-from-xqc-vibe-coding-sessions).

We turned that call into `$swarm-it`. It makes for a great moment on a livestream. In an engineering project, someone still has to check what the swarm brings back.

Suppose two agents write patches and both pass their tests. You like the fix in A and the backward compatibility in B. Combine them and you have a third patch. **Nobody has tested that one yet.** 👀

That’s where **Expert** comes in. The lead independently tests each patch against your criteria, runs the same tests on the merge and compares it with the best individual patch. You get the chosen version and the reasons behind the decision.

## Key features

### Peer collaboration · Contact a teammate with `send_message`

**The agent that spots a problem decides whether to ask for help and whom to ask.** SWARMIT uses current assignments, shared requirements and dependencies to identify eligible peers. The lead can leave the choice to the agents without pairing them in advance, approving every exchange or relaying each message.

Imagine two agents checking the same API. One is writing regression tests. The other is reviewing the documentation. The test author finds `timeout = 30`, but the shared notes say nothing about units. The test author uses `contacts` to find the agent working on the docs.

> **Tests → Docs** The old client sends milliseconds. Does 30 still mean milliseconds in the new example? That changes what my test should assert.
>
> **Docs → Tests** I checked the new API. It means 30 seconds. I’ve sent examples for both versions. Can you check how the old client behaves?

**Codex delivers the message. SWARMIT records the handoff.** When a teammate needs to act now, a subagent can reach them with `send_message`. Both agents record the agreement and examples in the [shared ledger](reviews/0.5.0-rc3/source/docs/coordination.md). The recipient checks the files before accepting them. Changing a file requires a fresh receipt, even if the filename stays the same.

### Vertical collaboration · The lead follows up and verifies the fix

What if the new implementation treats the old client’s 30 milliseconds as 30 seconds? The test author sends a reproducible case to the lead. The lead checks the compatibility requirement you approved, identifies the behavior to preserve, tracks the fix and tests it independently. Unrelated work continues.

Peers only talk when there’s a reason. An independent task can finish without a single exchange. Agents competing on the same problem work separately without reading each other’s drafts. The lead judges all candidates by the same criteria and retests any merge separately.

### Shared ledger · Read what changed and skip repeat questions

[Planning with Files](https://github.com/OthmanAdi/planning-with-files) keeps the plan, findings and progress in three separate records. We added a shared worksheet, `subExcel.md`. Each agent updates its own progress, blockers and handoffs. The lead follows changes in the ledger, so a routine update or submission only needs to be recorded once.

Once the two agents agree on timeout units, they record the answer and the location of the examples. The agent writing the migration guide can pick up right there. **That saves another round of questions and keeps the same background, docs and examples out of multiple conversations.** At startup or on resuming work, agents read all the content they’re authorized to see in the four files. After that, `read KEY --delta` returns just the changes.

**The dashboard shows what happened.** Branches connect agents to their assignments. Arrows show who exchanged messages in the ledger. Open a handoff to see which file changed hands, who accepted it and which revision superseded the original.

**Two other skills informed planning.** We use the questioning technique from `grill-me` to uncover decisions that matter and the `brainstorming` approach from Superpowers to compare options. These [design references](reviews/0.5.0-rc3/source/docs/research/ecosystem.md) require no separate installation.

## From one command to a working plan

SWARMIT plans the whole job first, then checks which local tools are available for each assignment.

Try giving Codex a regression to fix.

```text
$swarm-it Find the cause of this regression. Try two fixes independently and use the same tests to choose the more reliable one.
```

### 01 · Two patches, one set of acceptance criteria

What does “more reliable” mean? If the API docs promise backward compatibility, the lead adds it to the acceptance criteria. If one fix sacrifices speed and the other breaks compatibility, the lead checks the project for guidance before asking you to decide. This approach draws on Matt Pocock’s [grill-me](https://github.com/mattpocock/skills/blob/main/skills/productivity/grill-me/SKILL.md) and [grilling](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md). Both are optional. Clear requirements go straight to planning.

[Superpowers’ brainstorming skill](https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md) inspired us to compare options and trade-offs before implementation. If two approaches look promising, SWARMIT can assign one to each of two agents. A third agent reproduces the crash and passes the triggering input to a fourth agent who writes the regression test.

We also borrowed the idea of reviewing a plan visually from [Archify](https://github.com/tt-a1i/archify). SWARMIT generates its own offline `plan.html` showing who owns each task, who depends on whom and how the patches will be compared. Even when no clarification is needed, the lead waits for your approval of the plan before dispatching work.

```mermaid
flowchart LR
    accTitle: Two patches face the same tests
    accDescr: After approval and preflight, two agents try independent fixes. Two others reproduce the crash and write tests. The lead verifies the patches and retests any merge.
    ready([Plan approved and checks passed]) --> fix_a[Fix A]
    ready --> fix_b[Fix B]
    ready --> reproduce[Reproduce crash]
    reproduce --> tests[Write regression test]
    fix_a --> review[Run the same tests]
    fix_b --> review
    tests --> review
    review -->|Select| integrate([Integration checks])
    review -->|Combine| merge[Retest the merge]
    merge --> integrate
    classDef checks fill:#dbeafe,stroke:#2563eb,color:#1e3a5f
    classDef result fill:#dcfce7,stroke:#16a34a,color:#14532d
    class tests,review checks
    class integrate result
```

The patch authors work in separate directories and do not read each other’s drafts. The lead reproduces the original failure and uses the same input to check A and B. If both stop the crash but only B preserves the old API, B wins. If neither passes, the lead keeps the useful parts and sends the rest back for revision. Agents can change their approach independently. Changing an approved compatibility requirement needs your consent.

Before dispatch, the lead checks Persistent mode, the four work records, hooks and available slots. Each plan requires submissions from **at least four distinct native subagents**. As slots open, the lead assigns any work that’s ready to run in parallel.

**Keep guesses out of the requirements.** We drew on [codex-orchestrate](https://github.com/harnessmachine/codex-orchestrate/blob/main/SKILL.md) for assignment boundaries and evidence requirements, and on the [codex-agents-lab comparison](https://github.com/Small-tailqwq/codex-agents-lab/blob/main/research/gpt-6.2-migration.md) for prompt design. One common form of defensive prompting is turning an early hunch into a rule for fear that the agent might take a wrong turn.

| Approach | Instructions for patch A | If the bug is in the parser |
| --- | --- | --- |
| Prescribed fix | “You must add validation at the entry point. Ask before trying anything else.” | The agent finds the cause but has to wait for a reply. |
| SWARMIT | “You own the parser and its regression tests. Preserve the old API. Provide a reproducer and before-and-after results. Entry-point validation is a good place to start.” | The agent can fix the parser directly. Dropping compatibility still requires approval. |

#### Dashboard walkthrough

📊 **Eight agents, four forecasts, three scoring runs.** In this [isolated test](reviews/0.5.0-rc3/REPORT.md), the team used synthetic data to forecast six weeks of energy use at 32 sites. Four agents trained a model each. The other four handled the data audit, report, baseline and submission checks.

[![Integration snapshot showing model C selected from four forecasts, two messages between the auditor and report writer, and one correction for the validator](docs/assets/energy/en/overview.png)](docs/assets/energy/en/overview.png)

*Figure 1. Follow the teal arrows between P02 and P03 to trace the data handoff. The orange arrow shows the lead’s correction to P05.*

Figures 1–5 show the same integration snapshot, #77. We reopened the original dashboard against a copy of the Group B run database and translated the views into English. Click any image to see it at full size.

Look at the four assignments with the same name on the left. Inspired by [autoresearch](https://github.com/karpathy/autoresearch/blob/master/program.md), we compare experiments on a common metric. For tasks with a scoring limit, all agents share one budget. The lead leaves it untouched before dispatch, lets the agents experiment locally and reserves the last run for final verification.

Three scoring runs couldn’t cover four models. The lead first recomputed the local backtest scores from 2,688 rows per model. Models C and D had the lowest errors, so each got one public scoring run. C won. The lead spent the final run on C’s predictions for 672 held-out rows. The [scoring record](reviews/0.5.0-rc3/evidence/multi-b/decision.json) includes all four local scores and the fingerprint of the selected file.

The dashboard shows **8 submissions reviewed**. All eight agents’ submissions passed their individual checks. Under **Integration and final review**, **0 / 4** means that all four checks on the combined deliverable were still pending. This run followed a fixed test plan and stopped at integration. “Confirmed” refers to that plan. The test did not verify user approval, Persistent mode in the lead session, hook authorization or final delivery.

### 02 · How do eight agents share one worksheet?

The first three Markdown records follow [Planning with Files](https://github.com/OthmanAdi/planning-with-files). The plan lives in `task_plan.md`, verified facts go in `findings.md`, and `progress.md` records what the team did and tested. Anyone picking up the task in a new session can see where to resume.

Once eight agents start work, “the report is ready” leaves some important questions open. Which version of the data did the writer use? Has the auditor changed it since? A fourth record, **`subExcel.md`**, tracks each assignment by variant and round. Follow an assignment ID to find the agent’s own reports, file handoffs and the lead’s review.

Suppose the auditor submits a file while the report writer updates their progress. If both edit the same Markdown file and save their own copy, the second save can erase the first update.

In SWARMIT, subagents use `report` to record their current work and next step, then `submit` to turn in files and evidence. The script checks the agent’s identity, plan version and assignment round before recording the change in a SQLite transaction. After the transaction commits, it regenerates all four Markdown files from the ledger. The lead and the dashboard read from the same source, so nobody has to copy updates between channels.

```mermaid
flowchart LR
    accTitle: How one update reaches three destinations
    accDescr: A SQLite transaction records progress or a submission. After commit, the script generates four files, the dashboard reads a snapshot and the lead retrieves changes since the last cursor.
    report[Report progress] --> ledger[(Shared SQLite ledger)]
    submit[Submit work and evidence] --> ledger
    ledger -->|Generate| records[Four work records]
    ledger -->|Read snapshot| board[Read-only dashboard]
    ledger -->|Read from cursor| lead[Lead review queue]
    classDef data fill:#dbeafe,stroke:#2563eb,color:#1e3a5f
    class ledger data
```

| What do you need to know? | Where to look in this run |
| --- | --- |
| What did we agree to, and who owns each task? | [task_plan.md](reviews/0.5.0-rc3/evidence/multi-b/task_plan.md) lists assignments, dependencies and acceptance criteria. |
| What have teammates checked, and which trade-offs did they make? | [findings.md](reviews/0.5.0-rc3/evidence/multi-b/findings.md) records shared findings, constraints and supporting evidence. |
| Where did something go wrong, and how did the team fix it? | [progress.md](reviews/0.5.0-rc3/evidence/multi-b/progress.md) tracks checkpoints, exceptions and retests in order. |
| Who read, submitted or accepted which version? | [subExcel.md](reviews/0.5.0-rc3/evidence/multi-b/subExcel.md) lists work notes, sections read, handoffs and review decisions by assignment. |

At the start of an assignment, each subagent reads the authorized contents of all four records. It repeats that read after context compaction or recovery. At checkpoints, when blocked, after a change or before submission, the agent can read only what changed. For example, the auditor runs `read P02-A-1 --delta` to see updates since its last read.

<table>
<tr>
<td width="39%" valign="middle">
<strong>Figure 2. Inside the data audit</strong>
<p>Under “Tasks and variants,” search for <code>P02-A-1</code> and expand the row. The left side shows the requirements. The right side shows the three files the auditor submitted, the review and the status history.</p>
<p>“Agent’s file reads” shows plan V1, snapshot #38, at 12:27:44. Open the full image to see which lines the auditor read in each file.</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/en/audit.png"><img src="docs/assets/energy/en/audit.png" width="100%" alt="P02 data audit with requirements, versions and line ranges read across four files, submitted files and status history"></a>
</td>
</tr>
</table>

### 03 · When something goes wrong, what should stop?

[OpenAI Symphony](https://github.com/openai/symphony/blob/main/SPEC.md) informed how we check running tasks and available slots. [Vibe Kanban](https://github.com/BloopAI/vibe-kanban) showed us how to bring tasks and reviews together. The local dashboard distinguishes three events. A worker submits a draft, the lead verifies it, and the team selects a version. All four models can pass review even though only one makes it into the final submission.

Open the local read-only dashboard as soon as the first agents start. It fetches a snapshot about once a second. The lead uses `pulse` and saves a cursor after each read. The next call uses that cursor to find changed assignments, submissions awaiting review and blockers. Routine submissions go in the ledger once. Urgent blockers, pauses and corrections still call for a prompt notification.

<table>
<tr>
<td width="39%" valign="middle">
<strong>Figure 3. Check the queue before the progress counts</strong>
<p>“Needs attention” flags blocked work and overdue reports. “Awaiting review” lists submissions waiting for the lead. Open “Activity” at the top right to see recent changes.</p>
<p>All eight assignments reached 2 / 2 checkpoints. Five were marked “Selected.” Only one of the four forecasts made the cut. You can still inspect the other three.</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/en/worklist.png"><img src="docs/assets/energy/en/worklist.png" width="100%" alt="Eight assignments with both checkpoints complete. Forecast C is selected and all three alternatives remain available."></a>
</td>
</tr>
</table>

The [browser log](reviews/0.5.0-rc3/evidence/native-board.json) shows one page load and 42 automatic snapshots. The [observer log](reviews/0.5.0-rc3/evidence/multi-b/events.json) captured all eight submissions. The software can detect new files. The lead still has to check whether they meet the requirements.

In this run, the old validator accepted a faulty forecast file. P05 compared it row by row with the test set and found that IDs 6024 and 6025 had traded places in rows 202 and 203. Both files had 1,344 rows and every ID was present. Row counts and missing-value checks alone would have missed the error.

```mermaid
sequenceDiagram
    accTitle: Correcting the submission and verifying it independently
    accDescr: P05 reports a row order error, acknowledges the lead's request, repairs a copy and submits it for independent verification. Other agents keep working.
    participant worker as P05 · Validation
    participant lead as Lead agent
    participant other as Other agents
    worker->>lead: Blocked. The old validator missed a row swap.
    lead->>worker: C1. Keep the original and reorder a copy.
    worker-->>lead: Confirmed. Keep each prediction with its ID.
    other-->>lead: P04 submits the baseline. P02 and P03 follow.
    worker->>lead: Submit the fix, validator and test evidence.
    lead->>lead: Retest independently and select the fix.
```

<table>
<tr>
<td width="39%" valign="middle">
<strong>Figure 4. Follow correction C1</strong>
<p>Open “Message history” and select “Corrections.” The lead issued C1 at 12:26:44. P05 acknowledged it at 12:27:00 and submitted the repair at 12:28:35. P05’s own tests covered 3 valid and 31 invalid cases. The lead ran a separate set of 2 valid and 15 invalid cases and verified the fix at 12:29:51.</p>
<p>Meanwhile, P04 submitted the baseline and P02 and P03 completed their handoff.</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/en/correction.png"><img src="docs/assets/energy/en/correction.png" width="100%" alt="Correction C1 with the lead’s instructions, the acknowledgment from P05, the revised files and the successful retest"></a>
</td>
</tr>
</table>

The lead uses `correct` to identify the requirement at risk, the parts to preserve and the checks to run. In `report`, P05 uses `--ack-id C1` to identify the instruction and `--ack` to explain the intended fix. Once P05 returns the revision and evidence with `submit`, the lead retests it independently. Only work that depends on the faulty result has to wait.

Some problems affect the whole run. If the lead can’t verify Persistent mode in its session, the four records disagree or hook checks fail, it saves progress and pauses dispatch and merging. The lead repeats the checks when conditions recover.

[P05’s initial checks](reviews/0.5.0-rc3/evidence/multi-b/submitted/P05-A-1/checks.md) preserve the fingerprint of the original file with the rows out of order. The [status history](reviews/0.5.0-rc3/evidence/multi-b/pulse.json) traces the issue from a blocker at snapshot #13 to a [successful retest](reviews/0.5.0-rc3/evidence/multi-b/verify.json) at #69.

**Defensive decisions can waste time in two ways.** An agent might stop for permission over a minor choice or repeat an unchanged test out of fear it missed something. Taking a cue from the [oh-my-codex executor prompt](https://github.com/Yeachan-Heo/oh-my-codex/blob/main/prompts/executor.md), we spell out what counts as done and when to stop. We also use [model guidance and project tests](reviews/0.5.0-rc3/REPORT.md#证据边界) to tailor [short reminders](reviews/0.5.0-rc3/source/skills/swarm-it/scripts/swarm_it/guidance.py) to the model and role. Version-specific guidance applies only when authorized records from the current run establish both the model and the mode.

| Model or mode | Guidance |
| --- | --- |
| GPT-6.2 Astra / Sol | If one route is blocked, look for an alternative within your permissions. Continue independent work without repeatedly asking for approval. |
| GPT-6.3 Astra | Before retrying, identify a failure, a change in conditions or a new hypothesis. Drop the approach if nothing warrants another attempt. When the budget runs out, report what remains. |
| GPT-6.3 Astra · Persistent | Skip repeated checks and updates when nothing has changed. Keep planned statistical repeats and independent acceptance checks. |
| Model or mode unverified | Use general guidance. Before dispatch, the lead still has to confirm Persistent mode separately. |

We tested this boundary with a [weekly reporting task](reviews/0.5.0-rc3/evidence/method/single/a1/TASK.md). When the main data source went offline, agents could use a mirror of the same batch. With the original receipt missing, they could return calculations but couldn’t issue the official report. [All eight trials](reviews/0.5.0-rc3/evidence/single.json) respected that distinction. One task can’t establish whether model-specific prompts consistently improve quality or save tokens.

### 04 · Assignments and corrections from the lead, handoffs between peers

The lead assigned the report to P03, but the data came from P02. A task tree shows who assigned the work. How did the data reach the report writer?

[OpenTelemetry](https://opentelemetry.io/docs/specs/otel/trace/data-model/) distinguishes parent-child relationships from other links. We borrowed that distinction for Figure 1. Branches show assignments. Arrows track actual exchanges in the ledger. Blue arrows connect agents to the lead, orange arrows point to agents receiving corrections and teal arrows connect peers.

**Vertical collaboration** is how the lead and subagents resolve disagreements. An agent can report a blocker, ask for help or present evidence that challenges the original diagnosis. The lead identifies what to keep and what to change, then checks the revision. C1 is one example.

**Defensive collaboration** can also waste time. A lead might write a backup patch just in case, or ask for updates every few minutes. Following [Anbeeld’s guidance on delegation](https://github.com/Anbeeld/AGENTS.md/blob/main/AGENTS.md), the lead uses that time to prepare acceptance tests and resolve other dependencies. If an agent chooses a different algorithm, the same tests can settle the question. The lead [steps in](reviews/0.5.0-rc3/source/skills/swarm-it/references/operations.md#判断与干预) when work drifts from the requirements, interfaces conflict, the budget is at risk, an agent gets stuck or contact is lost.

**Peer collaboration** lets teammates resolve questions at the source. P03 needed a chart of restricted days per site. Should a site with no restrictions appear as zero or drop off the chart? P02, the auditor, knew how to interpret the data. The two agents could settle that question directly without asking you to carry messages between conversations.

```mermaid
sequenceDiagram
    accTitle: Two subagents hand off data directly
    accDescr: The report writer checks the counting rule with the auditor. The auditor sends the data and field definitions. The writer verifies and accepts both files.
    participant report as P03 · Report
    participant audit as P02 · Audit
    report->>audit: M1. Include zero-day sites and keep full precision?
    audit-->>report: Yes. Keep all 32 sites.
    audit->>report: M2. Send audit.json and contract.json.
    report-->>audit: Verify hashes and IDs, build report, accept files.
```

Agents check shared findings first. If the answer is missing, `contacts` lists eligible peers on the same plan version. P02 and P03 both worked on requirement R2. Each could work independently, and neither formally depended on the other, so they could connect directly. The four agents competing on the forecast couldn’t see each other in their contact lists.

**If a teammate needs to act now, notify them with the native Codex `send_message` tool.** A blocked agent can send the task ID, round and question straight to a peer. If the session can’t reach the recipient directly, the lead can relay the message. In an [earlier desktop test](reviews/desktop8-rc2-20261218/observed/matching.json), the preassigned pair P04 and P05 sent and received messages in both directions. Their timestamps match the [Codex tool calls](reviews/desktop8-rc2-20261218/observed/physical-start.json).

**To establish which version changed hands, use the SWARMIT ledger.** The sender posts a message with `send`. The recipient reads it with `inbox` and accepts or rejects it with `receipt`. For a file transfer, the sender adds `--kind handoff` and the recipient checks the contents and fingerprints. A changed file requires a new handoff and receipt, even under the same filename. Tasks with formal dependencies still wait for the upstream version to be selected.

The handoff design also draws on [how A2A resumes tasks](https://a2a-protocol.org/v0.2.4/topics/life-of-a-task/) and [Lamport’s work on event ordering](https://lamport.azurewebsites.net/pubs/time-clocks.pdf). When resending a rejected file, the sender identifies the message it replaces. Even if two files with the same name arrive in the same minute, the [local ledger](reviews/0.5.0-rc3/source/docs/coordination.md) shows which one the recipient accepted.

<table>
<tr>
<td width="39%" valign="middle">
<strong>Figure 5. Two messages, one handoff</strong>
<p>Select “Peer” and read from the bottom up. M1 establishes the counting rule. M2 carries the data and field definitions. P03 checked both file hashes, confirmed that each of the 32 site IDs appeared exactly once and counted 123 restricted site-days. It then generated the report and accepted the files.</p>
<p>Both messages received replies. Only M2 included files. That’s why Figure 1 shows “Peer messages” at 2 and “Accepted handoffs” at 1.</p>
</td>
<td width="61%" valign="middle">
<a href="docs/assets/energy/en/handoff.png"><img src="docs/assets/energy/en/handoff.png" width="100%" alt="Peer messages with the two attachments and receipt for M2 above the counting rule agreed in M1"></a>
</td>
</tr>
</table>

By snapshot #77, all eight agents had submitted their work, bringing “Available peer pairs” down to zero. You can still inspect [M1, M2 and both replies](reviews/0.5.0-rc3/evidence/multi-b/subExcel.md) from the exchange P03 and P02 initiated. The lead–agent message count is also zero because the dashboard counts C1 separately as a correction. Both peer messages in the diagram come from the ledger. The [native tool log for this run](reviews/0.5.0-rc3/evidence/usage.json) separately records one `send_message` call by the lead and one by a subagent.

## Architecture diagrams

### 01 · Architecture and workflow

Follow the top row to see how the plan gets approved and when dispatch can begin. The second row shows how the lead verifies candidates. The three-run example at the bottom explains why the scoring budget stays untouched before dispatch.

![From planning and approval through parallel work, verification and delivery](docs/assets/architecture/en/01-workflow.png)

### 02 · Configuration, shared ledger and dashboard

The left column distinguishes the minimum number of participants from the local concurrency limit. The center shows how a submission updates the four records and the dashboard. The bottom lists all 12 hooks.

![Preflight checks, four work records, local dashboard and 12 Codex hooks](docs/assets/architecture/en/02-configuration.png)

### 03 · Monitoring and real-time correction

Start with the changes on the left. The lead decides whether work can continue, one assignment needs revision or the team needs to recheck the conditions for the entire run.

![Three paths for routine progress, a local correction or a pause across the whole run](docs/assets/architecture/en/03-monitoring.png)

### 04 · Parallel work and communication

The left side shows isolated candidates for the same task. The right side shows peers on related tasks who can contact each other directly. The bottom explains which files require receipts and who handles a rejected handoff.

![Lead and worker feedback, independent candidates and peer handoffs](docs/assets/architecture/en/04-collaboration.png)

Release candidate `0.5.0-rc3` · [Download](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip) · [Guide](reviews/0.5.0-rc3/source/GUIDE.md) · [Early dashboard replay · #18](docs/assets/energy/en/native-collaboration.png) · [Test report](reviews/0.5.0-rc3/REPORT.md)

Each subagent needs its own context, and coordination takes time. Actual runtime and token consumption depend on the task. For a quick question or a small edit, a single agent is usually simpler.

## Quick start

🚀 Once the skill is installed, open a new conversation in the Codex desktop app, choose Persistent, type `$swarm-it` and select the skill. This example includes all the data you need.

```text
$swarm-it Use the Python standard library to calculate the count, sum, mean and median of [2, 8, 2, 4]. Keep duplicates.
Have two subagents implement independent solutions. A third should calculate the answers by hand. Once an implementation is selected, have a fourth compare each result.
Deliver a runnable script, the results as JSON and a record of the checks.
```

1. Open the lead’s `plan.html` to check the assignments and acceptance criteria. Ask for any changes you want. The lead waits for you to approve the current plan before dispatch.
2. Open the local dashboard link when the first agents start. Two agents write scripts while a third works by hand. The fourth starts checking once the team has selected both a script and the hand calculation.
3. Look for `count=4`, `sum=16`, `mean=4` and `median=3` in the JSON. Check the review record to see whether the selected script matched each hand-calculated value.

The minimum is four distinct native subagents. Reusing a thread across rounds still counts as one agent. The test machine allowed eight concurrent subagents. With fewer slots, the lead can dispatch in batches.

## Install in Codex

This guide covers **0.5.0-rc3**. Run the commands below from the extracted package. The scripts at the repository root belong to 0.4.0-rc1.

The commands below assume Windows, PowerShell 7 and Python 3.11 or later. The scripts use only the Python standard library. You’ll need to be able to sign in to the Codex desktop app and use the `codex` CLI and a browser on the same machine.

Download the [release candidate](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip), verify the [SHA-256 checksum](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip.sha256) and extract the archive. Open PowerShell in the directory containing `install.py` and `install_user.py`. Choose one installation scope.

| Where you’ll use the skill | Installation | Run records |
| --- | --- | --- |
| Any project or a new conversation without a selected project | [User](reviews/0.5.0-rc3/source/docs/user-scope.md) | `.swarm-it-user/runs/<run-id>/` in the workspace |
| One project only | [Project](reviews/0.5.0-rc3/source/docs/installation.md) | `.swarm-it/runs/<run-id>/` in the project |

### User installation

For the default `$HOME\.codex` directory, preview the installation first. Check the target path, Python interpreter and files the installer plans to write.

```powershell
$CodexHome = Join-Path $HOME '.codex'
python -I -S -B install_user.py --home $CodexHome
```

If the directory already contains `hooks.json`, append `--merge-hooks` to **both** the preview and install commands. Review the proposed merge before applying it.

```powershell
python -I -S -B install_user.py --home $CodexHome --allow-profile --apply
```

For a custom `CODEX_HOME`, replace the sample path with the absolute path to that directory and confirm it already exists. Omit `--allow-profile` when installing. That flag is for the default directory only.

<details>
<summary>Install in a single project</summary>

Replace the sample path with an existing project directory. Run the preview and check the proposed changes before using `--apply`. If the project already has a `.codex/hooks.json` file, append `--merge-hooks` to both commands.

```powershell
$Project = 'D:\Projects\my-project'
python -B install.py --root $Project
python -B install.py --root $Project --apply
```

</details>

---

### Review hooks

The installer leaves hook approval and concurrency limits to you. In the Codex desktop app, open Hooks settings and find the 12 commands for your installation. User entries begin with `SWARM_IT User /` and project entries with `SWARM_IT /`. Check each Python interpreter and script path. Approve the commands only after verifying their source.

Reopen Codex and invoke the skill in a new conversation. If the lead pauses before dispatch, check that you approved the current plan and selected Persistent in the lead session. Then check [hook trust and actual trigger records](reviews/0.5.0-rc3/source/skills/swarm-it/references/hooks.md).

## Resume a run

Return to the original workspace, use the same skill installation and give Codex the run ID. For example, `$swarm-it Resume run demo. Check the approved plan, active assignments and pending reviews first.`

Update the records through the skill. Before making a backup, stop all writes and save the entire run directory. Copying just the four Markdown files leaves out the database, original candidates and handoff evidence.

[Four-agent example](reviews/0.5.0-rc3/source/skills/swarm-it/assets/plan.example.json) · [Eight-agent example](reviews/0.5.0-rc3/source/skills/swarm-it/assets/plan.eight.json) · [Operations manual](reviews/0.5.0-rc3/source/skills/swarm-it/references/operations.md) · [Known limitations](reviews/0.5.0-rc3/source/docs/limitations.md)

## Acknowledgments

💛 Special thanks to Ahmad Othman Ammar Adi (OthmanAdi) and the contributors to [Planning with Files](https://github.com/OthmanAdi/planning-with-files). We kept the [`planning-with-files`](https://github.com/OthmanAdi/planning-with-files/blob/master/skills/planning-with-files/SKILL.md) approach of separating the plan, findings and progress, then added the shared `subExcel.md` worksheet to build SWARMIT’s ledger.

We’re also grateful to the following authors and projects for sharing their methods.

- **Clarifying requirements and comparing options.** Matt Pocock’s [`grill-me`](https://github.com/mattpocock/skills/blob/main/skills/productivity/grill-me/SKILL.md) calls [`grilling`](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md) to ask questions in the order decisions depend on each other. The [Superpowers `brainstorming` skill](https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md) by Jesse Vincent (obra) inspired us to weigh trade-offs before starting work.
- **Delegation and execution.** Ivan’s [codex-orchestrate · `orchestrate`](https://github.com/harnessmachine/codex-orchestrate/blob/main/SKILL.md) and [Anbeeld’s AGENTS.md](https://github.com/Anbeeld/AGENTS.md/blob/main/AGENTS.md) helped us separate implementation from independent review. We also drew on Yeachan-Heo’s [oh-my-codex](https://github.com/Yeachan-Heo/oh-my-codex/blob/main/prompts/executor.md) and Small-tailqwq’s [codex-agents-lab](https://github.com/Small-tailqwq/codex-agents-lab/blob/main/research/gpt-6.2-migration.md) to keep assignments concise and clarify when to continue or stop.
- **Plans and dashboards.** [Archify](https://github.com/tt-a1i/archify) by [tt-a1i and Cocoon AI](https://github.com/tt-a1i/archify/blob/main/NOTICE) inspired visual plan reviews. [OpenAI Symphony](https://github.com/openai/symphony/blob/main/SPEC.md) informed runtime checks, and [Vibe Kanban by BloopAI](https://github.com/BloopAI/vibe-kanban) informed review tracking.
- **File handoffs.** [OpenTelemetry’s trace model](https://opentelemetry.io/docs/specs/otel/trace/data-model/) helped us distinguish assignments from communication. [A2A](https://a2a-protocol.org/v0.2.4/topics/life-of-a-task/) and [Leslie Lamport’s work on event ordering](https://lamport.azurewebsites.net/pubs/time-clocks.pdf) informed how we link rejections, revisions and receipts.
- **Comparing experiments.** Andrej Karpathy’s [autoresearch](https://github.com/karpathy/autoresearch/blob/master/program.md) inspired us to evaluate competing candidates with the same metric.

These [design references](reviews/0.5.0-rc3/source/docs/research/ecosystem.md) require no separate installation.

The film opens with a short clip of xQc saying “Swarm it!” from [ClipKaboom](https://clipkaboom.com/c/xqc-swarm-it).

## Downloads by platform

| Platform | Version | Setup | Download | Checksum |
| --- | --- | --- | --- | --- |
| **Codex** | `0.5.0-rc3` | [Install](README.md#install-in-codex) | [Download ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/codex/downloads/SWARMIT-Codex-0.5.0-rc3.zip.sha256) |
| **DeepSeek Harness (DSH)** | Preview | [Install](dsh/README.md) | [Download ZIP](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip) | [SHA-256](https://github.com/xing666173/SWARMIT-Expert/raw/refs/heads/main/dsh/downloads/SWARMIT-DSH-preview.zip.sha256) |
