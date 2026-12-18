from copy import deepcopy
import unittest

import growth_momentum as growth
import growth_thesis_review as thesis
import growth_review_prices as prices
from test_build_growth_paper_evidence import bundle, engine, OBSERVED, CORP, CODE, RECEIPT, PERIOD


def amounts(sales, op):
    return {"salesWon": sales, "operatingWon": op}


def set_quarter(raw, key, sales, op, prior_sales=None, prior_op=None):
    fields = engine.filings.FIELDS
    for r in raw[key]["list"]:
        for field, current, old in (("salesWon", sales, prior_sales), ("operatingWon", op, prior_op)):
            if r["account_id"] in fields[field][1]:
                r["thstrm_amount"] = str(current)
                if old is not None:
                    r["frmtrm_q_amount"] = str(old)


class QuarterMomentum(unittest.TestCase):
    def test_exact_latest_quarter_and_earlier_portion_are_distinguished(self):
        raw = bundle()
        set_quarter(raw, "recent", 50_000_000, 7_000_000, 40_000_000, 8_000_000)
        set_quarter(raw, "prior", 40_000_000, 8_000_000)
        row = {"dartCorpCode": CORP, "metrics": {"scope": "OFS", "annualReceipt": raw["annual"]["list"][0]["rcept_no"],
               "recentReceipt": RECEIPT, "sales": 160_000_000, "op": 29_000_000}}
        facts = engine.filings.reconcile(row, raw, PERIOD, OBSERVED)
        result = thesis.build(prices.held(["issuerReviewMissing"]), facts, None, OBSERVED, engine)
        momentum = result["quarterMomentum"]
        self.assertEqual(momentum["latestQuarter"]["salesGrowthPct"], 25)
        self.assertEqual(momentum["earlierYearToDateExcludingQuarter"]["salesGrowthPct"], 37.5)
        self.assertEqual(momentum["latestQuarter"]["operatingProfitGrowthPct"], -12.5)
        self.assertEqual(momentum["salesGrowthDirection"], "lower")
        self.assertEqual(momentum["operatingGrowthDirection"], "lower")
        self.assertFalse(momentum["usedForValuation"])
        self.assertNotIn("priceRequirement", result)
        changed = deepcopy(raw)
        set_quarter(changed, "prior", 40_000_001, 8_000_000)
        conflict = engine.filings.reconcile(row, changed, PERIOD, OBSERVED)
        self.assertNotIn("quarterComparison", conflict)
        self.assertEqual(conflict["ttm"], facts["ttm"])
        newer = facts | {"eventFlags": [{"receipt": "20261129000001", "title": "[기재정정]분기보고서"}]}
        self.assertNotIn("quarterMomentum", thesis.build(prices.held(["issuerReviewMissing"]), newer, None, OBSERVED, engine))
        self.assertNotIn("quarterMomentum", thesis.build(prices.held(["issuerReviewMissing"]), facts | {"eventFlags": None}, None, OBSERVED, engine))

    def test_nonpositive_profit_is_described_without_manufacturing_growth_percent(self):
        result = growth.compare_period(amounts(100, 5), amounts(90, -3))
        self.assertIsNone(result["operatingProfitGrowthPct"])
        self.assertEqual(result["operatingState"], "turnedProfitable")
        self.assertIsNone(growth.compare_interim(amounts(100, 5), amounts(90, -3), amounts(100, 6), amounts(120, 2)))

    def test_snapshot_matches_scope_receipt_and_direct_prior_only(self):
        prior = {"year": 2025, "reportCode": "11014", "fsDiv": "CFS", "receipt": "20251113000001", "revenue": 100, "operatingProfit": 20}
        current = prior | {"year": 2026, "receipt": "20261113000001", "revenue": 130, "operatingProfit": 21,
                           "priorComparable": {"revenue": 100, "operatingProfit": 20}}
        record = {"code": CODE, "status": "ok", "latestInterim": current, "priorInterim": prior}
        scan = {"code": CODE, "scope": "CFS", "recentReceipt": current["receipt"], "recentGrowth": 25,
                "recentOperatingGrowth": 30}
        result = growth.snapshot_quarter(record, scan, "2026-12-01", "2026-12-17")
        self.assertEqual(result["quarterVsYtdSalesGrowth"], "higher")
        self.assertEqual(result["quarterVsYtdOperatingGrowth"], "lower")
        self.assertNotIn("earlierYearToDateExcludingQuarter", result)
        self.assertFalse(result["usedForValuation"])
        self.assertIsNone(growth.snapshot_quarter(record, scan | {"recentReceipt": "20261202000001"}, "2026-12-01", "2026-12-17"))
        self.assertIsNone(growth.snapshot_quarter(record | {"priorInterim": prior | {"operatingProfit": 19}}, scan, "2026-12-01", "2026-12-17"))


if __name__ == "__main__":
    unittest.main()
