from copy import deepcopy
from fractions import Fraction
import unittest

import growth_value_scenarios as scenarios
import growth_review_prices as prices
import growth_value_adjustments as value
import growth_thesis_review as thesis
import replay_growth_value_scenarios as replay
import verify_growth_publication as verify
from test_growth_review_prices import fixture
from test_build_growth_paper_evidence import engine, OBSERVED
from test_run_growth_paper import POLICY
from test_growth_first_entry import CODE as ENTRY_CODE, BOARD, FRI, mark


class ConditionalValue(unittest.TestCase):
    def test_approved_ranges_and_inverse_reuse_the_original_formula(self):
        _, _, facts, review = fixture()
        result = prices.evaluate(facts, review, {"closeWon": 8000, "listedShares": 1200}, OBSERVED, POLICY, engine)
        report = scenarios.build(result, as_of="2026-12-17")
        self.assertFalse(report["changesValuation"])
        self.assertFalse(report["futureGrowthForecastVerified"])
        self.assertFalse(report["terminalMultipleVerified"])
        self.assertTrue(report["unapprovedDownsideStress"])
        self.assertTrue(all(not s["usedForValuation"] and s["growthBps"] < result["assumptions"]["lowGrowthBps"]
                            and s["stressPresentMinWon"] <= result["rawReviewCeilingWon"] for s in report["unapprovedDownsideStress"]))
        self.assertEqual(report["scenarios"][0]["presentReviewValueMinWon"], result["rawReviewCeilingWon"])
        self.assertEqual(report["scenarios"][0]["historicalReference"]["bothAssumptionsObserved"], 6)
        self.assertFalse(report["scenarios"][0]["historicalReference"]["usedForValuation"])
        self.assertTrue(all("historicalReference" in s for s in report["unapprovedDownsideStress"]))
        self.assertEqual(report["scenarios"][-1]["presentReviewValueMaxWon"], result["improvementScenarioWon"])
        old = thesis.observed_branch(result)
        self.assertTrue(all(report["requiredGrowthAtClose"][0][k] == v for k, v in old.items()))
        higher = scenarios.build(result | {"closeWon": result["improvementScenarioWon"]*3}, as_of="2026-12-18")
        self.assertEqual(higher["pricePosition"], "aboveReviewedUpperPresentValue")
        self.assertTrue(all(r["aboveModelGrowthLimit"] for r in higher["requiredGrowthAtClose"]))
        self.assertEqual(higher["scenarios"], report["scenarios"])
        self.assertEqual(higher["unapprovedDownsideStress"], report["unapprovedDownsideStress"])
        earlier = scenarios.build(result, as_of="2026-12-10")
        self.assertFalse(any("historicalReference" in s for s in earlier["scenarios"] + earlier["unapprovedDownsideStress"]))
        self.assertEqual(earlier["reviewCeilingWon"], report["reviewCeilingWon"])
        self.assertIsNone(scenarios.build(result | {"status": "held"}))
        self.assertIsNone(scenarios.build(result | {"rawReviewCeilingWon": result["rawReviewCeilingWon"]+1}))

    def test_cash_and_share_branches_must_be_complete_and_worst_branch_prices_close(self):
        assumptions = {"lowGrowthBps": 0, "highGrowthBps": 500, "lowPER": 10, "highPER": 15,
                       "valueYears": 3, "valueReturnBps": 1200, "assumedFeeBpsPerSide": 25}
        branches = [{"name": "bond:convert", "shares": 1200, "grossCashStressWon": 0, "settlements": {"bond": "convert"}},
                    {"name": "bond:cash", "shares": 1000, "grossCashStressWon": 4_000_000, "settlements": {"bond": "cash"}}]
        base = 2_000_000
        ranges = value.bounds(assumptions, base, branches, assumptions)
        result = {"status": "calculated", "executionEligible": False, "assumptions": assumptions, "valuationBaseWon": base,
                  "issuedShares": 1000, "dilutedShares": 1200, "scenarioBranches": branches, "closeWon": 10000,
                  "reviewCeilingWon": ranges["entryCeilingWon"], "rawReviewCeilingWon": ranges["entryCeilingWon"],
                  "improvementScenarioWon": ranges["upperValueWon"]}
        report = scenarios.build(result)
        self.assertTrue(report["cashStressInPresentValue"])
        self.assertEqual(report["scenarios"][0]["terminalGrossPerShareMinWon"], 16666)
        self.assertEqual(report["scenarios"][0]["terminalGrossPerShareMaxWon"], 20000)
        separately = [scenarios.required_at_multiple(10000, base, 10, 3, 1200, 25, [b])["terminalBaseEarningsWon"] for b in branches]
        self.assertEqual(report["requiredGrowthAtClose"][0]["terminalBaseEarningsWon"], max(separately))
        self.assertIsNone(scenarios.build(result | {"scenarioBranches": branches[:1]}))
        cap=report["capitalSensitivity"]
        self.assertFalse(cap["newProceedsOrEarningsIncluded"])
        self.assertFalse(cap["changesValuation"])
        hurdle=Fraction(112,100)**3; fee=Fraction(9975,10025)
        for m in cap["minimumExitMultiples"]:
            earnings=base*Fraction(10000+m["growthBps"],10000)**3
            required=max((Fraction(10000*b["shares"],1)/fee+b["grossCashStressWon"])*hurdle/earnings for b in branches)
            self.assertGreaterEqual(Fraction(m["minimumExitMultipleHundredths"],100),required)
            self.assertLess(Fraction(m["minimumExitMultipleHundredths"]-1,100),required)
        for s in cap["shareCapacityScenarios"]:
            earnings=base*Fraction(10000+s["growthBps"],10000)**3
            expected=min(max(0,int((earnings*s["exitMultiple"]/hurdle-b["grossCashStressWon"])*fee/10000))-b["shares"] for b in branches)
            self.assertEqual(s["additionalShareHeadroom"],expected)
        verify.verify_capital_sensitivity(result|{"valuationScenarios":report})
        broken=deepcopy(report)
        broken["capitalSensitivity"]["shareCapacityScenarios"][0]["additionalShareHeadroom"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified exit multiple"):
            verify.verify_capital_sensitivity(result|{"valuationScenarios":broken})
        lower=scenarios.build(result|{"closeWon":1000})
        self.assertGreater(lower["capitalSensitivity"]["shareCapacityScenarios"][0]["additionalShareHeadroom"],0)

    def test_archived_math_only_accepts_exact_same_share_only_basis(self):
        _, _, facts, review = fixture()
        result = prices.evaluate(facts, review, {"closeWon": 8000, "listedShares": 1200}, OBSERVED, POLICY, engine)
        # Fixture uses option awards only; a convertible cash branch cannot be reconstructed
        # from the compact archive even if the old price fields were retained.
        case = {"reviewBasis": {k: result[k] for k in (*replay.PRICE_KEYS, "sources")},
                "closeWon": result["closeWon"], "issuedShares": result["issuedShares"]}
        match = replay.matches_old_basis(result, case, review, OBSERVED)
        self.assertIsNotNone(scenarios.build(result | match))
        archived = case | {"code": ENTRY_CODE, "market": BOARD}
        later = result | {"closeWon": 8500}
        quote = mark(FRI, closing=8500, shares=1200)
        self.assertIsNotNone(replay.matches_old_basis(later, archived, review, FRI, current_quote=quote))
        self.assertIsNone(replay.matches_old_basis(later, archived, review, FRI, current_quote=quote | {"listedSharesAtClose": 1201}))
        self.assertIsNone(replay.matches_old_basis(later, archived, review, FRI))
        changed = deepcopy(review)
        instrument = next(iter(changed["capitalInstruments"].values()))
        instrument["kind"] = "convertibleBond"
        self.assertIsNone(replay.matches_old_basis(result, case, changed, OBSERVED))


if __name__ == "__main__":
    unittest.main()
