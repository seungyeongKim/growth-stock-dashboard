from copy import deepcopy
import base64
import importlib
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_run_growth_paper import ANNUAL, CODE, POLICY, RECEIPT, capture, record


engine = importlib.import_module("run-growth-paper")
filings = engine.filings
notes = filings.notes
CORP = "01234567"
DAY = "2026-12-01"
OBSERVED = engine.local(DAY+"T20:23:00+09:00")
PERIOD = {"annual": 2025, "interim": [2026, "11014", "Q3"]}


def listed(receipt, name):
    return {"corp_code": CORP, "rcept_no": receipt, "rcept_dt": receipt[:8], "report_nm": name}


def original(receipt, extra=""):
    raw = io.BytesIO()
    body = ("<DOCUMENT><TITLE>5. 재무제표 주석</TITLE><P>일반 정보</P>" + extra + "</DOCUMENT>").encode("utf8")
    with ZipFile(raw, "w") as archive:
        archive.writestr(receipt+".xml", body)
    return notes.archive_item(raw.getvalue(), receipt)


def statement(form, year, receipt, current, prior):
    records = []
    for k, v in current.items():
        division, ids, _ = filings.FIELDS[k]
        base = {"corp_code": CORP, "bsns_year": str(year), "reprt_code": form, "rcept_no": receipt, "currency": "KRW",
                "sj_div": division[0], "account_id": sorted(ids)[0], "account_detail": "-"}
        if base["sj_div"] != "CF" and form == "11014":
            base.update(thstrm_add_amount=str(v), frmtrm_add_amount=str(prior[k]), thstrm_amount="999", frmtrm_q_amount="999")
        else:
            base.update(thstrm_amount=str(v), frmtrm_amount=str(prior[k]))
        records.append(base)
    return {"status": "000", "list": records}


def bundle():
    prior = {"salesWon": 120_000_000, "operatingWon": 22_000_000, "separateNetWon": 18_000_000, "cfoWon": 20_000_000,
             "tangibleSpendWon": 5_000_000, "intangibleSpendWon": 0, "leaseSpendWon": 1_000_000}
    annual = dict(prior, salesWon=175_000_000, operatingWon=32_000_000, separateNetWon=23_000_000, cfoWon=27_000_000)
    now = dict(prior, salesWon=160_000_000, operatingWon=29_000_000, separateNetWon=20_000_000,
               cfoWon=25_000_000, tangibleSpendWon=-6_000_000)
    shares = {"status": "000", "list": [
        {"corp_code": CORP, "rcept_no": RECEIPT, "stlm_dt": "2026.09.30", "se": k, "istc_totqy": q}
        for k, q in (("보통주", "1,000"), ("종류주", "200"), ("합계", "1,200"))
    ]}
    events = {"status": "000", "page_no": 1, "total_page": 1, "total_count": 1,
              "list": [listed(RECEIPT, "분기보고서 (2026.09)")]}
    return {"annual": statement("11011", 2025, ANNUAL, annual, prior), "recent": statement("11014", 2026, RECEIPT, now, prior),
            "prior": statement("11014", 2025, "20251114000111", prior, prior),
            "shares": shares, "events": [events], "originalDocuments": {r: original(r) for r in (ANNUAL, RECEIPT)}}


def approval(**changes):
    documents = notes.read_notes(bundle()["originalDocuments"], (ANNUAL, RECEIPT), "OFS")["documents"]
    return {"scope": "OFS", "annualReceipt": ANNUAL, "recentReceipt": RECEIPT, "periodEnd": "2026-09-30",
            "scopeComparable": True, "earningsNormalized": True, "capitalChecked": True,
            "sources": [filings.PUBLIC_DOC+RECEIPT], "verifiedAt": "2026-11-30T18:00:00+09:00",
            "dilutedShares": 1300, "normalizedEarningsWon": 22_000_000, "lowPER": 10, "highPER": 14,
            "lowGrowthBps": 0, "highGrowthBps": 800, "consideredEventReceipts": [],
            "reviewedNoteDocuments": {x["receipt"]: x["documentSha256"] for x in documents}, "noteResolutions": {},
            "thesis": "intact", "finding": "synthetic proof record"} | changes


