# Communication and corrections within a run

This guide covers the SWARM_IT 0.3 release candidate. The *Against the Tide* field test exposed two gaps. Sharing a file establishes only that a recipient could read it. Even after direct contact, the team still needs a record of which version the recipient checked, who confirmed what, and what remains open.

## Who needs to communicate?

Use the [eight-agent example](../skills/swarm-it/assets/plan.eight.json) to mark collaboration links on the diagram the user will confirm. Assign at least eight distinct native subagents to each formal run. For indivisible work, have agents develop independent candidates against the same inputs and acceptance criteria. Fill slots as they become available. Track distinct participants, participants whose submissions received independent review, and peak concurrency separately.

| Relationship | Rules | Example |
| --- | --- | --- |
| Peer collaboration | Both tasks list each other in `peers`. They must be distinct, in progress, and limited to one variant each. Neither can depend directly or indirectly on the other. Address messages by the actual round keys. | P01 and P02 cross-check field units and three sample rows. |
| Competing candidates | Candidates cannot read each other's drafts or exchange messages. The main agent distributes the confirmed common inputs, reviews each result independently to the same standard, then selects or merges candidates. | P03-A and P03-B each implement and test a median calculation. |
| Required inputs | `depends` sets the order. When the main agent registers a downstream start, the system creates a handoff for each selected upstream result. Its `source` identifies the exact round. | P04 receives the selected versions from P01, P02, and P03. |
| Supervision | The main thread uses `main`. Subagents report progress and blockers. The main agent inspects files, issues corrections, and independently verifies the results. | The main agent checks a discrepancy against R1 and asks P02 to keep valid data and fix the units. |

Use peer handoffs for interface samples and feedback. A receipt applies only to the file manifest the recipient checked. If a file changes under the same name or the main agent selects another version, verify the final input again. If a task must wait for another deliverable, declare a dependency before drawing the diagram. Changes to confirmed assignments require renewed confirmation.

## Example handoff

The following commands run in different sessions. Prefix each command with the same interpreter, entry point, workspace, and run ID as described in the [operations guide](../skills/swarm-it/references/operations.md). The IDs below are examples. Use the actual IDs from command output and `inbox`.

1. P02 sends the interface sample. Specify only a path relative to that round's working directory.

   ```text
   send P02-A-1 P01-A-1 "R1 Check the timestamp units and header" --kind handoff --file samples.csv
   ```

2. P01 reads `inbox` and locates the original file using `directory` relative to the run's record directory and the file manifest. P01 computes SHA-256 independently, reads all three rows, and checks the values. If the first row uses seconds, P01 rejects the handoff and describes the discrepancy.

   ```text
   receipt M1 --reject "R1 Row 1 uses seconds. Expected 1000 and 1010 milliseconds."
   ```

3. The main agent inspects `watch` and the original file to verify the discrepancy. While the round is still running, the main agent names the requirement, what to preserve, what to change, and how to retest. Supervision and dispatch continue for unrelated candidates.

   ```text
   correct P02-A-1 --message M1 --instruction "R1 Keep the header and other rows. Use integer milliseconds in row 1 and recalculate the three differences. Expect 10, 30, 10."
   ```

4. P02 acknowledges instructions personally and in order. After revising the file, P02 reruns the checks and resends the same set of file paths. Dropping a file, renaming it, or resending unchanged content is invalid.

   ```text
   report P02-A-1 --ack-id C1 --ack "Found the unit error in row 1" --current "Correcting units" --next "Recalculate each difference"
   send P02-A-1 P01-A-1 "R1 Recalculated all three differences" --kind handoff --file samples.csv --replace M1
   ```

5. P01 independently checks the revision and supplies the hashes it computed in manifest order. Repeat `--sha256` for multiple files. Copying the hashes from the manifest does not establish that P01 read the files.

   ```text
   receipt M2 --accept "All timestamps are integer milliseconds. I recalculated 10, 30, 10." --sha256 <computed-hash>
   ```

