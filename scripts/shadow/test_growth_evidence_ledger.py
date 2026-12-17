import json
from pathlib import Path
import unittest

import growth_evidence_ledger as ledger
import growth_cb_rollforward as cb
import growth_review_prices as prices
from test_build_growth_paper_evidence import original


DAY = "2026-12-16"
RECEIPT = "20261116001006"
FROZEN = Path(__file__).resolve().parents[2] / "research" / "growth-dart-earnings-capital-crosscheck-2026-12-15.json"


def blocks(terms):
    return [("row", ["발행회사", *[r["issuer"] for r in terms]], 1),
            ("row", ["발행가액", *[f'{r["originalFaceWon"]:,}원' for r in terms]], 1),
            ("row", ["전환가격(원/주)", *[f'{r["reportedPriceWon"]:,}원' for r in terms]], 1),
            ("row", ["전환시 발행할 주식의 종류 및 주식수",
                     *[f'기명식 보통주 {r["reportedConvertibleShares"]:,}주' for r in terms]], 1)]


class EvidenceLedgerTests(unittest.TestCase):
    def test_live_paths_preserve_observed_and_reconciled_without_approving(self):
        facts = {"scope": "CFS", "periodEnd": "2026-09-30", "recentReceipt": RECEIPT,
                 "reportedShares": {"allIssuedSharesFloor": 1_000_000}}
        page = {"scope": "CFS", "documentSha256": "a" * 64, "page": [
            {"id": "b" * 64, "category": "earnings", "block": 29, "amountTokensUnverified": ["123억원"]}]}
        audit = {"checks": {"cash": True},
                 "comparisonGaps": {"scope": "CFS", "periodEnd": "2026-09-30", "shareBasis": {"state": "basisMismatch"}}}
        result = prices.held(["issuerReviewMissing"])
        record = ledger.build(DAY, result, facts, audit=audit, progress={RECEIPT: page})
        self.assertEqual([record["topics"][k]["state"] for k in ledger.TOPICS], ["observed", "reconciled", "observed"])
        self.assertEqual(record["topics"]["earnings"]["noteReferences"][0]["sourceBlock"], 29)
        self.assertIn("세후", record["topics"]["earnings"]["nextCheck"])
        self.assertFalse(record["executionEnabled"])
        self.assertNotIn("reviewCeilingWon", record)
        audit["comparisonGaps"]["periodEnd"] = "2025-09-30"
        stale = ledger.build(DAY, result, facts, audit=audit, progress={"20251116001006": page})
        self.assertEqual(stale["topics"]["cash"]["state"], "notVerified")
        self.assertEqual(stale["topics"]["earnings"]["state"], "notVerified")
        with self.assertRaises(ValueError):
            ledger.build(DAY, {**result, "status": "calculated"}, facts)

    def test_new_issuer_contract_in_flat_archive_does_not_impute_outstanding_balance(self):
        terms = [{"issuer": "주식회사 신규후보", "originalFaceWon": 20_000_000, "reportedPriceWon": 4000,
                  "reportedConvertibleShares": 5000},
                 {"issuer": "비상장자회사", "originalFaceWon": 20_000_000, "reportedPriceWon": 5000,
                  "reportedConvertibleShares": 4000}]
        body = "<TABLE>" + "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"
                                   for _, cells, _ in blocks(terms)) + "</TABLE>"
        archive = original(RECEIPT, body)
        facts = {"scope": "OFS", "periodEnd": "2026-09-30", "recentReceipt": RECEIPT}
        review = prices.held(["shareBasisUnreconciled"])
        record = ledger.build(DAY, review, facts, issuer_name="신규후보", raw={"originalDocuments": {RECEIPT: archive}})
        rows = record["topics"]["dilution"]["reportedIssueTerms"]
        self.assertEqual([r["issuerRelation"] for r in rows], ["parent", "otherIssuer"])
        self.assertEqual([r["reviewState"] for r in rows], ["outstandingTermsUnverified", "excludeOtherIssuer"])
        self.assertEqual(record["topics"]["dilution"]["cbBaseline"]["state"], "issueTermsOnly")
        self.assertTrue(all(not r["includedInParentShareBasis"] and not r["outstandingAndMinimumPriceVerified"] for r in rows))
        broken = archive | {"archiveSha256": "missing"}
        unchecked = ledger.build(DAY, review, facts, issuer_name="신규후보", raw={"originalDocuments": {RECEIPT: broken}})
        self.assertEqual(unchecked["topics"]["dilution"]["state"], "notVerified")
        self.assertEqual(unchecked["topics"]["dilution"]["cbBaseline"]["state"], "originalVerificationFailed")

    def test_frozen_six_retains_tse_issuer_roles_and_avoids_double_count_vm(self):
        audited = json.loads(FROZEN.read_bytes())["companies"]
        self.assertEqual(len(audited), 6)
        self.assertTrue(all(r["valuationStatusUnchanged"] == "held" and not r["valuationShareDenominatorApproved"]
                            and r["normalizedOwnerEarningsAdjustmentWon"] is None for r in audited.values()))
        tse_terms = audited["131290"]["capital"]["groupNoteInstruments"]
        rows = ledger.issue_terms(blocks(tse_terms), "티에스이")
        self.assertEqual([(r["issuerRelation"], r["reportedIssueShares"]) for r in rows], [("parent", 418999), ("otherIssuer", 509519)])
        self.assertFalse(any(r["includedInParentShareBasis"] for r in rows))
        vm = audited["089970"]["capital"]["shareBridge"]
        complete_in_basis = sum(vm[k]["value"] for k in ("opening", "converted", "optionsExercised")) == vm["closing"]["value"]
        self.assertEqual(ledger.share_activity_context(issuer="parent", closed_or_issued=True,
                                                      already_in_issued=complete_in_basis), "doNotCountAgain")
        wise = audited["053300"]["capital"]["subsidiaryBonds"]
        self.assertTrue(all(e["laterNotice"]["remainingFaceWon"] == 0 for e in wise))
        self.assertEqual(ledger.share_activity_context(issuer="otherIssuer", closed_or_issued=True, now_verified=True),
                         "excludeOtherIssuer")
        self.assertEqual(ledger.share_activity_context(issuer="parent", closed_or_issued=True), "outstandingTermsUnverified")

    def test_ambiguous_column_and_unsigned_amount_are_not_evidence(self):
        rows = [("row", ["발행회사", "모회사", "타법인"], 1), ("row", ["발행가액", "20,000,000"], 1),
                ("row", ["전환가격(원/주)", "100,000"], 1),
                ("row", ["전환시발행할주식의종류및주식수", "기명식 보통주 200주"], 1)]
        self.assertEqual(ledger.issue_terms(rows, "모회사"), [])
        self.assertEqual(ledger.issue_terms([("row", ["발행회사", "모회사"], 1), *rows[1:]], "모회사"), [])

    def test_funding_table_requires_a_dated_unit_and_unique_issuer(self):
        rows = [("row", ["(기준일 :", "2026년 09월 30일", ")", "(단위 : 원, 주)"], 4),
                ("row", ["종류", "회차", "발행일", "만기일", "권면", "종류", "기간", "조건", "미상환사채"], 5),
                ("row", ["전환비율 (%)", "전환가액", "권면", "전환가능주식수"], 5),
                ("row", ["무보증 사모 전환사채", "1", "2026.05.20", "2031.05.20", "30,000,000,000", "보통주",
                         "2027.05.20 ~ 2031.04.20", "100", "58,879", "30,000,000,000", "509,519", "-"], 5),
                ("row", ["발행회사", "증권종류", "발행방법", "발행일자", "권면", "이자율", "등급", "만기일", "상환 여부", "주관회사"], 8),
                ("row", ["(주)타이거일렉", "회사채", "사모", "2026.05.20", "30,000,000", "0", "-", "2031.05.20", "미상환", "1CB"], 8)]
        out, = ledger.funding_terms(rows, "타이거일렉", "2026-09-30")
        self.assertEqual((out["reportedOutstandingFaceWon"], out["reportedConvertibleShares"]), (30_000_000_000, 509519))
        self.assertEqual(out["reviewState"], "reviewOutstandingTerms")
        self.assertFalse(out["includedInParentShareBasis"])
        self.assertEqual(ledger.funding_terms(rows, "타이거일렉", "2026-06-30"), [])
        self.assertEqual(ledger.funding_terms(rows + [("row", ["다른회사", *rows[-1][1][1:]], 8)],
                                             "타이거일렉", "2026-09-30"), [])
        _, valid = ledger.classify_balance(rows, "2026-09-30", "타이거일렉")
        self.assertEqual((valid["state"], valid["parentBalanceCount"], valid["unmatchedTables"]),
                         ("reviewableParentBalance", 1, 0))
        _, other = ledger.classify_balance(rows, "2026-09-30", "티에스이")
        self.assertEqual((other["state"], other["otherIssuerBalanceCount"]), ("otherIssuerBalanceOnly", 1))
        _, mismatch = ledger.classify_balance(rows, "2026-06-30", "타이거일렉")
        self.assertEqual((mismatch["state"], mismatch["unmatchedTables"]), ("balanceTableUnreconciled", 1))
        weak = rows + [("row", rows[3][1][:-1], 5)]
        _, partial = ledger.classify_balance(weak, "2026-09-30", "타이거일렉")
        self.assertEqual((partial["state"], partial["parentBalanceCount"], partial["unmatchedTables"]),
                         ("reviewableParentBalance", 1, 1))

    def test_scaled_period_end_balance_is_displayed_but_not_a_rollforward_seed(self):
        rows = [("row", ["(기준일 :", "2026년 09월 30일", ")", "(단위 : 백만원, 주)"], 4),
                ("row", ["종류", "회차", "발행일", "만기일", "권면", "종류", "기간", "조건", "미상환사채"], 5),
                ("row", ["전환비율 (%)", "전환가액", "권면", "전환가능주식수"], 5),
                ("row", ["무보증 사모 전환사채", "1", "2026.07.22", "2031.07.22", "100,000", "보통주",
                         "2027.07.22 ~ 2031.06.22", "100", "238,664", "100,000", "418,999", "-"], 5),
                ("row", ["발행회사", "증권종류", "발행방법", "발행일자", "권면", "이자율", "등급", "만기일", "상환 여부", "주관회사"], 8),
                ("row", ["(주)티에스이", "회사채", "사모", "2026.07.22", "100,000", "0", "-", "2031.07.22", "미상환", "-"], 8)]
        terms, diagnostic = ledger.classify_balance(rows, "2026-09-30", "티에스이")
        term, = terms
        self.assertEqual(diagnostic["state"], "parentBalanceReportedInScaledUnits")
        self.assertEqual((term["reportedOutstandingFaceWon"], term["balanceScaleWon"]), (100_000_000_000, 1_000_000))
        self.assertEqual(cb.baselines([term | {"receipt": RECEIPT, "documentSha256": "a" * 64}]), [])
        self.assertFalse(term["includedInParentShareBasis"])

    def test_derivative_net_shows_both_sides_of_same_period_without_implying_adjustment(self):
        rows = [
            ["당분기", "(단위 : 천원)"], ["", "3개월", "누적"],
            ["파생상품평가이익(금융수익)", "75", "120"], ["파생상품평가손실(금융원가)", "(20)", "0"],
            ["파생상품거래이익(금융수익)", "0", "10"], ["파생상품거래손실(금융원가)", "0", "30"],
        ]
        heading = [("heading", ["연결재무제표 주석"], None)]
        table = [("row", row, 1) for row in rows]
        bridge = ledger.interim_bridge(heading + table, "CFS")
        self.assertEqual(bridge["derivativeNetWon"], 100_000)
        self.assertIsNone(bridge["normalizedOwnerEarningsAdjustmentWon"])
        self.assertIsNone(ledger.interim_bridge(heading + table, "OFS"))
        self.assertIsNone(ledger.interim_bridge(heading + table[:-1], "CFS"))
        self.assertIsNone(ledger.interim_bridge(heading + table + [table[-1]], "CFS"))
        raw = {"originalDocuments": {RECEIPT: original(RECEIPT, "<TITLE>연결재무제표 주석</TITLE><TABLE>" +
                                                        "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>"
                                                                for r in rows) + "</TABLE>")}}
        facts = {"scope": "CFS", "periodEnd": "2026-09-30", "recentReceipt": RECEIPT, "hasInterim": True}
        result = prices.held(["issuerReviewMissing"])
        evidence = ledger.build(DAY, result, facts, raw=raw)
        self.assertEqual(evidence["topics"]["earnings"]["derivativeBridge"]["derivativeNetWon"], 100_000)
        self.assertIn("세금", evidence["topics"]["earnings"]["nextCheck"])
        self.assertEqual(evidence["valuationStatus"], "held")

    def test_missing_document_is_not_a_missing_or_unreadable_balance_table(self):
        facts = {"scope": "OFS", "periodEnd": "2026-09-30", "recentReceipt": RECEIPT}
        for raw, evidence, expected in (
            (None, facts, "originalNotRequested"),
            ({"issue": "openDartRequestFailed"}, {}, "originalCollectionFailed"),
            ({"originalDocuments": {}}, facts, "originalCollectionFailed"),
            ({"originalDocuments": {}}, facts | {"recentReceipt": "20261216000001"}, "reportBasisUnverified"),
        ):
            with self.subTest(expected=expected):
                terms, diag = ledger.original_review(raw, evidence, DAY, "발행사")
                self.assertEqual(terms, [])
                self.assertEqual(diag["state"], expected)
                self.assertFalse(diag["usedForValuation"])

    def test_verified_original_without_a_readable_cb_table_never_reports_no_cb(self):
        facts = {"scope": "OFS", "periodEnd": "2026-09-30", "recentReceipt": RECEIPT}
        for body, expected in (("<P>미상환 전환사채 발행현황</P>", "balanceTableUnreconciled"),
                               ("<P>당사의 자금 조달</P>", "noBalanceEvidenceObserved")):
            with self.subTest(body=body):
                terms, diag = ledger.original_review({"originalDocuments": {RECEIPT: original(RECEIPT, body)}},
                                                      facts, DAY, "발행사")
                self.assertEqual(terms, [])
                self.assertEqual(diag["state"], expected)
                self.assertEqual(diag["receipt"], RECEIPT)
                self.assertRegex(diag["documentSha256"], r"^[a-f0-9]{64}$")

    def test_amount_mismatch_stays_in_the_next_check_but_does_not_clear_the_hold(self):
        facts = {"scope": "CFS", "periodEnd": "2026-09-30"}
        audit = {"receiptBasis": {"recent": {"cashRows": {"cashTaxPaidWon": {"won": 900}}}},
                 "comparisonGaps": {**facts, "cashRowsNeedingReview": [
                     {"state": "amountMismatch", "field": "cashTaxPaidWon", "statementWon": 1000, "originalWon": 900}]}}
        cash = ledger.build(DAY, prices.held(["cashTaxOrLeaseUnreconciled"]), facts, audit=audit)["topics"]["cash"]
        self.assertEqual(cash["state"], "observed")
        self.assertIn("납부 법인세", cash["nextCheck"])
