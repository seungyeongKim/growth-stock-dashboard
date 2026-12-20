from copy import deepcopy
import unittest

import growth_normalized_history as history
import growth_review_prices as prices
from test_growth_review_prices import fixture
from test_build_growth_paper_evidence import engine, OBSERVED
from test_run_growth_paper import POLICY


CORP = "12345678"


class NormalizedHistory(unittest.TestCase):
    def setUp(self):
        _, _, self.facts, self.review = fixture()
        self.result = prices.evaluate(self.facts, self.review, {"closeWon": 8000, "listedShares": 1200}, OBSERVED, POLICY, engine)
        self.hashes = {self.facts[k]: "a"*64 for k in ("annualReceipt", "recentReceipt", "priorPeriodReceipt")}
        self.session = OBSERVED.date().isoformat()

    def test_deduplication_and_held_evidence(self):
        record = {}
        args = self.result, self.facts, self.review, CORP, self.session, self.hashes
        history.retain(record, *args)
        self.assertEqual(record["normalizedHistorySummary"]["distinctPeriods"], 1)
        self.assertFalse(record["normalizedHistorySummary"]["accountingDilutedEps"])
        self.assertEqual(record["normalizedHistorySummary"]["comparisonStatus"], "priorComparablePeriodMissing")
        original = deepcopy(record)
        history.retain(record, self.result | {"closeWon": 10000}, *args[1:])
        self.assertEqual(record, original)
        history.retain(record, self.result | {"status": "held"}, *args[1:])
        self.assertEqual(record, original)
        self.assertIsNone(history.point(self.result, self.facts, self.review, CORP, self.session, {}))
        self.assertIsNone(history.point(self.result | {"valuationBaseWon": 1}, *args[1:]))

    def test_year_comparison_requires_same_receipt_and_share_and_adjustment_basis(self):
        current = history.point(self.result, self.facts, self.review, CORP, self.session, self.hashes)
        prior = deepcopy(current)
        prior["periodEnd"] = "2025-09-30"
        prior["firstReviewedOn"] = "2025-11-30"
        prior["receipts"] = {"annualReceipt": "20250323000123", "recentReceipt": current["receipts"]["priorPeriodReceipt"],
                             "priorPeriodReceipt": "20241114000111"}
        prior["documentHashes"] = {r: "a"*64 for r in prior["receipts"].values()}
        prior["periodAdjustedOwnerWon"] //= 2
        prior["valuationBaseWon"] = min(prior[k] for k in ("annualAdjustedOwnerWon", "periodAdjustedOwnerWon", "annualStressedCashWon", "periodStressedCashWon"))
        def seal(p):
            return p | {"basisId": history.digest({k: v for k, v in p.items() if k not in ("basisId", "firstReviewedOn")})}
        def compare(p):
            return history.summarize({"schema": 1, "basis": history.BASIS, "usedForValuation": False, "observations": [seal(p), current]})
        self.assertEqual(compare(prior)["comparisonStatus"], "comparableReviewedBasis")
        self.assertGreater(compare(prior)["adjustedOwnerGrowthPct"], 90)
        self.assertEqual(compare(prior | {"dilutedShares": 1400})["comparisonStatus"], "shareBasisChanged")
        self.assertEqual(compare(prior | {"cashTaxStressBps": 2000})["comparisonStatus"], "normalizationPolicyChanged")
        other = prior["receipts"] | {"recentReceipt": "20251115000009"}
        self.assertEqual(compare(prior | {"receipts": other, "documentHashes": {r: "a"*64 for r in other.values()}})["comparisonStatus"], "priorComparablePeriodMissing")
