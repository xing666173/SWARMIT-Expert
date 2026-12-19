# SWARM_IT V3.1 design notes

Use these notes during design and verification. They retain the original numbering and refer to the [V3.1 workflow diagram](design.png).

## ① Check how Codex actually invokes subagents

Before implementation, compare each assumption in the diagram with the behavior of Codex. If you cannot observe the invocation process directly, open **at least three independent conversations**, run real tasks in each, and use the individual logs to reconstruct the observable sequence of events.

Distinguish design requirements, observations, and open questions. Pay particular attention to when the lead agent dispatches work, how it receives progress reports, whether it can steer work in progress, and how it takes over results and reassigns work. Mark behavior outside the logs as unknown.

## ② Treat the named skills as examples

Choose skills or plugins that suit the task. Avoid making example names fixed dependencies. Give preference to suitable tools with reliable evidence of prior use.

> The handwriting at the end of note ② is unclear. The final sentence about selection criteria is a tentative interpretation.

## ③ Isolate changes

If an existing skill needs changes, make an independent copy under a separate name first. Make and test all changes in the copy. Preserve the original files and settings so the existing skill remains usable.

## ④ Other

## ⑤ Focus on Codex in this phase

Design and test for Codex first. Defer support for OpenCode and other platforms.

---

At the time these notes were compiled, work had not yet begun on the live trials in ① or the changes to a separate copy in ③.
