"""Compute the fixed sample and verify its statistics before writing JSON."""
import json
from pathlib import Path
from statistics import mean, median


def _sorted_summary(values):
    ordered = sorted(values)
    n = len(ordered)
    total = 0
    for value in ordered:
        total += value
    half = n // 2
    center = ordered[half] if n % 2 else (ordered[half - 1] + ordered[half]) / 2
    quotient, remainder = divmod(total, n)
    average = quotient if remainder == 0 else total / n
    return {"count": n, "sum": total, "mean": average, "median": center}


def summarize(values):
    if not isinstance(values, list) or not values or any(type(x) is not int for x in values):
        raise ValueError("Expected a nonempty integer array")
    result = {
        "count": len(values),
        "sum": sum(values),
        "mean": mean(values),
        "median": median(values),
    }
    if result != _sorted_summary(values):
        raise ArithmeticError("Inconsistent statistics, refusing to write the summary")
    return result


if __name__ == "__main__":
    data = summarize([2, 8, 2, 4])
    destination = Path(__file__).with_name("summary.json")
    text = json.dumps(data, indent=2, allow_nan=False) + "\n"
    destination.write_text(text, encoding="utf-8", newline="\n")
