"""对乱序重放记录去重并选取生效快照。"""


def current(rows):
    latest = {}
    for row in rows:
        latest[row["order"]] = row
    return list(latest.values())
