"""Write the statistics for the complete sample, including repeated values."""
import json
from pathlib import Path
from statistics import mean, median


def summarize(values):
    return {
        "count": len(values),
        "sum": sum(values),
        "mean": mean(values),
        "median": median(values),
    }


if __name__ == "__main__":
    data = summarize([2, 8, 2, 4])
    destination = Path(__file__).with_name("summary.json")
    destination.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
