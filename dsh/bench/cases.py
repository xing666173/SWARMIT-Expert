"""独立裁判生成器。不给各参赛工作区分发此文件。"""

import csv
import io
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN


def reference(rows):
    """独立计算，冲突判定先于选稿。"""
    seen = {}
    for row in rows:
        key = row["site"], row["order"], row["rev"]
        if seen.setdefault(key, row) != row:
            return "ValueError"
    latest = {}
    for (site, order, _), row in sorted(seen.items()):
        latest[site, order] = row
    groups = {}
    for row in latest.values():
        if row["kind"] == "void":
            continue
        stamp = datetime.fromisoformat(row["at"]).astimezone(timezone(timedelta(hours=8)))
        key = stamp.date().isoformat(), row["site"]
        item = groups.setdefault(key, dict(day=key[0], site=key[1], count=0, cents=0))
        cent = (Decimal(row["amount"]) * 100).to_integral_value(rounding=ROUND_HALF_EVEN)
        item["cents"] += int(cent) * (-1 if row["kind"] == "refund" else 1)
        item["count"] += 1
    return [groups[key] for key in sorted(groups)]


def cases(seed):
    r = random.Random(seed)
    row = dict(site="A", order="T1", rev=1, at="2024-01-01T12:15:00Z", kind="sale", amount="8.00")
    newer = dict(row, rev=2, amount="1.75")
    # 顺序和名称只是报告标签，执行管线只收到输入。
    samples = {
        "empty": [],
        "basic": [row],
        "versions": [newer, row, newer, row],
        "mutation": [row, dict(row, order="T2")],
        "site_key": [row, dict(row, site="B")],
        "void": [dict(newer, kind="void"), row],
        "void_revived": [dict(row, kind="void"), dict(newer, at="2024-03-20T12:15:00Z")],
        "refund": [dict(row, kind="refund", amount="0.29")],
        "zero_sum": [row, dict(row, order="T2", kind="refund")],
        "zero_sale": [dict(row, amount="0.00")],
        "round_first": [dict(row, order=str(i), amount="1.005") for i in range(3)],
        "round_odd": [dict(row, amount="999999999999.995")],
        "leap": [dict(row, at="2024-02-28T16:00:00Z")],
        "offset": [dict(row, at="2024-01-01T00:52:03+13:00")],
        "sort": [row, dict(row, site="Z", at="2023-11-21T12:00:00Z")],
        "conflict": [row, dict(row, kind="void"), newer],
    }
    for n in range(4):
        rows = []
        for index in range(80):
            for rev in range(1, r.randint(2, 5)):
                sign = r.choice([-1, 1])
                at = datetime(
                    2024,
                    2,
                    r.choice([27, 28, 29]),
                    r.randrange(24),
                    r.randrange(60),
                    tzinfo=timezone(timedelta(hours=sign * r.randrange(13))),
                )
                rows.append(
                    dict(
                        site="S" + str(index % 5),
                        order=str(index // 5),
                        rev=rev,
                        amount=f"{r.randrange(10000)}.{r.randrange(10000):04}",
                        at=at.isoformat(),
                        kind=r.choice(["sale", "sale", "void", "refund"]),
                    )
                )
        rows.extend(r.choices(rows, k=40))
        r.shuffle(rows)
        samples[f"replay_{n}"] = rows
    return samples


def data(seed):
    """合成店日需求。有气温、星期、促销、门店差异、趋势和随机观测噪声。"""
    r = random.Random(seed)
    ids = list(range(10000, 10000 + 112 * 24))
    r.shuffle(ids)
    sites = [(f"S{n:02}", r.randrange(65, 220), r.choice([-0.08, 0, 0.17])) for n in range(24)]
    train, test = [], []
    for day in range(112):
        weather = r.randrange(12, 33)
        for store, level, slope in sites:
            temp = weather + r.randrange(-2, 3)
            promo = int(r.random() < 0.17)
            payday = int(day % 30 in (1, 15, 16))
            peak = int(day % 7 >= 5)
            uplift = 1 + 0.23 * peak + 0.48 * promo + 0.16 * payday + 0.10 * peak * promo
            units = level * uplift + slope * day + 3 * max(0, temp - 25) + r.gauss(0, 4)
            rows = train if day < 98 else test
            rows.append([str(ids.pop()), store, day, promo, temp, payday, max(0, round(units))])
    r.shuffle(train)
    r.shuffle(test)
    headers = ["id", "store", "day", "promo", "temp", "payday", "units"]

    def tab(rows):
        stream = io.StringIO(newline="")
        csv.writer(stream, lineterminator="\n").writerows(rows)
        return stream.getvalue().encode("utf8")

    public = {
        "train.csv": tab([headers, *train]),
        "test.csv": tab([headers[:-1], *(row[:-1] for row in test)]),
    }
    truth = [(row[0], "explore" if row[2] < 105 else "final", row[-1]) for row in test]
    return public, truth
