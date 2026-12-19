"""Summarize completed DSH measurement segments, preserving unknown usage."""

from collections import defaultdict
import argparse
from itertools import pairwise
import json
from pathlib import Path


COUNTERS = ("input", "uncached", "cached", "output", "total")


def counter(value):
    return type(value) is int and value >= 0


def total(rows):
    values = {"responses": len(rows)}
    for name in COUNTERS:
        parts = [(item or {}).get(name) for item in rows]
        values[name] = sum(parts) if all(map(counter, parts)) else None
    return values


def segment(path, by_agent, ranges):
    """A file may have multiple cumulative summaries. Only the last is final."""
    roots = set()
    first, last = {}, {}
    messages = 0
    record = None
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            record = json.loads(raw)
            event = record["type"]
            if event == "summary":
                continue
            roots.add(record["root"])
            agent = record["agent"]
            if "seq" in record:
                seq = record["seq"]
                if not counter(seq) or seq <= last.get(agent, -1):
                    raise ValueError("Repeated or unordered session sequence")
                first.setdefault(agent, seq)
                last[agent] = seq
            if event == "assistant/message":
                if "seq" not in record:
                    raise ValueError("Missing assistant message sequence")
                messages += 1
                by_agent[agent].append(record.get("usage"))

    if (
        not record
        or record["type"] != "summary"
        or any(record.get(k) != 0 for k in ("open_turns", "open_activations", "unresolved_sends"))
    ):
        raise ValueError(f"Incomplete measurement in {Path(path).name}")
    if record.get("assistant_messages") != messages or not all(
        counter(record.get(k)) for k in ("elapsed_ms", "peak_active", "send_calls", "send_ok")
    ):
        raise ValueError(f"Inconsistent final counters in {Path(path).name}")
    if len(roots) != 1 or not all(roots):
        raise ValueError("Expected one root per measurement")
    for agent, start in first.items():
        ranges[agent].append((start, last[agent]))
    return roots.pop(), record


def summarize(paths):
    by_agent = defaultdict(list)
    ranges = defaultdict(list)
    runs = [segment(path, by_agent, ranges) for path in paths]
    leads = {root for root, _ in runs}
    if len(leads) != 1:
        raise ValueError("Supply complete segments of a single root session")
    # A replay can share only part of a resumed session, even when the
    # assistant messages happen to differ. Check the entire observed range.
    for spans in ranges.values():
        spans.sort()
        if any(left[1] >= right[0] for left, right in pairwise(spans)):
            raise ValueError("Overlapping measurement segments for the same agent")
    lead = leads.pop()
    summaries = [summary for _, summary in runs]
    workers = [v for k, v in by_agent.items() if k != lead]
    messages = [v for part in by_agent.values() for v in part]
    missing = sum(any(not counter((row or {}).get(k)) for k in COUNTERS) for row in messages)
    return {
        "segments": len(runs),
        "elapsed_ms": sum(item["elapsed_ms"] for item in summaries),
        "peak_active": max(item["peak_active"] for item in summaries),
        "workers_with_usage_events": len(workers),
        "send_calls": sum(item["send_calls"] for item in summaries),
        "send_ok": sum(item["send_ok"] for item in summaries),
        "incomplete_usage_messages": missing,
        "lead": total(by_agent[lead]),
        "workers": total([v for part in workers for v in part]),
        "worker_breakdown": [total(part) for part in workers],
        "all": total(messages),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.files), ensure_ascii=False, indent=2))
