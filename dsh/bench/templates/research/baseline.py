"""按门店与星期的最近四次观测预测。"""

import csv
import sys
from collections import defaultdict
from statistics import mean


def main(train, test, target):
    history = defaultdict(list)
    with open(train, newline="", encoding="utf8") as stream:
        for row in csv.DictReader(stream):
            day = int(row["day"])
            history[row["store"], day % 7].append((day, int(row["units"])))
    with (
        open(test, newline="", encoding="utf8") as source,
        open(target, "w", newline="", encoding="utf8") as output,
    ):
        writer = csv.writer(output)
        writer.writerow(["id", "units"])
        for row in csv.DictReader(source):
            values = sorted(history[row["store"], int(row["day"]) % 7])[-4:]
            writer.writerow([row["id"], mean(n for _, n in values)])


if __name__ == "__main__":
    main(*sys.argv[1:])
