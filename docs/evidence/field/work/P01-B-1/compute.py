"""Integer summary for the verified P01-B input."""
import json
from pathlib import Path


def summarize(numbers):
    if not isinstance(numbers, list) or not numbers or not all(type(x) is int for x in numbers):
        raise ValueError("Expected a nonempty integer array")
    values = sorted(numbers)
    n = len(values)
    total = sum(values)
    half = n // 2
    center = values[half] if n % 2 else (values[half - 1] + values[half]) / 2
    return {"count": n, "sum": total, "mean": total / n, "median": center}


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent
    data = json.loads((directory / "input.json").read_bytes())
    result = summarize(data)
    (directory / "summary.json").write_text(json.dumps(result, allow_nan=False) + "\n", encoding="utf-8")
