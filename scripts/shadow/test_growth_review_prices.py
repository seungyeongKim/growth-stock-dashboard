from copy import deepcopy
import unittest

from test_build_growth_paper_evidence import ANNUAL, CODE, OBSERVED, RECEIPT, envelope, engine, sealed_filings
from test_run_growth_paper import POLICY
import growth_review_prices as research


def fixture():
    src = envelope()
    src["payload"]["rows"][0]["marketQuote"]["listedSharesAtClose"] = 1200
    src = engine.shadow.sealed(src["payload"], src["protocol"])
    _, audit = engine.from_filings(src, sealed_filings(src), {"schema": 1, "reviews": {}}, POLICY, None)
    fact = audit["issuerFacts"][CODE]
    bindings = {k: fact[k] for k in research.BINDING}
    fy, q, prior = (engine.filings.PUBLIC_DOC + fact[k] for k in ("annualReceipt", "recentReceipt", "priorPeriodReceipt"))
    c = {"receipt": ANNUAL, "source": fy, "leaseSpendWon": 1_000_000,
         "pretaxWon": 25_000_000, "cashTaxPaidWon": 100_000}
    review = bindings | {
        "reviewedAt": "2026-11-30T18:00:00+09:00", "status": "reviewed", "scopeComparable": True,
        "earningsReviewed": True, "capitalReviewed": True, "checkedEventReceipts": [],
        "financialBasisSha256": engine.shadow.fingerprint(research.financial_basis(fact)),
        "sources": [fy, q, prior], "shareSources": [q], "nextChecks": ["Check contract receipts."],
        "cashEvidence": {"annual": c, "recent": c | {"receipt": RECEIPT, "source": q, "pretaxWon": 21_000_000},
                         "prior": c | {"receipt": fact["priorPeriodReceipt"], "source": prior, "pretaxWon": 20_000_000}},
        "cashTaxStressBps": 2200, "cashTaxRationale": "Explicit tax timing stress.",
        "earningsAdjustments": {"one-off": {"basis": "grossGainRemovalStress", "sources": [fy, q, prior],
                                           "reason": "Exclude the disposal gain.",
                                           "removeWon": {"annual": 1_000_000, "recent": 500_000, "prior": 250_000}}},
        "issuedShares": 1200, "dilutedShares": 1300,
        "capitalInstruments": {"option": {"kind": "incrementalShareAward", "outstandingBalanceVerified": True,
                                          "receiptBasis": RECEIPT, "incrementalShares": 100, "sources": [q]}},
        "lowPER": 12, "highPER": 15, "lowGrowthBps": 0, "highGrowthBps": 500, "roundDownWon": 100,
        "valuationRationale": "No expansion assumed in the low case."
    }
    return src, audit, fact, review


