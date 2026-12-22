import unittest

import growth_issuer_sector_reference as reference
import replay_growth_joint_requirements as replay


class JointReplay(unittest.TestCase):
    def test_repeated_growth_requires_both_sales_and_margin(self):
        old = {"salesWon": 100, "operatingWon": 10}
        current = {"salesWon": 120, "operatingWon": 12}
        future = {"salesWon": 208, "operatingWon": 20}
        result = replay.outcome(old, current, future)
        self.assertTrue(result["repeatedSalesGrowthMet"])
        self.assertFalse(result["startingMarginHeld"])
        self.assertFalse(result["bothConditionsMet"])
        bankrupt_proxy = replay.outcome(old, current, future | {"operatingWon": -1})
        self.assertTrue(bankrupt_proxy["nonPositiveOperating"])
        self.assertIsNone(bankrupt_proxy["flatMarginAbsoluteErrorPct"])
        counts = replay.summarize([{"outcome": result}, {"outcome": None}])
        self.assertEqual(counts["verifiedEndpoints"], 1)
        self.assertEqual(counts["missingEndpoints"], 1)
        self.assertEqual(counts["repeatedSalesGrowthMet"], 1)

    def test_fixed_historical_reference_and_missing_endpoints(self):
        out = replay.historical(reference.load())
        self.assertFalse(out["forecastVerified"])
        self.assertEqual(out["all"]["verifiedEndpoints"], 143)
        self.assertEqual(out["all"]["bothConditionsMet"], 11)
        self.assertEqual(out["all"]["missingEndpoints"], 447)
        self.assertEqual(out["firstPerCorporation"]["verifiedEndpoints"], 93)
        self.assertEqual(out["firstPerCorporation"]["bothConditionsMet"], 7)


if __name__ == "__main__":
    unittest.main()
