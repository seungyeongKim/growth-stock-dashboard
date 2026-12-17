from fractions import Fraction
import unittest

import compare_growth_selection_matched as study


def company(n, sales, growth, margin, track=None, *, market="K", scope="CFS", industry="전자부품", year=2016):
    return {"cohort": year, "corp": f"{n:08d}", "code": f"{n:06d}", "name": f"Issuer {n}",
            "market": market, "scope": scope, "industry": industry, "industrySource": "KIND", "currentTrack": track,
            "base": {"receipt": f"{year}1114000001", "sales": sales, "op": 1000},
            "signals": {"recentGrowth": growth, "recentOpMargin": margin}, "y3": None}


def outcome(row, sales, op, date="20191114"):
    return row | {"y3": {"receipt": date + "000001", "sales": sales, "op": op}}


class MatchedGrowthSelection(unittest.TestCase):
    def test_equal_quota_and_missing_outcomes_without_choosing_comparators_by_outcome(self):
        rows = [outcome(company(1, 1000, 15, 14, "verified"), 1331, 1331),
                outcome(company(2, 1100, 50, 6), 2000, 1500), company(3, 1500, 5, 30),
                outcome(company(4, 1300, 9, 9), 2000, 2000)]
        result = study.compare(rows, details=True)
        self.assertEqual(result["cells"][0]["picks"], {
            "salesGrowthOnly": ["000002"], "operatingMarginOnly": ["000003"], "compositeFinancialGate": ["000001"]})
        self.assertEqual(result["matchedKnownWinners"], 3)
        self.assertEqual(result["methods"]["salesGrowthOnly"]["missedKnownInMatchedPool"], 2)
        self.assertEqual(result["methods"]["operatingMarginOnly"]["unknown"], 1)
        self.assertEqual(result["methods"]["operatingMarginOnly"]["precisionBoundsPct"], [0.0, 100.0])
        self.assertEqual(result["methods"]["compositeFinancialGate"]["precisionObservedPct"], 100.0)
        remeasured = study.compare([r | {"y3": None} for r in rows], details=True)
        self.assertEqual(remeasured["cells"], result["cells"])

    def test_groups_cannot_cross_date_board_industry_scope_or_revenue_limit(self):
        rows = [company(1, 1000, 10, 10, "verified"), company(2, 2000, 11, 11),
                company(3, 2001, 100, 100), company(4, 1200, 100, 100, market="Y"),
                company(5, 1200, 100, 100, scope="OFS"), company(6, 1200, 100, 100, industry="반도체"),
                company(7, 1200, 100, 100, year=2019)]
        result = study.compare(rows, Fraction(2), details=True)
        self.assertEqual(len(result["cells"]), 1)
        self.assertEqual(result["matchedCandidates"], 2)
        self.assertEqual(result["cells"][0]["maxRevenueRatio"], 2)
        self.assertEqual(result["cells"][0]["picks"]["salesGrowthOnly"], ["000002"])
        self.assertEqual(study.compare(rows, Fraction(3, 2))["matchedCandidates"], 0)

    def test_year_one_does_not_filter_late_growers_and_year_three_date_is_bound(self):
        base = company(1, 1000, 20, 10) | {"y1": {"sales": 500, "op": -200}}
        self.assertTrue(study.outcome(outcome(base, 1331, 1331))["hit"])
        self.assertFalse(study.outcome(outcome(base, 1330, 1331))["hit"])
        self.assertFalse(study.outcome(outcome(base, 2000, -50))["hit"])
        self.assertIsNone(study.outcome(outcome(base, 2000, -50))["operatingCagrPct"])
        self.assertIsNone(study.outcome(outcome(base, 2000, 2000, "20191121")))
        self.assertIsNone(study.outcome(outcome(base, 2000, 2000, "20181114")))

    def test_methods_may_share_a_pick_and_excluded_winner_stays_visible(self):
        rows = [outcome(company(1, 1000, 15, 14, "verified"), 1400, 1400), company(2, 1100, 10, 11),
                outcome(company(3, 1050, 50, 50, market="Y"), 1600, 1800)]
        result = study.compare(rows, details=True)
        self.assertEqual(result["matchedWinnerOverlap"], {"+".join(study.METHODS): 1})
        self.assertEqual(result["knownWinnersOutsideComparison"], {"noCompositePass": 1})
        self.assertTrue(all(m["missedKnownInAnalysedCohorts"] == 1 for m in result["methods"].values()))

    def test_historical_signals_enter_the_shared_production_gate(self):
        gates = dict(zip(study.SIGNALS, (15, 10, 12, 11, 15, 12, 11, 0), strict=True)) | {"recentOpGrowth": 17}
        self.assertEqual(study.current_track(gates), "verified")
        self.assertIsNone(study.current_track(gates | {"precedingGrowth": 0}))
        self.assertIsNone(study.current_track(gates | {"marginDelta": -5}))
        self.assertEqual(study.current_track(gates | {"recentGrowth": 22, "recentOpMargin": 8, "marginDelta": 1}),
                         "salesWatch")
