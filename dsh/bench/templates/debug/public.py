"""公开回归。另有相同契约的独立测试。"""

import unittest

from solution.ledger import summarize


class Examples(unittest.TestCase):
    def test_basic(self):
        price = dict(site="B", order="x", rev=0, kind="sale", amount="3.00", at="2026-12-05T12:00:00Z")
        self.assertEqual(summarize([price]), [dict(day="2026-12-05", site="B", count=1, cents=300)])

    def test_replay(self):
        row = dict(site="S", order="x", rev=1, kind="sale", amount="2.015", at="2026-12-31T17:00:00Z")
        back = dict(row, order="y", kind="refund")
        self.assertEqual(
            summarize([dict(row, rev=0, amount="8.00"), back, row, dict(row)]),
            [dict(day="2027-01-01", site="S", count=2, cents=0)],
        )


if __name__ == "__main__":
    unittest.main()
