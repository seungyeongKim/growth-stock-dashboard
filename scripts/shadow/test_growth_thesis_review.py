import unittest

import growth_thesis_review as thesis
import growth_review_prices as prices
from test_build_growth_paper_evidence import engine, OBSERVED
from test_growth_review_prices import fixture
from test_run_growth_paper import POLICY


class GrowthThesisReview(unittest.TestCase):
    def setUp(self):
        _, _, self.facts, review = fixture()
        self.result = prices.evaluate(self.facts, review, {"closeWon": 8000, "listedShares": 1200},
                                      OBSERVED, POLICY, engine)
        receipt = self.facts["recentReceipt"]
        self.record = {"receipt": receipt, "source": engine.filings.PUBLIC_DOC + receipt,
                       "section": "Business results", "evidence": "Reported service mix.",
                       "counterpoint": "Customer renewals deteriorate.", "nextCheck": "Check reported cohorts."}

    def build(self, result=None, facts=None, record=None):
        return thesis.build(result or self.result, self.facts if facts is None else facts,
                            self.record if record is None else record, OBSERVED, engine)

    def test_a_report_observation_does_not_clear_a_held_valuation(self):
        result = prices.held(["issuerReviewMissing"])
        observation = self.build(result=result)
        self.assertEqual(observation["evidenceStatus"], "observed")
        self.assertNotIn("priceRequirement", observation)
        self.assertEqual(result["status"], "held")
        self.assertFalse(result["executionEligible"])

    def test_source_matches_current_receipt_and_known_corrections_invalidate(self):
        alien = self.record["source"].replace("dart.fss.or.kr", "example.com")
        self.assertEqual(self.build(record=self.record | {"source": alien})["evidenceStatus"], "notCurrent")
        self.assertEqual(self.build(facts={})["evidenceStatus"], "notCurrent")
        self.assertEqual(self.build(facts=self.facts | {"eventFlags": [
            {"receipt": "20261201000001", "title": "[기재정정]분기보고서"}]})["evidenceStatus"], "notCurrent")
        self.assertEqual(self.build(record={})["evidenceStatus"], "unverified")

    def test_forward_and_inverse_use_same_assumptions(self):
        r = self.result
        self.assertEqual(r["status"], "calculated")
        near_low_value = r | {"closeWon": r["rawReviewCeilingWon"]}
        diagnostic = self.build(result=near_low_value)["priceRequirement"]
        self.assertLessEqual(abs(diagnostic["annualGrowthBps"] - r["assumptions"]["lowGrowthBps"]), 5)
        self.assertEqual(diagnostic["multiple"], r["assumptions"]["lowPER"])
        above = r | {"closeWon": r["rawReviewCeilingWon"] * 2}
        self.assertGreater(self.build(result=above)["priceRequirement"]["annualGrowthBps"], 0)

    def test_no_trend_if_direct_prior_disagrees(self):
        self.assertIn("reportedTrend", self.build())
        self.assertNotIn("reportedTrend", self.build(facts=self.facts | {
            "directPrior": self.facts["directPrior"] | {"salesWon": 1}}))

    def test_growth_event_requires_exact_official_receipt_and_assessment(self):
        receipt = "20261127000001"
        source = engine.filings.PUBLIC_DOC + receipt
        event = {"source": source, "assessment": "Review the revised order and its effect on repeat revenue.",
                 "documentSha256": "a"*64}
        record = self.record | {"growthEventReviews": {receipt: event}}
        self.assertEqual(self.build(record=record)["checkedGrowthReceipts"], [receipt])
        self.assertEqual(self.build(record=record)["checkedGrowthDocumentHashes"], {receipt: "a"*64})
        for invalid in (event | {"source": self.record["source"]}, event | {"assessment": ""}, event | {"documentSha256": ""},
                        event | {"source": source.replace("dart.fss.or.kr", "example.org")}):
            self.assertNotIn("checkedGrowthReceipts", self.build(record=record | {"growthEventReviews": {receipt: invalid}}))
