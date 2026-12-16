from datetime import date
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import growth_cb_rollforward as cb
import growth_filing_notes as notes


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "research/growth-dart-earnings-capital-crosscheck-2026-12-15.json"
CORP = "01236532"
PERIOD = "2026-09-30"
REPORT = "20261111000395"
SESSION = "2026-12-16"
TITLE = "전환사채(해외전환사채포함)발행후만기전사채취득"


def data_row(receipt, title=TITLE, corp=CORP):
    return {"corp_code": corp, "rcept_no": receipt, "report_nm": title, "rcept_dt": receipt[:8]}


def catalog(*rows, **changes):
    return {"status": "000", "total_count": len(rows), "page_no": 1, "total_page": 1, "list": list(rows)} | changes


def archive(receipt, event, *, currency="KRW : South-Korean Won", memo="사채 취득금액 지급일입니다."):
    rows = [["전환사채(해외전환사채)", str(event["series"]), "회차"], ["발행일자", event["issueDate"]],
            ["주당 전환가액(원)", f"{event['conversionPriceWon']:,}"], ["- 취득일자", event["acquisitionDate"]],
            ["- 취득한 사채의 권면(전자등록)총액 (통화단위)", f"{event['coveredFaceWon']:,}", currency],
            ["3. 취득후 사채의 권면(전자등록)총액 (통화단위)", f"{event['remainingFaceWon']:,}", currency],
            ["2. 사채 취득금액 (통화단위)", f"{event['paidIncludingInterestWon']:,}", currency],
            ["7. 기타 투자판단에 참고할 사항", memo]]
    tables = "<TABLE>" + "".join("<TR>" + "".join(f"<TE>{cell}</TE>" for cell in row) + "</TR>" for row in rows) + "</TABLE>"
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr(f"{receipt}.xml", f"<DOCUMENT>{tables}</DOCUMENT>")
    return notes.archive_item(buf.getvalue(), receipt)


