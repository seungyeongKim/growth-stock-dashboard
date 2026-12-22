import unittest
from copy import deepcopy
from datetime import timedelta

import growth_auto_review as auto
import growth_review_prices as prices
import growth_note_progress as progress
from test_build_growth_paper_evidence import engine, OBSERVED, original
from test_growth_review_prices import fixture
from test_run_growth_paper import POLICY


NAMES = {"cfoWon": "영업활동현금흐름", "tangibleSpendWon": "유형자산의취득",
         "intangibleSpendWon": "무형자산의취득", "leaseSpendWon": "리스부채의상환",
         "cashTaxPaidWon": "법인세납부", "pretaxWon": "법인세비용차감전순이익"}


def official_fixture(facts, *, proof=True, risk="", fx=False):
    raw = {}
    tests = {"annual": ("annualReceipt", "당기", "당기말"), "recent": ("recentReceipt", "당분기", "당분기말"),
             "prior": ("priorPeriodReceipt", "당분기", "당분기말")}
    for period, (key, term, end) in tests.items():
        values = facts[period]
        def row(name, cells):
            return "<TR>" + "".join(f"<TD>{v}</TD>" for v in (name, *cells)) + "</TR>"
        unit = "<P>(단위:달러)</P>" if fx else "<P>(단위:원)</P>"
        pretax_columns = [values["pretaxWon"], 1] if period == "annual" else [2, values["pretaxWon"], 1, 3]
        body = "<TITLE>연결 포괄손익계산서</TITLE>" + unit + "<TABLE>" + row(NAMES["pretaxWon"], pretax_columns) + "</TABLE>"
        body += "<TITLE>연결 현금흐름표</TITLE>" + unit + "<TABLE>"
        for k in sorted(auto.CASH_KEYS - {"pretaxWon"}):
            n = values[k] if k == "cfoWon" else -values[k]
            body += row(NAMES[k], [n, "111"])
        body += "</TABLE><TITLE>연결재무제표 주석</TITLE>"
        if proof:
            body += f"<P>{term} 중 일회성 손익은 없습니다.</P><P>{term} 중 연결범위의 변동이 없습니다.</P>"
            body += f"<P>{end} 현재 잠재적 보통주는 없습니다.</P>"
        body += risk
        raw[facts[key]] = original(facts[key], body)
    return {"originalDocuments": raw}


