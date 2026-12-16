import unittest

from audit_growth_capital_and_earnings import (
    NoteTables, comparative_ytd_note, corporation, event_won, number, reconcile_subsidiary_buyback, ytd_note,
)


def parsed(text):
    document = NoteTables()
    document.feed(text)
    document.close()
    return document


class CapitalAndEarningsAudit(unittest.TestCase):
    def test_nested_tables_are_kept_separate_and_script_values_ignored(self):
        fixture = parsed("<table><tr><td>layout<table><tr><td>청구</td><td>7</td></tr></table></td></tr></table>"
                         "<script>77</script><table><tr><th>기말</th><td>-</td></tr></table>")
        self.assertEqual(fixture.tables, [(2, [["청구", "7"]]), (3, [["기말", "-"]])])
        self.assertNotIn("77", fixture.content)
        self.assertEqual(number("(2,003)"), -2003)
        self.assertEqual(number("0"), 0)
        for no_amount in ("-", "", "1,00", "123주"):
            with self.assertRaises(ValueError):
                number(no_amount)

    def test_current_ytd_is_not_the_prior_or_the_three_month_amount(self):
        def table(rows):
            return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows) + "</table>"

        detail = table([["당분기", "(단위 : 천원)"]]) + table([["3개월", "누적"], ["평가이익", "3", "5"]])
        detail += table([["전분기", "(단위 : 천원)"]]) + table([["3개월", "누적"], ["평가이익", "10", "20"]])
        result = ytd_note(parsed(detail), {"receipt": "20261113000182"}, "평가이익")
        self.assertEqual((result["quarterWon"], result["yearToDate"]["value"]), (3000, 5000))
        self.assertIsNone(result["normalizedOwnerEarningsAdjustmentWon"])

        combined = "<p>(단위 : 천원)</p>" + table([["구 분", "당분기", "전분기"],
                    ["직전3개월", "누적", "직전3개월", "누적"], ["평가이익", "-", "4", "7", "8"]])
        result = comparative_ytd_note(parsed(combined), {}, "평가이익")
        self.assertEqual(result["yearToDate"]["value"], 4000)
        self.assertIsNone(result["quarterWon"])

    def test_subsidiary_event_must_match_series_strike_and_calendar_cutoff(self):
        balance = {"issuer": "Subsidiary", "series": 2, "issueDate": "2024.02.28", "reportedPriceWon": 5555,
                   "outstandingFaceWon": 17_462_500_000}
        event = {"receipt": "20261130900851", "series": 2, "issueDate": "2024-02-28", "conversionPriceWon": 5555,
                 "acquisitionDate": "2026-11-30", "coveredFaceWon": 17_462_500_000, "remainingFaceWon": 0}
        passed = reconcile_subsidiary_buyback(balance, event, "2026-12-15", "Parent")
        self.assertEqual(passed["state"], "issuerReportedNoBalanceAfterAcquisition")
        self.assertFalse(passed["affectsParentShareDenominator"])
        for mismatch in ({"series": 3}, {"coveredFaceWon": 17_462_499_999}, {"receipt": "20261216900851"},
                         {"acquisitionDate": "2027-01-01"}, {"conversionPriceWon": 1111}):
            self.assertEqual(reconcile_subsidiary_buyback(balance, event | mismatch, "2026-12-15", "Parent")["state"],
                             "outstandingTermsUnreconciled")
        with self.assertRaises(ValueError):
            reconcile_subsidiary_buyback(balance, event, "2026-12-15", "Subsidiary")
        self.assertEqual(corporation("""openCorpInfoNew('01236532', 'x')"""), "01236532")
        with self.assertRaises(ValueError):
            corporation("""openCorpInfoNew('01236532', 'x'); openCorpInfoNew('01236533', 'y');""")

    def test_settlement_value_requires_the_disclosed_currency(self):
        coupon = "<table><tr><td>취득 금액</td><td>0</td><td>{}</td></tr></table>"
        self.assertEqual(event_won(parsed(coupon.format("KRW : South-Korean Won")), "취득금액"), 0)
        with self.assertRaises(ValueError):
            event_won(parsed(coupon.format("USD : US Dollar")), "취득금액")


if __name__ == "__main__":
    unittest.main()
