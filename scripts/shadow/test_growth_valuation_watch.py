from datetime import date, timedelta
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import growth_valuation_watch as watch
from test_build_growth_paper_evidence import CODE, engine, OBSERVED, original
from test_growth_review_prices import fixture
from test_run_growth_paper import POLICY
import growth_review_prices as prices


DAY = OBSERVED.date()
TODAY = DAY.isoformat()
NEXT = (DAY+timedelta(days=1)).isoformat()
TRACKS = POLICY["entryTracks"]


class ValuationWatch(unittest.TestCase):
    def setUp(self):
        _, _, self.facts, self.review = fixture()
        self.mark = {"priceWon": 8000, "listedSharesAtClose": 1200}
        self.result = prices.evaluate(self.facts, self.review, {"closeWon": 8000, "listedShares": 1200},
                                      OBSERVED, POLICY, engine)
        self.assertEqual(self.result["status"], "calculated")
        self.row = {"financialStatus": "financialPass", "track": TRACKS[0], "metrics": {
            "scope": self.facts["scope"], "annualReceipt": self.facts["annualReceipt"],
            "recentReceipt": self.facts["recentReceipt"], "sales": float(self.facts["recent"]["salesWon"]),
            "op": float(self.facts["recent"]["operatingWon"]), "recentGrowth": 15.0, "operatingMargin": 18.0}}
        self.hashes = {self.facts[k]: "a"*64 for k in ("annualReceipt", "recentReceipt", "priorPeriodReceipt")}

    def notice(self, session=TODAY, rows=None):
        return {"through": (date.fromisoformat(session)-timedelta(days=1)).isoformat(), "notices": rows or {}}

    def fresh(self):
        record = watch.seed(CODE, "Sample", TODAY, self.result)
        watch.monitor(record, self.row, self.mark, self.notice(), TODAY, TRACKS)
        watch.finish(record, self.result, self.facts, self.review, TODAY, full_review=True, full_hashes=self.hashes, corp="12345678")
        self.assertEqual(record["state"], "recalculated")
        self.assertEqual(record["normalizedHistorySummary"]["distinctPeriods"], 1)
        self.assertEqual(record["valueRevisionSummary"]["observations"], 1)
        return record

    def follow(self, record, row=None, quote=None, notice=None, session=NEXT):
        return watch.monitor(record, self.row if row is None else row, self.mark if quote is None else quote,
                             self.notice(session) if notice is None else notice, session, TRACKS)

    def test_unchanged_basis_has_daily_price_comparison_even_outside_shortlist(self):
        prior = self.fresh()
        previous_required = prior["currentValuationScenarios"]["requiredGrowthAtClose"][0]["annualGrowthBps"]
        archived = {"valuationWatch": watch.publish({CODE: prior}, TODAY), "companies": {}}
        records = watch.load(archived)
        self.assertEqual(watch.light_codes(records, set()), {CODE})
        current = self.follow(records[CODE], quote=self.mark | {"priceWon": self.result["reviewCeilingWon"]})
        self.assertEqual(current["state"], "unchangedBasis")
        self.assertEqual(current["pricePosition"], "withinCeiling")
        self.assertEqual(watch.observation_rows(records)[CODE]["closeWon"], self.result["reviewCeilingWon"])
        self.assertEqual(current["lastFullReviewOn"], TODAY)
        self.assertNotEqual(current["currentValuationScenarios"]["requiredGrowthAtClose"][0]["annualGrowthBps"], previous_required)
        self.assertEqual(current["currentValuationScenarios"]["scenarios"], prior["currentValuationScenarios"]["scenarios"])
        self.assertEqual(current["valueRevisionSummary"]["observations"], 1)

    def test_growth_change_and_missing_notices_remove_current_upper_bound_but_keep_history(self):
        old = self.fresh()
        invalid = self.row | {"financialStatus": "recentFail", "track": None}
        self.follow(old, row=invalid)
        self.assertIn("growthScreenChanged", old["reasons"])
        self.assertNotIn("currentReviewCeilingWon", old)
        self.assertNotIn("currentValuationScenarios", old)
        self.assertEqual(old["lastApproved"]["reviewCeilingWon"], self.result["reviewCeilingWon"])
        self.assertFalse(watch.observation_rows({CODE: old}))
        old = self.fresh()
        watch.monitor(old, self.row, self.mark, None, NEXT, TRACKS)
        self.assertIn("noticeCoverageIncomplete", old["reasons"])
        watch.finish(old, self.result, self.facts, self.review, NEXT, full_review=True, full_hashes=self.hashes)
        self.assertEqual(old["state"], "detailedReviewHeld")
        self.assertNotIn("currentReviewCeilingWon", old)

    def test_business_notice_requires_specific_thesis_evidence_before_new_valuation(self):
        rec = self.fresh()
        receipt = DAY.strftime("%Y%m%d")+"000099"
        issue = {"receipt": receipt, "title": "단일판매 공급계약", "kind": "business"}
        self.follow(rec, notice=self.notice(NEXT, {receipt: issue}))
        self.assertIn("newMaterialFilings", rec["reasons"])
        watch.finish(rec, self.result, self.facts, self.review, NEXT, full_review=True, full_hashes=self.hashes)
        self.assertIn(receipt, rec["pendingNotices"])
        self.assertEqual(rec["state"], "detailedReviewHeld")
        watch.capture_business_notice(rec, NEXT, lambda r: original(r, "<P>Contract evidence.</P>"))
        proof = rec["pendingNotices"][receipt]
        self.assertEqual(proof["originalStatus"], "capturedForInterpretation")
        thesis = {"evidenceStatus": "observed", "receipt": self.facts["recentReceipt"], "checkedGrowthReceipts": [receipt],
                  "checkedGrowthDocumentHashes": {receipt: "0"*64}}
        self.follow(rec)
        watch.finish(rec, self.result | {"thesisReview": thesis}, self.facts, self.review, NEXT,
                     full_review=True, full_hashes=self.hashes)
        self.assertIn(receipt, rec["pendingNotices"])
        thesis["checkedGrowthDocumentHashes"][receipt] = proof["documentSha256"]
        reviewed = self.result | {"thesisReview": thesis}
        self.follow(rec)
        watch.finish(rec, reviewed, self.facts, self.review, NEXT, full_review=True, full_hashes=self.hashes)
        self.assertEqual(rec["state"], "recalculated")
        self.assertEqual(rec["pendingNotices"], {})
        self.assertEqual(rec["lastApproved"]["asOf"], NEXT)

    def test_changed_financials_requires_new_detailed_result_and_original_hashes(self):
        rec = self.fresh()
        changed = self.row | {"metrics": self.row["metrics"] | {"sales": 175_000_000}}
        self.follow(rec, row=changed)
        self.assertIn("financialBasisChanged", rec["reasons"])
        watch.finish(rec, self.result, self.facts, self.review, NEXT)
        self.assertNotIn("currentReviewCeilingWon", rec)
        watch.finish(rec, self.result, self.facts, self.review, NEXT, full_review=True, full_hashes={})
        self.assertIn("originalProofUnavailable", rec["reasons"])
        self.assertNotIn("currentReviewCeilingWon", rec)

    def test_reconciled_cash_and_sales_change_reprices_instead_of_reusing_old_ceiling(self):
        rec = self.fresh()
        changed = deepcopy(self.facts)
        changed["recent"]["salesWon"] += 5_000_000
        changed["annual"]["cfoWon"] -= 5_000_000
        changed_review = deepcopy(self.review)
        changed_review["financialBasisSha256"] = engine.shadow.fingerprint(prices.financial_basis(changed))
        row = self.row | {"metrics": self.row["metrics"] | {"sales": changed["recent"]["salesWon"]}}
        self.follow(rec, row=row)
        watch.finish(rec, self.result, self.facts, self.review, NEXT, full_review=True, full_hashes=self.hashes)
        self.assertIn("currentBasisMismatch", rec["reasons"])
        self.assertNotIn("currentReviewCeilingWon", rec)
        new = prices.evaluate(changed, changed_review, {"closeWon": 8000, "listedShares": 1200},
                              OBSERVED+timedelta(days=1), POLICY, engine)
        self.assertEqual(new["status"], "calculated")
        new_hashes = {r: "b"*64 for r in self.hashes}
        self.follow(rec, row=row)
        watch.finish(rec, new, changed, changed_review, NEXT, full_review=True, full_hashes=new_hashes)
        self.assertEqual(rec["state"], "recalculated")
        self.assertLess(rec["currentReviewCeilingWon"], self.result["reviewCeilingWon"])
        self.assertEqual(rec["lastValueChange"]["previousCeilingWon"], self.result["reviewCeilingWon"])
        self.assertEqual(rec["lastApproved"]["documentHashes"], new_hashes)

    def test_no_quote_forces_historical_label_without_evicting_and_round_robin_is_bounded(self):
        rec = self.fresh()
        expired = (DAY + timedelta(days=300)).isoformat()
        book = watch.publish({CODE: rec}, expired)
        self.assertIn(CODE, watch.load({"valuationWatch": book}))
        self.assertEqual(rec["state"], "notMonitoredThisSession")
        self.assertNotIn("currentCloseWon", rec)
        self.assertNotIn("currentReviewCeilingWon", rec)
        rows = {f"{i:06d}": {"lastMonitoredOn": TODAY if i == 0 else None} for i in range(4)}
        with patch.object(watch, "LIGHT_LIMIT", 2):
            self.assertEqual(watch.light_codes(rows, set()), {"000001", "000002"})
        with self.assertRaisesRegex(ValueError, "preserve"):
            watch.load({"valuationWatch": book | {"executionEnabled": True}})

    def test_business_original_budget_prioritizes_unattempted_receipts(self):
        rec = self.fresh()
        receipt = DAY.strftime("%Y%m%d")+"000099"
        records = {f"{i:06d}": rec | {"pendingNotices": {receipt: {"receipt": receipt, "kind": "business",
                   "lastOriginalAttempt": TODAY if i == 0 else None}}} for i in range(4)}
        self.assertEqual(watch.business_codes(records, records.keys(), NEXT), ["000001", "000002"])

    def test_notice_window_page_mismatch_does_not_count_as_coverage(self):
        record = self.fresh()
        receipt = DAY.strftime("%Y%m%d")+"000099"
        corp = "01234567"
        payload = {"status": "000", "page_no": 1, "total_page": 1, "total_count": 1,
                   "list": [{"rcept_no": receipt, "rcept_dt": receipt[:8], "report_nm": "단일판매 공급계약", "corp_code": corp}]}
        fetch = Mock(return_value=json.dumps(payload))
        scan = SimpleNamespace(DART="https://example.test", fetch=fetch)
        result = watch.notice_index(record, corp, NEXT, engine.filings, scan, "test")
        self.assertEqual(result["notices"][receipt]["kind"], "business")
        fetch.return_value = json.dumps(payload | {"total_page": 2})
        self.assertIsNone(watch.notice_index(record, corp, NEXT, engine.filings, scan, "test"))
        fetch.return_value = json.dumps({"status": "013"})
        self.assertEqual(watch.notice_index(record, corp, NEXT, engine.filings, scan, "test")["notices"], {})


if __name__ == "__main__":
    unittest.main()