def envelope(day=DAY):
    row = record(day)
    row["metrics"].update(sales=160_000_000.0, op=29_000_000.0)
    row["dartCorpCode"], row["score"] = CORP, 90
    payload = capture(day, row, new_period=True)["payload"] | {"period": PERIOD}
    return engine.shadow.sealed(payload, {"version": "fixture"})


def sealed_filings(source, records=None, collected=None):
    payload = {"captureSha256": source["snapshotSha256"],
               "collectedAt": collected or source["payload"]["asOf"]+"T20:32:00+09:00",
               "codes": [CODE], "raw": {CODE: records or bundle()}}
    return engine.shadow.sealed(payload, {"version": "growth-paper-filings-v2"})


class EvidencePipeline(unittest.TestCase):
    def test_actions_downloads_only_originals_with_the_verified_native_transport(self):
        metrics = envelope()["payload"]["rows"][0]["metrics"]
        native_archive = lambda url, params, **_: base64.b64decode(original(params["rcept_no"])["zipBase64"])
        status = json.dumps({"status": "013"}).encode()
        upstream = SimpleNamespace(DART="https://opendart.fss.or.kr/api", DART_ENGLISH="https://engopendart.fss.or.kr/engapi",
                                   fetch=Mock(return_value=status), parallel=lambda f, codes, workers: map(f, codes))
        with (patch.dict(filings.os.environ, {"GITHUB_ACTIONS": "true"}),
              patch.object(filings, "fetch_original_native", side_effect=native_archive) as native):
            result = filings.collect_raw({CODE: {"dartCorpCode": CORP, "metrics": metrics}}, [CODE], PERIOD,
                                        OBSERVED, upstream, "test-only")
        self.assertEqual(set(result[CODE]["originalDocuments"]), {ANNUAL, RECEIPT})
        self.assertTrue(all(call.args[0].endswith("/document.xml") for call in native.call_args_list))
        self.assertEqual(native.call_count, 2)
        self.assertTrue(all(call.args[0].endswith(".json") for call in upstream.fetch.call_args_list))

    def test_original_archive_fallback_only_accepts_exact_receipt(self):
        for primary in (RuntimeError("/api/document.xml: HTTP 503"), b"<result><status>014</status></result>",
                        base64.b64decode(original(ANNUAL)["zipBase64"])):
            with self.subTest(primary_type=type(primary)):
                fetch = Mock(side_effect=[primary, base64.b64decode(original(RECEIPT)["zipBase64"])])
                upstream = SimpleNamespace(DART="ko", DART_ENGLISH="en", fetch=fetch)
                archive = filings.fetch_original(RECEIPT, "20261215", upstream, "secret-test-only")
                self.assertEqual(archive["archiveSha256"], original(RECEIPT)["archiveSha256"])
                self.assertEqual(archive["sourceAttempts"][-1], {"endpoint": "en", "result": "verifiedArchive"})
                self.assertNotIn("secret-test-only", str(archive["sourceAttempts"]))
                self.assertEqual([c.args[1]["rcept_no"] for c in fetch.call_args_list], [RECEIPT, RECEIPT])

    def test_original_cutoff_and_quota_never_trigger_alternate(self):
        fetch = Mock(return_value=b"<result><status>020</status><message>not published</message></result>")
        upstream = SimpleNamespace(DART="ko", DART_ENGLISH="en", fetch=fetch)
        self.assertEqual(filings.fetch_original("20261215901617", "20261215", upstream, "key")["issue"],
                         "originalDocumentOutsideCutoff")
        fetch.assert_not_called()
        result = filings.fetch_original(RECEIPT, "20261215", upstream, "key")
        self.assertEqual(result["sourceAttempts"], [{"endpoint": "ko", "issue": "originalDocumentApiRejected",
                                                    "dartStatus": "020"}])
        fetch.assert_called_once()

    def run_batch(self, records=None, review=None, src=None):
        source = src or envelope()
        initial_review = {"schema": 1, "reviews": {CODE: review} if review is not None else {}}
        generated, audit = engine.from_filings(source, sealed_filings(source, records), initial_review, POLICY, None)
        return generated, audit["issuerFacts"][CODE]

    def test_reported_growth_cash_and_shares_are_not_automatic_approval(self):
        issued, fact = self.run_batch()
        self.assertEqual(issued["issuers"], {})
        self.assertEqual(fact["status"], "normalizationScopeAndDilutionReviewMissing")
        self.assertEqual(fact["recent"]["salesWon"], 160_000_000)
        self.assertEqual(fact["ttm"]["ownerWon"], 25_000_000)
        self.assertEqual(fact["ttm"]["cfoWon"], 32_000_000)
        self.assertEqual(fact["ttm"]["postInvestmentWon"], 25_000_000)
        self.assertEqual(fact["reportedShares"]["allIssuedSharesFloor"], 1200)

    def test_opendart_cash_tax_payment_and_refund_keep_their_sign(self):
        data = statement("11014", 2026, RECEIPT, {"cashTaxPaidWon": 15_930_789_682},
                         {"cashTaxPaidWon": -14_940_550})
        row = data["list"][0]
        row["account_id"] = "ifrs-full_IncomeTaxesPaidRefundClassifiedAsOperatingActivities"
        row.update(thstrm_add_amount="99", frmtrm_add_amount="999")
        recent, prior = filings.statement(data, CORP, 2026, "11014", "OFS", RECEIPT)
        self.assertEqual(recent["cashTaxPaidWon"], 15_930_789_682)
        self.assertEqual(prior["cashTaxPaidWon"], -14_940_550)
        row["account_id"] = "ifrs-full_IncomeTaxesPaidClassifiedAsOperatingActivities"
        self.assertEqual(filings.statement(data, CORP, 2026, "11014", "OFS", RECEIPT)[0]["cashTaxPaidWon"],
                         15_930_789_682)
        row["thstrm_amount"] = "-"
        self.assertIsNone(filings.statement(data, CORP, 2026, "11014", "OFS", RECEIPT)[0]["cashTaxPaidWon"])

    def test_dart_financing_lease_tag_matches_but_generic_label_alone_does_not(self):
        data = statement("11014", 2026, RECEIPT, {"leaseSpendWon": 11_814_300},
                         {"leaseSpendWon": 4_750_000})
        row = data["list"][0]
        row.update(account_id="dart_PaymentsOfFinanceLeaseLiabilitiesClassifiedAsFinancingActivities",
                   account_nm="리스료의 지급")
        current, prior = filings.statement(data, CORP, 2026, "11014", "CFS", RECEIPT)
        self.assertEqual((current["leaseSpendWon"], prior["leaseSpendWon"]), (11_814_300, 4_750_000))
        row["account_id"] = "-표준계정코드 미사용-"
        self.assertIsNone(filings.statement(data, CORP, 2026, "11014", "CFS", RECEIPT)[0]["leaseSpendWon"])

    def test_full_pipeline_generates_price_input_and_simulated_intent(self):
        src = envelope()
        review = {"schema": 1, "reviews": {CODE: approval()}}
        issued, log = engine.from_filings(src, sealed_filings(src), review, POLICY, None)
        priced = issued["issuers"][CODE]
        self.assertTrue(119000 < priced["entryCeilingWon"] < 121000)
        self.assertGreater(priced["upperValueWon"], priced["entryCeilingWon"])
        self.assertEqual(log["qualified"], [CODE])
        first = engine.run(src, issued, POLICY, filing_audit=log)
        self.assertEqual(first["report"]["nextIntent"]["action"], "entry")
        self.assertIsNone(first["book"]["position"])
        next_day = envelope("2026-12-02")
        second_issued, second_log = engine.from_filings(next_day, sealed_filings(next_day), review, POLICY, first)
        self.assertEqual(issued, second_issued)
        second = engine.run(next_day, second_issued, POLICY, first, second_log)
        self.assertEqual(second["book"]["fills"][0]["day"], "2026-12-02")
        self.assertEqual(second["report"]["filingAudit"]["attempted"], [CODE])
        self.assertFalse(second["report"]["realOrders"])

    def test_no_silent_zero_or_replacement_of_shareholder_earnings(self):
        data = bundle()
        for row in data["recent"]["list"]:
            if "LeaseLiabilities" in row["account_id"]:
                row["thstrm_amount"] = "-"
        approved, facts = self.run_batch(data, approval())
        self.assertEqual(approved["issuers"], {})
        self.assertEqual(facts["status"], "cashAfterIntangibleAndLeasesUnverified")
        self.assertIsNone(facts["ttm"]["postInvestmentWon"])
        for change, expected in (({"dilutedShares": 1100}, "fullyDilutedSharesBelowReportedFloor"),
                                 ({"normalizedEarningsWon": 30_000_000}, "normalizedEarningsNotSupportedByAttributedResults"),
                                 ({"verifiedAt": "2026-11-13T08:00:00+09:00"}, "qualitativeReviewOutsideCutoff")):
            approved, facts = self.run_batch(review=approval(**change))
            self.assertEqual(facts["status"], expected)
            self.assertEqual(approved["issuers"], {})

    def test_new_filing_and_broken_pagination_prevent_promotion(self):
        data = bundle()
        data["events"][0]["list"].append(listed("20261201001234", "전환사채권발행결정"))
        data["events"][0]["total_count"] = 2
        issued, fact = self.run_batch(data, approval())
        self.assertEqual(issued["issuers"], {})
        self.assertEqual(fact["status"], "newOrUncheckedCapitalScopeEvent")
        self.assertEqual(len(fact["eventFlags"]), 1)
        data["events"][0]["total_page"] = 2
        _, fact = self.run_batch(data, approval())
        self.assertEqual(fact["status"], "filingWindowIncomplete")
        self.assertEqual(fact["ttm"]["ownerWon"], 25_000_000)

    def test_revised_receipt_or_conflicting_income_not_treated_as_same_snapshot(self):
        data = bundle()
        for row in data["recent"]["list"]:
            row["rcept_no"] = "20261118000321"
        _, fact = self.run_batch(data)
        self.assertEqual(fact["status"], "statementReceiptOrBasisMismatch")
        data = bundle()
        alt = data["recent"]["list"][0] | {"thstrm_add_amount": "170000000"}
        data["recent"]["list"].append(alt)
        _, fact = self.run_batch(data)
        self.assertEqual(fact["status"], "publishedIncomeDoesNotReconcile")

    def test_previous_cash_must_match_direct_same_period_report(self):
        data = bundle()
        for row in data["prior"]["list"]:
            if row["account_id"].endswith("_CashFlowsFromUsedInOperatingActivities"):
                row["thstrm_amount"] = "19000000"
        issued, fact = self.run_batch(data, approval())
        self.assertEqual(issued["issuers"], {})
        self.assertEqual(fact["status"], "priorComparableReportUnreconciled")
        self.assertIsNone(fact["ttm"]["postInvestmentWon"])
        self.assertEqual(fact["recent"]["cfoWon"], 25_000_000)

    def test_archive_binding_and_late_input_are_rejected(self):
        source = envelope()
        review = {"schema": 1, "reviews": {}}
        with self.assertRaisesRegex(ValueError, "not from the market decision date"):
            engine.from_filings(source, sealed_filings(source, collected="2026-12-02T00:30:00+09:00"), review, POLICY, None)
        modified = deepcopy(sealed_filings(source))
        modified["payload"]["raw"] = {}
        with self.assertRaisesRegex(ValueError, "sealed market snapshot"):
            engine.from_filings(source, modified, review, POLICY, None)

    def test_collection_rotates_but_retains_held_position_priority(self):
        p = POLICY | {"filingBatchSize": 2}
        active = {c: record(DAY) | {"score": 100-i} for i,c in enumerate(("000001", "000002", "000003", "000004"))}
        prior = {"book": {"position": {"code": "000001"}},
                 "report": {"filingAudit": {"lastAttempted": {"000001": DAY, "000002": DAY}}}}
        assigned, _ = filings.select(active, prior, p)
        self.assertEqual(assigned, ["000001", "000003"])

    def test_new_note_requires_exact_review_and_per_finding_treatment(self):
        data = bundle()
        data["originalDocuments"][RECEIPT] = original(
            RECEIPT, "<TABLE><TR><TD>투자부문 평가이익</TD><TD>500,000</TD></TR></TABLE>")
        issued, fact = self.run_batch(data, approval())
        self.assertEqual(issued["issuers"], {})
        self.assertEqual(fact["status"], "qualitativeReviewNotBoundToOriginalNotes")
        audit = fact["originalNotes"]
        fingerprints = {x["receipt"]: x["documentSha256"] for x in audit["documents"]}
        record, = audit["findings"]
        _, fact = self.run_batch(data, approval(reviewedNoteDocuments=fingerprints))
        self.assertEqual(fact["status"], "originalNoteFindingsUnresolved")
        resolved = {record["id"]: {"treatment": "removedFromNormalizedEarnings",
                                    "reason": "synthetic one-off removal", "source": record["source"]}}
        _, fact = self.run_batch(data, approval(reviewedNoteDocuments=fingerprints, noteResolutions=resolved))
        self.assertEqual(fact["status"], "normalizationAmountNotBoundToFinding")
        resolved[record["id"]]["effectId"] = "investment-mark"
        effects = {"investment-mark": {"kind": "nonRecurring", "basis": "afterTaxAttributableKRW",
                   "basisExplanation": "synthetic reported owner earnings bridge",
                   "removeOwnerEarningsWon": {"annual": 2_000_000, "recent": 1_000_000, "prior": 0},
                   "periodReceipts": {"annual": ANNUAL, "recent": RECEIPT},
                   "sources": [record["source"]]}}
        issued, fact = self.run_batch(data, approval(reviewedNoteDocuments=fingerprints, noteResolutions=resolved,
                                                     ownerEarningsEffects=effects))
        self.assertEqual(fact["status"], "reviewedPaperInputsReady")
        self.assertEqual(issued["issuers"][CODE]["originalNoteDocuments"], fingerprints)
        self.assertEqual(issued["issuers"][CODE]["valuationBridge"]["earnings"]["valuationBaseOwnerWon"], 21_000_000)

    def test_missing_original_is_a_blocker_not_an_accounting_failure(self):
        data = bundle()
        del data["originalDocuments"][RECEIPT]
        issued, fact = self.run_batch(data, approval())
        self.assertEqual(issued["issuers"], {})
        self.assertEqual(fact["status"], "originalQualitativeNotesIncomplete")
        self.assertEqual(fact["ttm"]["ownerWon"], 25_000_000)

    def test_capital_event_title_cannot_be_cleared_without_original(self):
        data = bundle()
        event = "20261125000123"
        data["events"][0]["list"].append(listed(event, "전환사채권발행결정"))
        data["events"][0]["total_count"] = 2
        assumed = approval(consideredEventReceipts=[event])
        issued, fact = self.run_batch(data, assumed)
        self.assertEqual(issued["issuers"], {})
        self.assertEqual(fact["status"], "materialEventOriginalsIncomplete")
        data["materialEventDocuments"] = {event: original(event, "<P>2026.11 전환사채를 100억원 발행하였습니다.</P>")}
        issued, fact = self.run_batch(data, assumed)
        self.assertEqual(issued["issuers"], {})
        self.assertEqual(fact["status"], "eventReviewNotBoundToOriginal")
        evidence, = fact["materialEventOriginals"]["observed"]
        approved = assumed | {"reviewedEventDocuments": {event: evidence["documentSha256"]}}
        _, fact = self.run_batch(data, approved)
        self.assertEqual(fact["status"], "originalNoteFindingsUnresolved")
        row, = evidence["findings"]
        approved["noteResolutions"] = {row["id"]: {"treatment": "includedInShareBasis", "reason": "synthetic fully diluted count",
                                                   "source": row["source"]}}
        _, fact = self.run_batch(data, approved)
        self.assertEqual(fact["status"], "dilutionAmountNotBoundToFinding")
        approved["noteResolutions"][row["id"]]["instrumentId"] = "cb1"
        approved["sharesBeforeModeledInstruments"] = 1200
        approved["modeledSettlementExcludedFromBase"] = True
        approved["capitalInstruments"] = {"cb1": {
            "kind": "convertibleBond", "incrementalShares": 100, "outstandingBalanceVerified": True,
            "receiptBasis": RECEIPT, "sources": [row["source"]], "outstandingPrincipalWon": 1_000_000,
            "verifiedMinimumConversionPriceWon": 10_000, "fullCashSettlementWon": 1_000_000,
        }}
        issued, _ = self.run_batch(data, approved)
        self.assertIn(CODE, issued["issuers"])
        conversion, cash = issued["issuers"][CODE]["valuationBridge"]["valuation"]["branches"]
        self.assertEqual((conversion["shares"], conversion["grossCashStressWon"]), (1300, 0))
        self.assertEqual((cash["shares"], cash["grossCashStressWon"]), (1200, 1_000_000))
