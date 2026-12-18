from copy import deepcopy
import unittest

import review_growth_assumption_basis as audit


def fixture(exit_eps=150):
    def filing(year, eps):
        receipt = f"{year}1101000001"
        return {"status": "verified", "receipt": receipt, "year": year, "scope": "CFS",
                "expectedSalesWon": 10000, "salesWon": 10000, "currentEps9m": eps,
                "source": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}",
                "viewer": f"https://dart.fss.or.kr/report/viewer.do?rcpNo={receipt}"}
    a, b = filing(2019, 100), filing(2022, exit_eps)
    evidence = {(r["receipt"], r["year"], r["scope"], r["expectedSalesWon"]): r.copy() for r in (a, b)}
    row = {"year": 2019, "code": "123456", "name": "Test", "market": "KOSPI", "track": "growth", "scope": "CFS",
           "entry": "2019-11-04", "end": "2022-11-04", "symbol": "123456.KS", "status": "paired",
           "openBasis": "verified", "priceStatus": "measured", "entryOpenWon": 1000,
           "baseEps9m": 100, "year3Eps9m": exit_eps, "epsProof": {"atEntry": a, "atExit": b},
           "stockPct": float((audit.dec(1200)/audit.dec(600)*audit.FACTOR-1)*100)}
    previous = row | {"status": "measured", "endpointSources": ["https://fchart.stock.naver.com/?symbol=123456"]}
    archive = {"code": row["code"], "scope": "CFS", "market": "KOSPI", "corp": "123",
               "base": {"receipt": a["receipt"], "sales": 10000}, "y3": {"receipt": b["receipt"], "sales": 10000}}
    price = {"symbol": row["symbol"], "splits": [], "bars": {row["entry"]: [1000, 1000, 600, 1],
                                                             row["end"]: [1400, 1500, 1200, 1]}}
    return row, archive, previous, evidence, price


class AssumptionReplay(unittest.TestCase):
    def test_market_multiple_uses_raw_price_not_adjusted_return(self):
        r = audit.paired_row(*fixture())
        self.assertEqual(r["entryAnnualizedNineMonthEpsMultiple"], 7.5)
        self.assertEqual(r["exitAnnualizedNineMonthEpsMultiple"], 7.5)
        self.assertAlmostEqual(r["realizedEpsCagrPct"], 14.4714, places=3)
        self.assertTrue(audit.price_target_met(r))
        self.assertNotEqual(r["adjustedReturnPct"], r["priceOnlyNetReturnPct"])
        self.assertEqual(audit.model_entry(r, 5, 12), audit.model_entry(r | {"exitCloseWon": 1, "exitEps9m": -1}, 5, 12))

    def test_mismatched_basis_is_not_counted(self):
        row, archive, previous, evidence, price = fixture()
        for changed in (price | {"splits": [["2020-01-01", 2]]}, price | {"symbol": "other"}):
            self.assertIsNone(audit.paired_row(row, archive, previous, evidence, changed))
        altered = deepcopy(row)
        altered["epsProof"]["atExit"]["currentEps9m"] = 500
        self.assertIsNone(audit.paired_row(altered, archive, previous, evidence, price))
        altered_price = deepcopy(price)
        altered_price["bars"][row["end"]][2] = 1300
        self.assertIsNone(audit.paired_row(row, archive, previous, evidence, altered_price))

    def test_losses_and_missing_outcomes_are_distinct(self):
        profit = audit.paired_row(*fixture())
        loss = audit.paired_row(*fixture(-1))
        self.assertIsNone(loss["exitAnnualizedNineMonthEpsMultiple"])
        self.assertFalse(audit.achieved_eps(loss, -20))
        self.assertFalse(audit.achieved_multiple(loss, 8))
        result = audit.summarize([profit, loss], 4)
        self.assertEqual((result["paired"], result["unpaired"], result["exitNonPositiveEps"]), (2, 2, 1))
        self.assertEqual(result["growthRateAchievement"]["5"], {"met": 1, "observedPct": 50.0, "plannedBoundsPct": [25.0, 75.0]})
        self.assertEqual(result["exitMultipleProxy"]["n"], 1)
        self.assertEqual(result["exitMultipleThresholds"]["8"]["observedAtOrAbove"], 0)


if __name__ == "__main__":
    unittest.main()
