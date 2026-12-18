import unittest

from review_growth_issuer_sector_basis import company_history, peer_groups


def point(y, sales, op):
    return {"receipt": f"{y}1110000001", "sales": sales, "op": op}


class IssuerSectorResearch(unittest.TestCase):
    def test_missing_years_and_conflicting_anchors_never_become_continuous_growth(self):
        a = {"code": "123456", "corp": "12345678", "scope": "CFS", "cohort": 2019,
             "base": point(2019, 100, 10), "y1": point(2020, 110, 11), "y3": point(2022, 150, 18)}
        b = a | {"cohort": 2021, "base": point(2021, 120, 12), "y1": point(2022, 151, 18),
                 "y3": point(2024, 200, -1)}
        result = company_history([a, b])
        self.assertEqual(result["conflictingYears"], [2022])
        self.assertEqual(result["oneYearComparisons"], 2)
        self.assertEqual(result["longestConsecutiveBothGrowth"], 2)
        self.assertEqual(result["nonPositiveOperatingYears"], 1)
        with self.assertRaises(ValueError):
            company_history([a, b | {"scope": "OFS"}])

    def test_strict_sector_market_scope_and_sparse_holdout(self):
        a = {"year": 2019, "corp": "12345678", "code": "123456", "scope": "CFS", "market": "K",
             "entryReceipt": "20191110000001", "exitEps9m": 100, "entryAnnualizedNineMonthEpsMultiple": 15,
             "exitAnnualizedNineMonthEpsMultiple": 10}
        b = a | {"year": 2021, "corp": "87654321", "code": "654321", "exitEps9m": -10, "exitAnnualizedNineMonthEpsMultiple": None}
        p = {"entrySector": "G4530", "entryMarket": "K", "scope": "CFS", "entryReceipt": a["entryReceipt"], "salesWon": 1000}
        k = lambda r: (r["year"], r["corp"], r["code"])
        result, _ = peer_groups({"rows": [a,b]}, {k(a): p, k(b): p})
        self.assertEqual(result["strictMatched"], 2)
        self.assertEqual(result["entrySectorMarketScopeGroups"][0]["nonPositiveExitEps"], 1)
        self.assertEqual(result["entrySectorMarketScopeGroups"][0]["exitMultipleProxy"]["n"], 1)
        self.assertEqual(result["otherCohortComparison"]["comparable"], 0)
        mismatch, _ = peer_groups({"rows": [a,b]}, {k(a): p | {"entryMarket": "Y"}})
        self.assertEqual(mismatch["strictMatched"], 0)
        self.assertEqual(mismatch["excluded"], {"historicalMarketOrScopeMismatch": 1, "datedSectorOrMarketMissing": 1})