class CBRollforwardTest(unittest.TestCase):
    def setUp(self):
        rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["companies"]["053300"]["capital"]["subsidiaryBonds"]
        self.events = [row["laterNotice"] for row in rows]
        self.terms = [{"issuerRelation": "parent", "series": q["series"], "issueDate": q["issueDate"],
                       "periodEnd": PERIOD, "receipt": q["receipt"], "documentSha256": q["sectionSha256"],
                       "reportedOutstandingFaceWon": q["outstandingFaceWon"], "reportedConversionPriceWon": q["reportedPriceWon"]}
                      for q in (row["quarterEnd"] for row in rows)]
        self.report = data_row(REPORT, "분기보고서 (2026.09)")
        self.filings = SimpleNamespace(fetch_original=Mock(), fetch_original_native=Mock())
        self.docs = {e["receipt"]: archive(e["receipt"], e) for e in self.events}

    def capture(self, index, *, terms=None, docs=None):
        self.fetch = Mock(return_value=json.dumps(index).encode())
        scan = SimpleNamespace(fetch=self.fetch, DART="https://opendart.fss.or.kr/api")
        return cb.capture(self.terms if terms is None else terms, CORP, SESSION,
                          {"materialEventDocuments": self.docs if docs is None else docs}, scan, self.filings, "test-key")

    def test_real_wise_numbers_match_two_separate_series_and_exclude_valuation(self):
        out = self.capture(catalog(self.report, *(data_row(e["receipt"], TITLE + f"(제{e['series']}회차)") for e in self.events)))
        self.assertEqual(out["state"], "reportedBuybackReconciled")
        self.assertEqual(out["coverageThrough"], "2026-12-15")
        self.assertFalse(out["usedForValuation"])
        self.assertFalse(out["cancellationVerified"])
        self.assertIsNone(out["fullFutureCashSettlementWon"])
        self.assertIsNone(out["minimumConversionPriceWon"])
        for b, original in zip(out["bonds"], self.events, strict=True):
            self.assertEqual(b["reportedFaceAfterLastBuybackWon"], 0)
            self.assertEqual(b["reportedFaceEffectiveDate"], "2026-11-30")
            event, = b["reconciledBuybacks"]
            self.assertEqual(event["reportedAcquisitionPaymentWon"], original["paidIncludingInterestWon"])
            self.assertEqual(event["conversionPriceWon"], original["conversionPriceWon"])
        self.fetch.assert_called_once_with("https://opendart.fss.or.kr/api/list.json", {
            "crtfc_key": "test-key", "corp_code": CORP, "bgn_de": "20261001", "end_de": "20261215",
            "page_no": 1, "page_count": 100, "last_reprt_at": "N"}, attempts=1, timeout=10)
        self.filings.fetch_original.assert_not_called()

    def test_other_issuer_or_issue_terms_do_not_enter_this_company_baseline(self):
        excluded = [self.terms[0] | {"issuerRelation": "otherIssuer"},
                    {k: v for k, v in self.terms[1].items() if k != "reportedOutstandingFaceWon"}]
        self.assertIsNone(self.capture(catalog(self.report), terms=excluded))
        self.fetch.assert_not_called()

    def test_unavailable_catalog_does_not_claim_a_covered_window(self):
        for index in (catalog(self.report, total_count=2), catalog(self.report, total_page=2, total_count=101),
                      catalog(self.report, data_row("20261216000001")), catalog(data_row("20261130900864")),
                      catalog(self.report | {"corp_code": "11112222"}), {"status": "013"},
                      catalog(self.report, self.report)):
            with self.subTest(index=index):
                out = self.capture(index)
                self.assertEqual(out["state"], "coverageUnavailable")
                self.assertIsNone(out["coverageThrough"])
                self.assertNotIn("reportedFaceAfterLastBuybackWon", out["bonds"][0])

    def test_no_notices_does_not_claim_a_current_balance(self):
        out = self.capture(catalog(self.report))
        self.assertEqual(out["state"], "noRelevantNoticeInWindow")
        self.assertIsNone(out["bonds"][0]["reportedFaceAfterLastBuybackWon"])

    def test_conversion_adjustment_correction_or_new_periodic_report_preserves_hold(self):
        for title in ("전환청구권행사", "전환가액의조정", "[기재정정]" + TITLE, "[기재정정]분기보고서"):
            with self.subTest(title=title):
                out = self.capture(catalog(self.report, data_row("20261112000221", title), data_row(self.events[0]["receipt"])))
                self.assertEqual(out["state"], "unresolvedNotices")
                self.assertIsNone(out["bonds"][0]["reportedFaceAfterLastBuybackWon"])
                self.assertEqual(out["unresolvedNotices"][0]["title"], title)

    def test_invalid_original_or_event_never_supplies_last_reported_balance(self):
        e = self.events[0]
        receipt = e["receipt"]
        cases = [archive(receipt, e | {"issueDate": "2024-01-01"}),
                 archive(receipt, e | {"acquisitionDate": "2026-12-01"}),
                 archive(receipt, e | {"conversionPriceWon": 1234}),
                 archive(receipt, e | {"remainingFaceWon": 1}),
                 archive(receipt, e, currency="USD"),
                 archive(receipt, e, memo="채권회수 예정일입니다."),
                 self.docs[receipt] | {"archiveSha256": "0" * 64},
                 self.docs[receipt] | {"receipt": self.events[1]["receipt"]}]
        for item in cases:
            with self.subTest(digest=item.get("archiveSha256")):
                out = self.capture(catalog(self.report, data_row(receipt)), docs={receipt: item})
                self.assertEqual(out["state"], "unresolvedNotices")
                self.assertIsNone(out["bonds"][0]["reportedFaceAfterLastBuybackWon"])

    def test_downloads_single_eligible_original_and_rejects_conflicting_series_label(self):
        receipt = self.events[0]["receipt"]
        self.filings.fetch_original.return_value = self.docs[receipt]
        out = self.capture(catalog(self.report, data_row(receipt, TITLE + "(제9회차)")), docs={})
        self.filings.fetch_original.assert_called_once()
        self.assertEqual(self.filings.fetch_original.call_args.args[:2], (receipt, "20261216"))
        self.assertEqual(out["unresolvedNotices"][0]["reason"], "instrumentOrEffectiveDateMismatch")

    def test_ambiguous_order_for_the_same_instrument_does_not_confirm_zero(self):
        event = self.events[0]
        other = "20261130900999"
        out = self.capture(catalog(self.report, data_row(event["receipt"]), data_row(other)),
                           docs=self.docs | {other: archive(other, event)})
        self.assertEqual(out["state"], "unresolvedNotices")
        self.assertIsNone(out["bonds"][0]["reportedFaceAfterLastBuybackWon"])

    def test_index_covers_before_quarterly_publication_and_all_pages(self):
        from_, through = date.fromisoformat(PERIOD), date(2026, 12, 15)
        rows = [self.report] + [data_row(f"20261001{i:06}", "공급계약") for i in range(99)]
        fetch = Mock(side_effect=[catalog(*rows, total_count=101, total_page=2),
                                catalog(data_row("20261001900001"), page_no=2, total_count=101, total_page=2)])
        self.assertEqual(cb.notice_index(fetch, CORP, from_, through, REPORT)[0]["receipt"], "20261001900001")
        self.assertEqual(fetch.call_count, 2)
