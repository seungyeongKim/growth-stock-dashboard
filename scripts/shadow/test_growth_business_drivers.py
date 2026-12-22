from copy import deepcopy
from decimal import Decimal
import unittest

import growth_business_drivers as drivers
import growth_review_prices as prices
import growth_thesis_review as thesis
import growth_value_scenarios as scenarios
import growth_joint_requirements as joint
import verify_growth_publication as verify
from test_growth_review_prices import fixture
from test_build_growth_paper_evidence import OBSERVED, engine
from test_run_growth_paper import POLICY


class GrowthDrivers(unittest.TestCase):
    def setUp(self):
        _, _, self.facts, review = fixture()
        self.result = prices.evaluate(self.facts, review, {"closeWon": 8000, "listedShares": 1200}, OBSERVED, POLICY, engine)

    def test_exact_operating_bridge_does_not_infer_causal_or_organic_growth(self):
        old = {"salesWon": 1000, "operatingWon": 100}
        for new, label, effects in (({"salesWon": 1500, "operatingWon": 170}, "salesLed", (50, 20)),
                                    ({"salesWon": 1100, "operatingWon": 200}, "marginLed", (10, 90)),
                                    ({"salesWon": 1200, "operatingWon": 80}, "notBothGrowingFromProfit", (20, -40))):
            split = drivers.operating_split(new, old)
            self.assertEqual(split["classification"], label)
            self.assertEqual((split["salesEffectWon"], split["marginEffectWon"]), effects)
            self.assertEqual(sum(effects), split["operatingChangeWon"])
        turned = drivers.operating_split(old, old | {"operatingWon": -10})
        self.assertEqual(turned["classification"], "turnedProfitable")

    def test_owner_and_pretax_bridges_require_direct_comparative_and_never_normalize(self):
        facts = deepcopy(self.facts)
        facts["recent"]["pretaxWon"] = 30_000_000
        facts["prior"]["pretaxWon"] = facts["directPrior"]["pretaxWon"] = 20_000_000
        b = drivers.reported(facts, OBSERVED)
        self.assertFalse(b["organicGrowthVerified"])
        self.assertFalse(b["usedForValuation"])
        o = b["ownerBridge"]
        self.assertFalse(o["normalizedOwnerGrowthVerified"])
        self.assertEqual(o["pretaxChangeWon"], 10_000_000)
        self.assertEqual(o["ownerChangeWon"], b["operating"]["operatingChangeWon"] + o["ownerLessOperatingChangeWon"])
        facts["directPrior"]["pretaxWon"] += 1
        self.assertNotIn("pretaxChangeWon", drivers.reported(facts, OBSERVED)["ownerBridge"])
        facts["directPrior"]["ownerWon"] += 1
        self.assertNotIn("ownerBridge", drivers.reported(facts, OBSERVED))
        facts["directPrior"]["salesWon"] += 1
        self.assertIsNone(drivers.reported(facts, OBSERVED))

    def test_required_business_scale_only_from_reviewed_same_basis(self):
        b = drivers.requirements(self.result, self.facts, OBSERVED, engine)
        self.assertIsNotNone(b)
        self.assertFalse(b["forecastVerified"])
        self.assertFalse(b["terminalMultipleVerified"])
        self.assertFalse(b["changesValuation"])
        for row in b["rows"]:
            required = row["requiredTerminalBaseWon"]
            demand = row["requiredTerminalSalesAtSameConversionWon"]
            self.assertGreaterEqual(Decimal(demand) * b["reviewedBaseWon"] / b["trailingSalesWon"], required)
            self.assertGreaterEqual(Decimal(row["requiredConversionAtFlatSalesBps"]) / 10000 * b["trailingSalesWon"], required)
        held = prices.held(["issuerReviewMissing"])
        self.assertIsNone(drivers.requirements(held, self.facts, OBSERVED, engine))
        t = thesis.build(held, self.facts, None, OBSERVED, engine)
        self.assertIn("reportedGrowthDrivers", t)
        self.assertNotIn("businessPriceRequirement", t)
        wrong = deepcopy(self.facts)
        wrong["ttm"]["salesWon"] += 1
        self.assertIsNone(drivers.requirements(self.result, wrong, OBSERVED, engine))
        wrong = deepcopy(self.facts)
        wrong["priorPeriodReceipt"] = "20251115000001"
        self.assertIsNone(drivers.requirements(self.result, wrong, OBSERVED, engine))
        self.assertIsNone(drivers.requirements(self.result | {"rawReviewCeilingWon": self.result["rawReviewCeilingWon"] + 1}, self.facts, OBSERVED, engine))
        updated = self.facts | {"eventFlags": [{"receipt": "20261129000001", "title": "[기재정정]분기보고서"}]}
        self.assertNotIn("reportedGrowthDrivers", thesis.build(held, updated, None, OBSERVED, engine))

    def test_publication_rejects_requirement_tampering_and_held_prices(self):
        result = self.result | {"thesisReview": thesis.build(self.result, self.facts, None, OBSERVED, engine),
                                "valuationScenarios": scenarios.build(self.result)}
        verify.verify_rows({"executionEnabled": False, "companies": {"000001": result}, "counts": {"calculated": 1}}, "test")
        invalid = deepcopy(result)
        invalid["thesisReview"]["businessPriceRequirement"]["rows"][0]["requiredTerminalSalesAtSameConversionWon"] += 1
        with self.assertRaisesRegex(ValueError, "Unverified business requirement"):
            verify.verify_rows({"executionEnabled": False, "companies": {"000001": invalid}, "counts": {"calculated": 1}}, "test")
        held = prices.held(["issuerReviewMissing"]) | {"thesisReview": result["thesisReview"]}
        with self.assertRaisesRegex(ValueError, "held company"):
            verify.verify_rows({"executionEnabled": False, "companies": {"000001": held}, "counts": {"held": 1}}, "test")

    def test_joint_requirement_preserves_binding_and_both_cash_and_owner_constraints(self):
        b = drivers.requirements(self.result, self.facts, OBSERVED, engine)
        j = b["jointEarningsCashRequirement"]
        self.assertFalse(j["forecastVerified"])
        self.assertEqual(j["limitingComponents"], ["annualStressedCashWon"])
        self.assertEqual(j["reviewedComponents"]["trailingAdjustedOwnerWon"], 23_750_000)
        self.assertEqual(j["reviewedComponents"]["trailingStressedCashWon"], 19_380_000)
        self.assertEqual(j["conditionalTerminalSalesWon"], b["trailingSalesWon"] * j["observedYtdSalesWon"]**3 // j["priorYtdSalesWon"]**3)
        for r in j["rows"]:
            target = r["requiredTerminalBaseWon"]
            self.assertEqual(r["requiredSalesToCoverBothAtUnchangedTrailingConversionsWon"],
                             max(r["requiredSalesAtUnchangedTrailingOwnerConversionWon"], r["requiredSalesAtUnchangedTrailingCashConversionWon"]))
            for metric, growth in (("trailingAdjustedOwnerWon", "requiredAnnualOwnerGrowthBps"),
                                   ("trailingStressedCashWon", "requiredAnnualCashGrowthBps")):
                start, g = j["reviewedComponents"][metric], r[growth]
                self.assertGreaterEqual(start*(10000+g)**3, target*10000**3)
                self.assertLess(start*(9999+g)**3, target*10000**3)
            self.assertEqual(r["cashShortfallAtObservedSalesAndConversionWon"], max(0, target-j["conditionalTerminalStressedCashWon"]))
        growth = drivers.reported(self.facts, OBSERVED)
        self.assertIsNone(joint.build(b, growth, self.result | {"cashBridge": {}}))
        self.assertIsNone(joint.build(b, growth, self.result | {"status": "held"}))
        self.assertIsNone(joint.calculate(b, growth | {"recentReceipt": "20261111000000"}, j["reviewedComponents"]))
        self.assertIsNone(joint.calculate(b, growth, j["reviewedComponents"] | {"annualStressedCashWon": 0}))
        self.assertEqual(joint.growth_bps(100, 100, 3), 0)
        self.assertEqual(joint.growth_bps(1000, 729, 3), -1000)

    def test_joint_requirement_tampering_is_rejected(self):
        r = self.result | {"thesisReview": thesis.build(self.result, self.facts, None, OBSERVED, engine),
                           "valuationScenarios": scenarios.build(self.result)}
        section = {"executionEnabled": False, "companies": {"000001": r}, "counts": {"calculated": 1}}
        verify.verify_rows(section, "test")
        j = r["thesisReview"]["businessPriceRequirement"]["jointEarningsCashRequirement"]
        j["rows"][0]["cashShortfallAtObservedSalesAndConversionWon"] += 1
        with self.assertRaisesRegex(ValueError, "Unverified business requirement"):
            verify.verify_rows(section, "test")


if __name__ == "__main__":
    unittest.main()
