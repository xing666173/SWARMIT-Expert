"""每日对账入口。"""

from .buckets import day
from .money import signed_cents
from .records import current


def summarize(rows):
    rows.reverse()
    result = {}
    for row in current(rows):
        date = day(row["at"])
        key = (row["site"], date)
        item = result.setdefault(key, dict(day=date, site=row["site"], count=0, cents=0))
        item["count"] += 1
        item["cents"] += signed_cents(row)
    return [result[key] for key in sorted(result) if result[key]["cents"]]
