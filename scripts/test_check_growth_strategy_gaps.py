import unittest

import check_growth_strategy_gaps as gaps
from test_compare_growth_selection_matched import company, outcome


class GrowthStrategyGaps(unittest.TestCase):
    def test_equal_slots_include_groups_with_no_composite_pass(self):
        rows = [outcome(company(1, 1000, 20, 8), 1400, 1400), company(2, 1100, 10, 15),
                outcome(company(3, 1000, 12, 15, "verified", market="Y"), 1400, 1450),
                outcome(company(4, 1000, 30, 8, market="Y"), 1500, 1500)]
        report = gaps.expanded_selection(rows, details=True)
        self.assertEqual(report["groupsWithNoCompositePass"], 1)
        self.assertEqual(report["growthHitsWhereCompositeAbstained"], {"salesGrowthOnly": 1})
        self.assertEqual(report["methods"]["compositeFinancialGate"]["abstained"], 1)
        self.assertEqual(report["methods"]["operatingMarginOnly"]["outcomeUnknown"], 1)
        self.assertTrue(all(v["availableSlots"] == 2 for v in report["methods"].values()))

    def test_posthoc_seed_and_duplicate_same_day_do_not_become_new_entry_signals(self):
        date = "2026-12-16"
        row = {"status": "calculated", "name": "A", "closeWon": 900, "reviewCeilingWon": 800,
               "reasonCodes": ["regularPriceAboveCeiling"]}
        base = {"asOf": date, "observedAt": date + "T20:00:00+09:00", "executionEnabled": False,
                "mode": "dailyCollection", "companies": {"000001": row}}
        revised = base | {"companies": {"000001": row | {"closeWon": 700, "reasonCodes": ["regularPriceWithinCeiling"]}}}
        audit = gaps.review_history([("seed", revised | {"mode": "archivedVerification"}), ("first", base), ("later", revised)])
        self.assertEqual(audit["companyDayCounts"], {"aboveCeiling": 1})
        self.assertEqual(audit["returnStatus"], "noObservedCloseSignal")
        self.assertIsNone(audit["comparableReturns"])
        self.assertEqual(audit["sameDateCloseSignals"], 0)
        actual = gaps.review_history([("first", revised)])
        self.assertEqual(actual["sameDateCloseSignals"], 1)
        self.assertEqual(actual["returnStatus"], "exactPolicyExecutionNotMeasured")

    def test_waiting_accepts_signal_at_initial_close_but_not_same_session_or_over_limit(self):
        dates = {"information": "2023-11-20", "entryDeadline": "2024-11-21"}
        wait = {"status": "filled", "signal": "2023-11-20", "fill": "2023-11-21", "price": 1000}
        self.assertTrue(gaps.compatible_proxy_wait(wait, {}, 1000, dates))
        self.assertFalse(gaps.compatible_proxy_wait(wait | {"fill": "2023-11-20"}, {}, 1000, dates))
        self.assertFalse(gaps.compatible_proxy_wait(wait, {}, 999, dates))
        self.assertTrue(gaps.compatible_proxy_wait({"status": "noFill"}, {"returnPct": 0, "unusedCashPct": 100}, None, dates))
        self.assertFalse(gaps.compatible_proxy_wait({"status": "unverified"}, {"returnPct": 0, "unusedCashPct": 100}, None, dates))

    def test_etf_requires_observed_unadjusted_open_to_match_both_sources(self):
        start, end = "2023-11-21", "2026-11-20"
        row = {"naverSource": "https://m.stock.naver.com/domestic/stock/229200/price",
               "yahooSource": "https://finance.yahoo.com/quote/229200.KS/history/",
               start: {"naverOpen": 100, "yahooOpen": 100}, end: {"naverOpen": 200, "yahooOpen": 200}}
        self.assertAlmostEqual(gaps.verified_etf({"229200": row}, "K", start, end), 99.00249, places=4)
        wrong = row | {start: {"naverOpen": 95, "yahooOpen": 100}}
        self.assertIsNone(gaps.verified_etf({"229200": wrong}, "K", start, end))
