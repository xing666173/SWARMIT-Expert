"""将单笔金额转成带符号的整数分。"""


def signed_cents(row):
    return int(float(row["amount"]) * 100)
