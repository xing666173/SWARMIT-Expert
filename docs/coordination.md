# Coordination and follow-up

The main agent uses `watch` to decide whom to contact next. Check `coordination.version` and `seq` against the current run, then follow `actions` to resolve open items. Read the snapshot again whenever state changes. Identity, confirmation, persistent mode, and dispatch checks still apply to each operation. See [messages and receipts](interaction.md).

## Three kinds of relationship

| Relationship | What to check | How to respond |
| --- | --- | --- |
| Supervision | The assignment tree shows the tasks and rounds the main agent oversees. `up` counts messages from subagents to the main agent, and `down` counts messages in the other direction. | Report blockers and evidence to the main agent. Send clarifications and corrections to workers. Corrections have their own IDs so one correction does not also count as an ordinary message. |
| Peers | `peers` records permission to collaborate in the plan. `active` means both parties are working and neither has a detected stop or invalid source. `peer` counts actual peer messages in the ledger. | Have both sides of an interface check fields, units, and samples. Verify incoming messages and acknowledge them without waiting for a receipt for your own message. |
| Sources and competing candidates | `source` identifies the selected upstream round in a downstream handoff. These handoffs already count toward `down`. `competitions` lists independent candidates for the same task. Check the sources of merged candidates separately. | Keep competing drafts independent. Downstream workers check the selected version, input round, and manifest, then test before accepting. For a rejected upstream result, use `affected` to check the producer and all direct and indirect consumers. Distinguish a consumer environment issue from a source error. Preserve unrelated tasks. |

The tree describes responsibility. The analyzer does not collect Codex's internal thread tree. Counts cover the ledger for this plan version, including its earlier rounds. Check native notifications, progress reports, and ordinary ledger messages separately. A ledger entry cannot prove native delivery. A receipt cannot prove understanding or adoption.

## Following a rejection

In the [eight-agent example](../skills/swarm-it/assets/plan.eight.json), P02 sends P01 a sample in M3 with a negative time difference. P01 recalculates the difference and rejects the sample.

1. **The main agent verifies the discrepancy.** Retrieve the original and supporting evidence for M3. If the discrepancy is real, issue correction C1 to P02-A-1, link it to M3, and specify what to preserve and how to retest.
2. **The sender revises the sample.** P02-A-1 acknowledges instructions in order, makes the change, tests it, and sends M4 as a replacement linked to M3. Each round can have its own C1. Always look up a correction by both round key and instruction ID.
3. **The recipient checks the replacement.** While P01 checks M4, `counts.open` includes both the rejected original and the pending replacement. The action list points only to the latest version. If P01 rejects it again, address the latest message. Acceptance closes the full replacement chain.
4. **The main agent verifies the submission.** So far, P01 has confirmed only the handoff. When P02 submits new evidence, the main agent independently checks the submission. Only a successful review yields `passed`. On failure, retain the evidence and compare other candidates or start a new round.

The main agent revises its own rejected explanations. A rejected automatic handoff of a selected source must go through the formal dependency process. An ordinary replacement message cannot substitute for it.

## Snapshots and recovery

- `edges` records direction, sender, recipient, source, replies, replacements, and correction links by message ID. `historical` marks a stopped or superseded endpoint or source round. Receipts cannot transfer to a new round. If one party is still active, assess the effect of the invalid message before recording how you handled it.
- In `actions`, `actor` identifies who should act, either the main agent or a worker round. `key` is the related round and `id` can identify a message, correction, or assignment. Handle `urgent` items first. For multiple corrections, only the first outstanding acknowledgement appears. One review covers the corrections in a submission. An empty list does not authorize delivery.
- Use the snapshot's `stale` flag to assess report freshness. Check original files, native state, and recent reports before following up. During a pause, open counts remain visible. Collect acknowledgements that workers reached safe checkpoints and verify stops first. Terminal states are for inspection only.
- The [analyzer](../skills/swarm-it/scripts/swarm_it/coordination.py) reads a single snapshot and emits predefined prompts and structured links. It omits message bodies, files, and thread identities. The main agent and local dashboard can see team analysis. Workers use their own `inbox`. Protect shared directories with local permissions.

## Using the dashboard

The main agent sits at the root of the assignment tree. Each card shows an assignment and round in this plan version, including pending assignments and unselected candidates. Card counts cannot establish how many threads the host is running. Select a node to focus on it, then select the main agent to restore the full view.

Blue arrows show reports or instructions. Teal arcs represent messages recorded between assignments. Orange downward arrows indicate corrections. Expand individual records below the tree to see the direction and outcome. Several messages in one direction share a line. If both directions have messages, both ends have arrows. The full coordination log below the tree includes earlier plan versions and superseded rounds.

For workers, `watch`, `report`, and `submit` return a personal action list and overview with an empty dispatch list. Read messages with `inbox`. Use `status` to check your own round, required upstream inputs, and the shared plan. The main agent uses `watch` to check both parties and their outstanding actions, assessing the impact of any invalid item first. Competing candidates cannot exchange drafts. Filtering within a run leaves local file permissions unchanged.

Run `python -B tests/browser_tree.py` to check automatic refresh, keyboard focus, filtering, version changes, and narrow layouts in a browser with synthetic identities.

## Design references and verification

The distinction between the assignment tree and links to multiple sources follows [OpenTelemetry's parent relationships and links](https://opentelemetry.io/docs/specs/otel/trace/data-model/). Retaining rounds and original references follows [A2A's task context and follow-up changes](https://a2a-protocol.org/v0.2.4/topics/life-of-a-task/). Following [Lamport's analysis of partial event order](https://lamport.azurewebsites.net/pubs/time-clocks.pdf), the analyzer uses explicit IDs and replacement chains to establish relationships. Nearby timestamps alone do not establish causality. The implementation uses the local ledger and requires no external tracing service or agent protocol.

From the source root, run `python -I -S -B -X utf8 -m unittest discover -s tests -p test_coordination.py -v`. The [coordination tests](../tests/test_coordination.py) use temporary files, the controller, and synthetic identities to check sending, receiving, rejection, corrections, reassignment, conflicts, and visibility. Verify live host authorization and native notifications separately.