class ResearchPrices(unittest.TestCase):
    def setUp(self):
        self.source, self.audit, self.facts, self.review = fixture()
        self.quote = {"closeWon": 8000, "listedShares": 1200}

    def evaluate(self, facts=None, review=None, quote=None, when=OBSERVED, **status):
        return research.evaluate(facts if facts is not None else self.facts,
                                 review if review is not None else self.review,
                                 quote if quote is not None else self.quote,
                                 when, POLICY, engine, **status)

    def assert_held(self, result, reason):
        self.assertEqual(result["status"], "held")
        self.assertFalse(result["executionEligible"])
        self.assertIn(reason, result["reasonCodes"])
        self.assertTrue(result["nextChecks"])
        self.assertFalse(any(k in result for k in ("reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon")))

    def test_three_horizons_remove_earnings_then_cap_with_tax_stressed_cash(self):
        result = self.evaluate()
        self.assertEqual(result["annualAndTrailingAdjustedEarningsWon"], {"annual": 22_000_000, "ttm": 23_750_000})
        self.assertEqual(result["cashBridge"]["cashTaxReserveWon"]["ttm"], 5_720_000)
        self.assertEqual(result["cashBridge"]["taxStressedPostInvestmentWon"]["ttm"], 19_380_000)
        self.assertEqual(result["valuationBaseWon"], 15_600_000)
        self.assertEqual(result["dilutedShares"], 1300)
        self.assertEqual(result["reasonCodes"], ["regularPriceWithinCeiling"])
        self.assertEqual(result["reviewCeilingWon"] % 100, 0)
        self.assertFalse(result["executionEligible"])

    def test_high_paid_cash_taxes_are_not_added_back(self):
        self.review["cashEvidence"]["annual"]["cashTaxPaidWon"] = 12_000_000
        result = self.evaluate()
        self.assertEqual(result["cashBridge"]["taxStressedPostInvestmentWon"]["annual"], 21_000_000)

    def test_incomplete_and_changed_inputs_cannot_price(self):
        cases = [
            ({"recentReceipt": "20261114000123"}, "reviewReceiptChanged"),
            ({"eventFlags": None}, "capitalEventCoverageMissing"),
            ({"eventFlags": [{"receipt": "20261201000123"}]}, "capitalOrScopeEventUnreviewed"),
            ({"directPrior": self.facts["directPrior"] | {"ownerWon": 999}}, "periodFinancialsUnreconciled"),
            ({"recent": self.facts["recent"] | {"cfoWon": 999}}, "periodFinancialsUnreconciled"),
            ({"recent": self.facts["recent"] | {"leaseSpendWon": 999}}, "cashTaxOrLeaseUnreconciled"),
        ]
        for changes, reason in cases:
            with self.subTest(reason=reason, changes=changes):
                self.assert_held(self.evaluate(facts=self.facts | changes), reason)
        self.assert_held(self.evaluate(quote=self.quote | {"listedShares": 999}), "shareBasisUnreconciled")
        self.assert_held(self.evaluate(quote={}), "sameDayCloseUnverified")
        self.assert_held(self.evaluate(ready=False), "marketCaptureIncomplete")

    def test_missing_tax_assumption_or_option_balance_holds(self):
        self.assert_held(self.evaluate(review=self.review | {"cashTaxStressBps": None}), "cashTaxAssumptionMissing")
        self.review["capitalInstruments"]["option"]["outstandingBalanceVerified"] = False
        self.assert_held(self.evaluate(), "capitalTermsUnverified")

    def test_no_forced_price_when_normalized_cash_is_negative(self):
        self.review["cashEvidence"]["recent"]["pretaxWon"] = 300_000_000
        self.assert_held(self.evaluate(), "normalizedCashOrEarningsNonPositive")

    def test_convert_and_repay_are_mutually_exclusive(self):
        terms = self.review["capitalInstruments"]["option"]
        self.review["capitalInstruments"] = {"cb": terms | {"kind": "convertibleBond",
            "outstandingPrincipalWon": 1_000_000, "verifiedMinimumConversionPriceWon": 10_000,
            "fullCashSettlementWon": 1_000_000, "settlementMutuallyExclusive": True}}
        result = self.evaluate()
        self.assertEqual({(b["shares"], b["grossCashStressWon"]) for b in result["scenarioBranches"]},
                         {(1300, 0), (1200, 1_000_000)})
        self.review["capitalInstruments"]["cb"]["settlementMutuallyExclusive"] = False
        self.assert_held(self.evaluate(), "capitalTermsUnverified")

    def test_no_price_for_future_or_stale_review(self):
        for stamp in ("2026-12-02T18:00:00+09:00", "2026-07-01T18:00:00+09:00"):
            self.assert_held(self.evaluate(review=self.review | {"reviewedAt": stamp}), "reviewTooOldOrFuture")

    def test_known_hold_preserves_specific_source_and_followup_without_price(self):
        review = self.review | {"status": "hold", "finding": "No comparable licensing income yet."}
        result = self.evaluate(review=review)
        self.assert_held(result, "issuerReviewIncomplete")
        self.assertEqual(result["finding"], review["finding"])
        self.assertEqual(result["nextChecks"][0], self.review["nextChecks"][0])
        self.assertEqual(result["sources"], self.review["sources"])
        self.assert_held(self.evaluate(review={}), "issuerReviewMissing")

    def test_runner_emits_prices_without_authorizing_paper_intents(self):
        registry = {"schema": 1, "reviews": {}, "valuationReviews": {CODE: self.review}}
        assembled, audit = engine.from_filings(self.source, sealed_filings(self.source), registry, POLICY, None)
        self.assertEqual(assembled["issuers"], {})
        state = engine.run(self.source, assembled, POLICY, filing_audit=audit)
        self.assertIsNone(state["report"]["nextIntent"])
        self.assertFalse(state["report"]["realOrders"])
        self.assertEqual(state["report"]["assessments"][CODE]["valuationReview"]["status"], "calculated")
        replay = engine.replay_valuation(state, registry, POLICY, OBSERVED)
        self.assertEqual(replay["counts"], {"calculated": 1})
        broken = deepcopy(state)
        broken["report"]["assessments"][CODE]["closeWon"] = 1
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            engine.replay_valuation(broken, registry, POLICY, OBSERVED)