class AutoReviewTest(unittest.TestCase):
    def setUp(self):
        _, _, self.facts, self.review = fixture()
        self.facts["scope"] = "CFS"
        self.facts["reportedShares"]["commonIssuedShares"] = 1200
        for period, values in self.review["cashEvidence"].items():
            self.facts[period].update({k: values[k] for k in prices.CASH_FIELDS})
        self.facts["directPrior"] = self.facts["prior"].copy()
        self.quote = {"closeWon": 8000, "listedShares": 1200}

    def build(self, raw=None, quote=None):
        return auto.build(self.facts, raw or official_fixture(self.facts), quote or self.quote, OBSERVED, engine, engine.filings)

    def test_document_backed_record_can_price_but_never_execute(self):
        proof, audit = self.build()
        self.assertEqual(audit["status"], "readyForValuation")
        self.assertTrue(all(audit["checks"].values()))
        self.assertEqual(audit["receiptBasis"]["recent"]["cashRows"]["pretaxWon"]["won"], 21_000_000)
        result = prices.evaluate(self.facts, proof, self.quote, OBSERVED, POLICY, engine)
        self.assertEqual(result["status"], "calculated")
        self.assertFalse(result["executionEligible"])

    def test_accounting_review_can_be_retained_when_share_basis_blocks_price(self):
        proof,audit = self.build(quote={"closeWon":8000,"listedShares":1199})
        self.assertIsNone(proof)
        self.assertIn("autoDilutionUnresolved",audit["reasonCodes"])
        accounting=audit["accountingReview"]
        self.assertTrue(accounting["accountingOnly"])
        result=prices.evaluate(self.facts,accounting,self.quote,OBSERVED,POLICY,engine)
        self.assertEqual(result["status"],"held")
        self.assertNotIn("reviewCeilingWon",result)
        self.assertGreater(prices.reviewed_fundamentals(self.facts,accounting,OBSERVED,POLICY,engine)["selected"],0)

    def test_silence_and_reported_extraordinary_gain_are_holds(self):
        for raw in (official_fixture(self.facts, proof=False),
                    official_fixture(self.facts, risk="<TABLE><TR><TD>유형자산처분이익</TD><TD>123,000,000</TD></TR></TABLE>")):
            proof, audit = self.build(raw)
            self.assertIsNone(proof)
            self.assertIn("autoEarningsUnresolved", audit["reasonCodes"])
            self.assertTrue(audit["nextChecks"])

    def test_money_unit_and_inconsistent_open_dart_cash_never_price(self):
        raw = official_fixture(self.facts, fx=True)
        _, missing = self.build(raw)
        self.assertIn("autoCashReconciliationPending", missing["reasonCodes"])
        self.assertTrue(all(row["state"] == "originalRowUnverified" and row["originalWon"] is None
                            for row in missing["comparisonGaps"]["cashRowsNeedingReview"]))
        raw = official_fixture(self.facts)
        expected = self.facts["recent"]["cashTaxPaidWon"]
        self.facts["recent"]["cashTaxPaidWon"] = 2
        proof, mismatch = self.build(raw)
        details, = mismatch["comparisonGaps"]["cashRowsNeedingReview"]
        self.assertEqual((details["state"], details["statementWon"], details["originalWon"]), ("amountMismatch", 2, expected))
        self.assertEqual(details["receipt"], self.facts["recentReceipt"])
        self.assertFalse(mismatch["comparisonGaps"]["clearanceImplied"])
        self.assertIsNone(proof)

    def test_cash_tax_refund_matches_positive_original_cash_inflow(self):
        self.facts["recent"]["cashTaxPaidWon"] = -14_940_550
        raw = official_fixture(self.facts)
        _, audit = self.build(raw)
        recent = audit["receiptBasis"]["recent"]
        self.assertEqual(recent["cashRows"]["cashTaxPaidWon"]["won"], -14_940_550)
        self.assertTrue(recent["cashMatch"]["cashTaxPaidWon"])

    def test_payment_caption_requires_signed_comparative_and_matching_api_amounts(self):
        def archives(comparative):
            raw = official_fixture(self.facts)
            prior, recent = self.facts["priorPeriodReceipt"], self.facts["recentReceipt"]
            for receipt, replacement in ((prior, "<TD>법인세의납부</TD><TD>100000</TD><TD>111</TD>"),
                                         (recent, f"<TD>법인세환급(납부)</TD><TD>-100000</TD><TD>{comparative}</TD>")):
                body = auto.notes.unwrap(auto.notes.base64.b64decode(raw["originalDocuments"][receipt]["zipBase64"]), receipt)
                text = auto.notes.text_bytes(body).replace("<TD>법인세납부</TD><TD>-100000</TD><TD>111</TD>", replacement)
                raw["originalDocuments"][receipt] = original(receipt, text)
            return raw

        proof, audited = self.build(archives("(100,000)"))
        self.assertIsNotNone(proof)
        self.assertTrue(audited["checks"]["cash"])
        self.assertEqual(audited["cashTaxPresentation"]["paymentWon"], 100_000)
        self.assertEqual(audited["cashTaxPresentation"]["previousInterpretationWon"], -100_000)
        self.assertTrue(audited["receiptBasis"]["prior"]["cashMatch"]["cashTaxPaidWon"])
        for ambiguous in ("100000", "(99,999)", "-"):
            proof, held = self.build(archives(ambiguous))
            self.assertIsNone(proof)
            self.assertNotIn("cashTaxPresentation", held)
        self.facts["directPrior"]["cashTaxPaidWon"] = 99_999
        self.assertNotIn("cashTaxPresentation", self.build(archives("(100,000)"))[1])

    def test_cash_trend_remains_available_with_other_holds_but_not_missing_comparable_cash(self):
        proof, audit = self.build(official_fixture(self.facts, proof=False))
        self.assertIsNone(proof)
        trend = audit["cashTrend"]
        self.assertFalse(trend["usedForValuation"])
        g = trend["growthAlignment"]
        self.assertFalse(g["normalizedFutureCashVerified"])
        self.assertEqual(g["cashChangeWon"], g["cfoChangeWon"]-g["investmentAndLeaseChangeWon"])
        self.facts["directPrior"]["salesWon"] += 1
        self.assertNotIn("growthAlignment", self.build(official_fixture(self.facts, proof=False))[1]["cashTrend"])
        self.facts["directPrior"]["salesWon"] -= 1
        self.assertEqual(trend["periods"]["recent"]["cashAfterInvestmentAndFinancingLeaseWon"],
                         self.facts["recent"]["cfoWon"] - sum(self.facts["recent"][k] for k in auto.CASH_OUTFLOWS))
        self.facts["directPrior"]["cfoWon"] += 1
        self.assertNotIn("cashTrend", self.build()[1])

    def test_generic_lease_caption_is_accepted_only_with_financing_context(self):
        record = [("text", ["연결 현금흐름표"], ""),
                  ("text", ["(단위: 원)"], ""),
                  ("row", ["영업활동 현금흐름", "100", "150"], ""),
                  ("row", ["리스료의 지급", "(5,212,000)", "0"], "")]
        unrelated = [("row", ["투자활동현금흐름", "-100", "0"], "")]
        financing = [("row", ["재무활동으로 인한 현금흐름", "(4,364,214,300)", "(810,750,000)"], ""),
                     ("row", ["리스료의 지급", "(11,814,300)", "(4,750,000)"], "")]
        for other in (record, record + unrelated):
            self.assertNotIn("leaseSpendWon", auto.source_rows(other, "CFS", True, engine.filings))
        self.assertEqual(auto.source_rows(record + financing, "CFS", True, engine.filings)
                         ["leaseSpendWon"]["won"], 11_814_300)
        duplicate = financing + financing[-1:]
        self.assertNotIn("leaseSpendWon", auto.source_rows(record + duplicate, "CFS", True, engine.filings))

    def test_truncated_notes_preserve_cash_match_but_never_enable_pricing(self):
        risk = "".join(f"<P>20{i:02d}.01 전환사채를 100억원 발행하였습니다.</P>"
                       for i in range(auto.notes.LIMIT + 1))
        proof, audit = self.build(official_fixture(self.facts, risk=risk))
        self.assertIsNone(proof)
        self.assertFalse(audit["checks"]["originals"])
        self.assertTrue(audit["checks"]["cash"])
        self.assertNotIn("autoCashReconciliationPending", audit["reasonCodes"])

    def test_completed_objective_findings_can_price_and_changed_original_resets(self):
        # Distinct explicit zero rows exercise paging beyond the old fixed preview cap.
        count = progress.PAGE_SIZE + 6
        risk = "<TABLE>" + "".join(
            f"<TR><TD>유형자산처분이익</TD><TD>0.{i*'0'}원</TD></TR>" for i in range(1, count + 1)) + "</TABLE>"
        raw = official_fixture(self.facts, risk=risk)
        first, _ = progress.update(raw, self.facts, None, OBSERVED.date().isoformat())
        proof, pending = auto.build(self.facts, raw, self.quote, OBSERVED, engine, engine.filings, checkpoint=first)
        self.assertIsNone(proof)
        self.assertFalse(pending["checks"]["originals"])
        self.assertTrue(pending["checks"]["cash"])
        following = OBSERVED + timedelta(days=1)
        complete, _ = progress.update(raw, self.facts, first, following.date().isoformat())
        proof, audited = auto.build(self.facts, raw, self.quote, following, engine, engine.filings, checkpoint=complete)
        self.assertTrue(all(audited["checks"].values()))
        self.assertTrue(audited["receiptBasis"]["recent"]["resolutionProgress"]["checkpointValidated"])
        self.assertEqual(audited["receiptBasis"]["recent"]["resolutionProgress"]["topics"]["earnings"]["resolved"], count)
        actual = prices.evaluate(self.facts, proof, self.quote, following, POLICY, engine)
        self.assertEqual(actual["status"], "calculated")
        self.assertFalse(actual["executionEligible"])
        altered = deepcopy(complete)
        altered["documents"][self.facts["recentReceipt"]]["reviewedFindings"][0]["decision"] = "requiresEvidence"
        self.assertIsNone(auto.build(self.facts, raw, self.quote, following, engine, engine.filings, checkpoint=altered)[0])
        changed = official_fixture(self.facts, risk=risk + "<P>일회성 처분이익 123억원을 인식하였습니다.</P>")
        reset, _ = progress.update(changed, self.facts, complete, following.date().isoformat())
        proof, audited = auto.build(self.facts, changed, self.quote, following, engine, engine.filings, checkpoint=reset)
        self.assertIsNone(proof)
        self.assertFalse(audited["checks"]["originals"])
        self.assertFalse(audited["checks"]["earnings"])

    def test_all_indexed_nonzero_findings_are_still_held(self):
        risk = "".join(f"<P>일회성 처분이익 {i}억원을 인식하였습니다.</P>" for i in range(1, 31))
        raw = official_fixture(self.facts, risk=risk)
        first, _ = progress.update(raw, self.facts, None, OBSERVED.date().isoformat())
        following = OBSERVED + timedelta(days=1)
        complete, _ = progress.update(raw, self.facts, first, following.date().isoformat())
        proof, audit = auto.build(self.facts, raw, self.quote, following, engine, engine.filings, checkpoint=complete)
        self.assertIsNone(proof)
        self.assertTrue(audit["checks"]["originals"])
        self.assertFalse(audit["checks"]["earnings"])
        self.assertTrue(audit["checks"]["scope"])
        self.assertEqual(audit["receiptBasis"]["recent"]["resolutionProgress"]["topics"]["earnings"]["unresolved"], 30)

    def test_share_mismatch_new_filing_and_missing_prior_prevent_pricing(self):
        _, shares = self.build(quote=self.quote | {"listedShares": 1201})
        self.assertIn("autoDilutionUnresolved", shares["reasonCodes"])
        self.assertEqual(shares["comparisonGaps"]["shareBasis"]["state"], "basisMismatch")
        self.assertEqual(shares["comparisonGaps"]["shareBasis"]["verifiedListed"], 1201)
        self.facts["eventFlags"] = [{"receipt": "20261201000005"}]
        self.assertIn("autoEventCoveragePending", self.build()[1]["reasonCodes"])
        raw = official_fixture(self.facts)
        del raw["originalDocuments"][self.facts["priorPeriodReceipt"]]
        _, missing = self.build(raw)
        self.assertIn("autoStatementProofMissing", missing["reasonCodes"])
        gap, = missing["comparisonGaps"]["originalGaps"]
        self.assertEqual(gap["receipt"], self.facts["priorPeriodReceipt"])

    def test_same_period_note_comparisons_do_not_impute_missing_or_adjustments(self):
        self.facts["directPrior"]["cfoWon"] += 10
        notes = official_fixture(self.facts, risk="<P>당기 중 일회성 처분 이익 50억원을 인식하였습니다.</P>")
        proof, audit = self.build(notes)
        gap, = audit["comparisonGaps"]["priorComparisonsNeedingReview"]
        self.assertEqual((gap["field"], gap["state"]), ("cfoWon", "amountMismatch"))
        self.assertEqual(gap["directReceipt"], self.facts["priorPeriodReceipt"])
        self.assertFalse(audit["comparisonGaps"]["earnings"]["adjustmentClaimed"])
        self.assertIsNone(proof)
