import unittest

import review_growth_quality_preference as study
from test_compare_growth_selection_matched import company, outcome


def candidate(n, sales, growth, op_growth, margin_delta, annual=10, preceding=10):
    row = company(n, sales, growth, 12)
    row["signals"].update(recentOpGrowth=op_growth, marginDelta=margin_delta, annualGrowth=annual, precedingGrowth=preceding)
    return row


class GrowthQualityPreference(unittest.TestCase):
    def test_equal_slots_and_explicit_preference_no_outcome_leak(self):
        a = outcome(candidate(1, 1000, 40, 10, -3), 1500, 1400)
        b = outcome(candidate(2, 1100, 30, 50, 2, preceding=-1), 1010, 980)
        c = candidate(3, 1200, 20, 30, 1)
        choices = study.picks([a, b, c])
        self.assertEqual([choices[m]["code"] for m in study.METHODS], ["000001", "000001", "000002", "000003"])
        measured = study.compare([a, b, c])["methods"]
        self.assertTrue(all(r["picked"] == 1 for r in measured.values()))
        self.assertEqual(measured["profitConversionPreferred"]["pairedAgainstSales"]["differentIssuerWorsened"], 1)
        self.assertEqual(measured["consistentProfitConversionPreferred"]["unknown"], 1)
        self.assertEqual(study.picks([a | {"y3": None}, b | {"y3": None}, c])["profitConversionPreferred"]["code"], b["code"])

    def test_fallback_uses_sales_and_missing_profit_is_not_positive(self):
        a = candidate(1, 1000, 40, None, 1)
        b = candidate(2, 1100, 20, 30, -1)
        self.assertFalse(study.profit_conversion(a["signals"]))
        self.assertEqual(study.picks([a, b])["profitConversionPreferred"]["code"], a["code"])
        self.assertEqual(study.picks([a, b])["consistentProfitConversionPreferred"]["code"], a["code"])


if __name__ == "__main__":
    unittest.main()