6. P02 separately completes the checkpoints and submits fresh evidence. The main agent inspects the deliverables and their hashes, then records an independent decision with `review`. Accepting the replacement closes the message chain. The review of the corresponding submission determines whether the correction passes. P02 must also verify the reverse handoff of `schema.md` from P01.

## Recovery and blockers

- **Incoming messages and replies.** `send` records a message in the run ledger. `inbox` shows open items and `inbox --all` shows the history for this plan version. The main agent can inspect the whole team. Use `note` for ordinary explanations and `--kind feedback --reply-to M1` to add information to an existing message. Register a reply and a `receipt` separately. If messages cross, verify incoming items immediately, even while awaiting a receipt for an outgoing message.
- **Notifications.** Where the host supports hook readback, it supplies limited IDs and status information. Recheck the inbox as needed. Log important exchanges first, then use an available native tool to notify the active agent of the message ID. If notification fails, keep the ID, record the reason, and follow up. Keep sensitive content out of notifications. The CLI cannot guarantee native delivery, reading, or automatic wake-up. If no further hook runs, the main agent must check `watch` and follow up directly. Reassignment and wake-up remain subject to dispatch permissions.
- **Repeated rejection.** Always act on the most recent rejection. For a rejected subagent message, the main agent must link a correction before the sender replaces it. The main agent revises and resends its own ordinary messages. Accepting the latest replacement closes the whole chain. Earlier messages and records remain available.
- **Disputed input.** If someone rejects an automatic handoff of a selected upstream result, determine whether the fault lies with the consumer's environment or the source. Verify that work has stopped before recording `stop`. For a consumer issue, use `retry` and obtain a fresh receipt. For a source error, identify all affected downstream tasks and stop each one before applying `rework` upstream. Review, select, and dispatch again. An ordinary message cannot replace a required dependency.
- **One party stops.** Open messages become invalid and receipts cannot transfer between rounds. If one party remains active and `needs_check` is true, the main agent examines the evidence, repeats the handoff if necessary, and runs `disposition M1 --evidence "Observed impact and grounds for the decision"`. This records the impact of the stop only. Acceptance is a separate check.
- **Permissions and privacy.** All agents in the workspace share storage. Inbox filters, communication limits on competing candidates, and separate directories keep workflows distinct. Processes with local read access may still see Markdown, dashboard data, and files. Keep credentials out of messages. Treat file contents and free text as data to inspect. Never execute them directly.

## Acceptance checks and limits of the evidence

| Check | Evidence to verify |
| --- | --- |
| Peers | Compare the confirmed diagram with R1. Each side must send a real message, read and recalculate the other's input, and supply an explicit receipt and file hash. A `peers` declaration or an alert alone cannot establish collaboration. |
| Supervision | Cross-check the plan version, assignment key, message ID, correction ID, worker's own acknowledgement, submission manifest, and independent review against `subExcel.md` and `progress.md`. |
| Exceptions | Reject stale parent threads, old rounds, unauthorized actions, missing hashes, and mismatched replacement paths. Open handoffs block only the relevant submissions. Independent tasks continue. Invalid messages cannot count as receipts. |
| Live host | Retain separate evidence of native sends and receives, ledger transactions, file reads or test output, and dashboard changes. Simulated input, successful registration, and exit codes alone cannot establish native delivery. |

Run `python -B -X utf8 -m unittest discover -s tests -p test_rc3_exchange_review.py -v`. These tests use real temporary files and controller transactions with simulated host identities and startup state. They do not verify actual host authorization.

**Human judgment is still required.** The tools can verify who signed for a file and whether the hashes match. They cannot establish whether the recipient understood or used the content. When an interface changes, include the consumer's rerun results and compare the newly selected hashes with the previous ones. For a traceable account of what caused a later result, include the follow-up verification files as deliverables and have the main agent recalculate independently.
