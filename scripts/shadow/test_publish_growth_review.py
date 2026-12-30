import importlib
from datetime import date, datetime, timedelta
import unittest
from unittest.mock import patch

from test_growth_review_prices import fixture
from test_growth_auto_review import official_fixture
from test_build_growth_paper_evidence import OBSERVED, CODE, PERIOD, original
from test_growth_discovery_review import scan as scan_fixture, bundle
from test_run_growth_paper import POLICY


publisher = importlib.import_module("publish-growth-review")


class PublishReview(unittest.TestCase):
    def setUp(self):
        # Synthetic receipts must never reach the real DART viewer in CI.
        import growth_cash_handoff as cash
        offline = cash.session(read=lambda url: b"")
        self.enterContext(patch.object(cash, "session", return_value=offline))

    def test_fresh_candidate_revisits_full_document_and_prices_without_registry_approval(self):
        _, _, facts, reviewed = fixture()
        facts["scope"] = "CFS"
        facts["reportedShares"]["commonIssuedShares"] = 1200
        for period, proof in reviewed["cashEvidence"].items():
            facts[period].update({k: proof[k] for k in publisher.review.CASH_FIELDS})
        facts["directPrior"] = facts["prior"].copy()
        count = publisher.note_progress.PAGE_SIZE + 6
        risk = "<TABLE>" + "".join(
            f"<TR><TD>유형자산처분이익</TD><TD>0.{i*'0'}원</TD></TR>" for i in range(1, count + 1)) + "</TABLE>"
        fresh = "123458"
        raw = official_fixture(facts, risk=risk)
        row = {"metrics": {k: facts[k] for k in ("scope", "annualReceipt", "recentReceipt")},
               "financialStatus": "financialPass", "track": "verified"}
        row["metrics"].update(sales=facts["recent"]["salesWon"], op=facts["recent"]["operatingWon"])
        roster = {"KOSPI": {CODE: {"code": CODE, "market": "KOSPI", "name": "Pinned"}},
                  "KOSDAQ": {fresh: {"code": fresh, "market": "KOSDAQ", "name": "New"}}}
        docket = {CODE: {"name": "Pinned", "status": "hold", "finding": "Existing hold"}}
        new_scan = scan_fixture([(int(fresh), True)])
        mark = {"priceWon": 8000, "listedSharesAtClose": 1200}
        with (patch.object(publisher, "datetime") as clock, patch.dict(publisher.os.environ, {"DART_API_KEY": "test"}),
              patch.object(publisher.scan, "try_kind", return_value=roster),
              patch.object(publisher.scan, "market_prices", return_value={}),
              patch.object(publisher.scan, "period_plan", return_value=(PERIOD["annual"], PERIOD["interim"])),
              patch.object(publisher.scan, "dart_codes", return_value={CODE: "01234567", fresh: "01234568"}),
              patch.object(publisher.scan, "fetch_financials", return_value={fresh: {}}),
              patch.object(publisher.value_watch, "notice_index", side_effect=lambda record, corp, session, *_: {
                  "through": (date.fromisoformat(session)-timedelta(days=1)).isoformat(), "notices": {}}) as probe,
              patch.object(publisher.paper.shadow, "metrics", return_value=(row, None)),
              patch.object(publisher.market, "inspect", return_value=mark),
              patch.object(publisher.market, "valid", return_value=True),
              patch.object(publisher.filings, "collect_raw", return_value={fresh: raw}),
              patch.object(publisher.filings, "reconcile", return_value=facts),
              patch.object(publisher.rechecks, "notices", return_value={}),
              patch.object(publisher.paper, "run", side_effect=AssertionError("orders stay disabled"))):
            clock.now.return_value = OBSERVED
            first = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan)
            self.assertEqual(first["companies"][fresh]["status"], "held")
            self.assertEqual(first["holdRechecks"]["queue"][fresh]["nextCheckOn"],
                             (OBSERVED.date() + timedelta(days=1)).isoformat())
            clock.now.return_value = OBSERVED + timedelta(days=1)
            second = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan, previous=first)
            result = second["companies"][fresh]
            self.assertEqual(result["status"], "calculated")
            self.assertEqual(result["valuationScenarios"]["basis"], "reviewedConditionalValueOnly")
            self.assertTrue(result["discovery"]["automaticReview"]["checks"]["originals"])
            self.assertEqual(result["discovery"]["manifestCoverage"]["automaticallyResolvedCount"], 3 * count)
            self.assertFalse(second["executionEnabled"])
            self.assertEqual(second["valuationWatch"]["records"][fresh]["state"], "recalculated")
            self.assertEqual(second["valuationWatch"]["records"][fresh]["currentValuationScenarios"]["closeWon"], result["closeWon"])
            self.assertEqual(second["valuationWatch"]["records"][fresh]["latestCashAnalysis"]["cashTrend"]["basis"], "matchedReportedInterimCash")
            clock.now.return_value = OBSERVED + timedelta(days=2)
            third = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=scan_fixture([]), previous=second)
            self.assertNotIn(fresh, third["companies"])
            tracked = third["valuationWatch"]["records"][fresh]
            self.assertEqual(tracked["state"], "unchangedBasis")
            self.assertEqual(tracked["currentReviewCeilingWon"], result["reviewCeilingWon"])
            self.assertEqual(tracked["latestCashAnalysis"]["asOf"], second["asOf"])
            clock.now.return_value = OBSERVED + timedelta(days=3)
            filed = clock.now.return_value.date()-timedelta(days=1)
            receipt = filed.strftime("%Y%m%d")+"000099"
            probe.side_effect = lambda record, corp, session, *_: {
                "through": (date.fromisoformat(session)-timedelta(days=1)).isoformat(),
                "notices": {receipt: {"receipt": receipt, "title": "단일판매 공급계약", "kind": "business"}} if corp == "01234568" else {}}
            with patch.object(publisher.filings, "fetch_original", return_value=original(receipt, "<P>New contract.</P>")):
                fourth = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=scan_fixture([]), previous=third)
            tracked = fourth["valuationWatch"]["records"][fresh]
            self.assertEqual(tracked["state"], "detailedReviewHeld")
            self.assertIn(receipt, tracked["pendingNotices"])
            self.assertEqual(tracked["pendingNotices"][receipt]["originalStatus"], "capturedForInterpretation")
            self.assertNotIn("currentReviewCeilingWon", tracked)

    def test_daily_run_isolated_and_rechecks_regular_prices_and_filings(self):
        _, _, facts, reviewed = fixture()
        second = "123457"
        fresh = "123458"
        docket = {CODE: reviewed | {"name": "Reviewed"},
                  second: reviewed | {"status": "hold", "name": "Held", "finding": "No proof yet."}}
        row = {"metrics": {k: facts[k] for k in ("scope", "annualReceipt", "recentReceipt")},
               "financialStatus": "financialPass", "track": "verified"}
        row["metrics"].update(sales=facts["recent"]["salesWon"], op=facts["recent"]["operatingWon"])
        listing = {"KOSPI": {c: {"code": c, "market": "KOSPI", "name": r["name"]} for c, r in docket.items()},
                   "KOSDAQ": {}}
        listing["KOSDAQ"][fresh] = {"code": fresh, "market": "KOSDAQ", "name": "New"}
        prices = dict.fromkeys([*docket, fresh], {})
        mark = {"priceWon": 8000, "listedSharesAtClose": 1200}
        original_bundle = bundle()
        new_scan = scan_fixture([(int(fresh), True)])
        with (patch.object(publisher, "datetime") as clock, patch.dict(publisher.os.environ, {"DART_API_KEY": "test"}),
              patch.object(publisher.scan, "try_kind", return_value=listing),
              patch.object(publisher.scan, "market_prices", return_value=prices),
              patch.object(publisher.scan, "period_plan", return_value=(PERIOD["annual"], PERIOD["interim"])),
              patch.object(publisher.scan, "dart_codes", return_value={CODE: "01234567", second: "01234568", fresh: "01234567"}),
              patch.object(publisher.scan, "fetch_financials", return_value={CODE: {}}),
              patch.object(publisher.value_watch, "notice_index", side_effect=lambda record, corp, session, *_: {
                  "through": (date.fromisoformat(session)-timedelta(days=1)).isoformat(), "notices": {}}),
              patch.object(publisher.paper.shadow, "metrics", return_value=(row, None)),
              patch.object(publisher.market, "inspect", return_value=mark),
              patch.object(publisher.market, "valid", return_value=True),
              patch.object(publisher.market, "inspect_historical", return_value=mark),
              patch.object(publisher.market, "valid_historical", return_value=True),
              patch.object(publisher.filings, "collect_raw", return_value={CODE: original_bundle, fresh: original_bundle}) as collector,
              patch.object(publisher.paper, "run", side_effect=AssertionError("must not touch the paper book"))):
            clock.now.return_value = OBSERVED
            receipt = facts["recentReceipt"]
            record = {"receipt": receipt, "source": publisher.filings.PUBLIC_DOC + receipt,
                      "section": "Reported revenues", "evidence": "Published product mix.", "counterpoint": "Growth slows.",
                      "nextCheck": "Compare like-for-like sales."}
            result = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan,
                                       thesis_records={fresh: record})
            pinned_call, fresh_call = collector.call_args_list
            bound = reviewed | {"reviewedDocumentHashes": result["companies"][fresh]["discovery"]["documentHashes"],
                                "reviewedActionableFindings": result["companies"][fresh]["discovery"]["actionableFindingIds"]}
            approved = publisher.collect({"valuationReviews": docket, "discoveryReviews": {fresh: bound}},
                                         POLICY, market_scan=new_scan)
            cb_term = {"issuerRelation": "parent", "series": 2, "issueDate": "2024.02.28",
                       "periodEnd": facts["periodEnd"], "receipt": receipt, "documentSha256": "0" * 64,
                       "reportedOutstandingFaceWon": 200, "reportedConversionPriceWon": 10}
            with (patch.object(publisher.evidence_ledger, "original_review", return_value=(
                      [cb_term], {"state": "reviewableParentBalance", "usedForValuation": False})),
                  patch.object(publisher.scan, "fetch", side_effect=OSError("source unavailable"))):
                cb_unavailable = publisher.collect({"valuationReviews": docket, "discoveryReviews": {fresh: bound}},
                                                   POLICY, market_scan=new_scan)
            with patch.object(publisher.evidence_ledger, "build", side_effect=ValueError("optional output unavailable")):
                without_evidence = publisher.collect({"valuationReviews": docket, "discoveryReviews": {fresh: bound}},
                                                     POLICY, market_scan=new_scan)
            collector.return_value = {CODE: original_bundle, fresh: {"issue": "openDartRequestFailed"}}
            failed = publisher.collect({"valuationReviews": docket, "discoveryReviews": {fresh: bound}},
                                       POLICY, market_scan=new_scan)
            clock.now.return_value = OBSERVED + timedelta(hours=11)
            delayed = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan,
                                        scheduled_at=clock.now.return_value)
            delayed_statement_call = collector.call_args_list[-2]
            collector.return_value = {CODE: {"issue": "openDartRequestFailed"}, fresh: {"issue": "openDartRequestFailed"}}
            with self.assertRaisesRegex(ValueError, "both verified close and reconciled filings"):
                publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan,
                                  scheduled_at=clock.now.return_value)
            clock.now.return_value = OBSERVED + timedelta(days=1)
            collector.return_value = {CODE: original_bundle, fresh: original_bundle, second: original_bundle}
            with patch.object(publisher.rechecks, "notices", return_value={fresh: ["20261201009999"]}) as probe:
                followup = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan, previous=failed)
            self.assertIn(fresh, probe.call_args.args[0])
            many_notes = bundle()
            count = publisher.note_progress.PAGE_SIZE + 20
            many_notes["originalDocuments"][receipt] = original(receipt, "".join(
                f"<P>일회성 처분이익 {i}억원을 인식하였습니다.</P>" for i in range(1, count + 1)))
            collector.return_value = {CODE: original_bundle, fresh: many_notes, second: original_bundle}
            clock.now.return_value = OBSERVED
            first_page = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan)
            clock.now.return_value = OBSERVED + timedelta(days=1)
            with patch.object(publisher.rechecks, "notices", return_value={}):
                next_page = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=new_scan, previous=first_page)
            first_position = first_page["filingNoteCheckpoint"]["issuers"][fresh]["documents"][receipt]["offset"]
            continuation = next_page["companies"][fresh]["filingNoteProgress"][receipt]
            self.assertGreater(first_position, 0)
            self.assertEqual(continuation["indexedBefore"], first_position)
            self.assertTrue(continuation["priorCheckpointReused"])
            self.assertGreater(next_page["filingNoteContinuity"]["states"]["resumed"], 0)
            self.assertNotIn("continuityMismatch", next_page["filingNoteContinuity"]["states"])
            self.assertNotIn("reviewCeilingWon", next_page["companies"][fresh])
            earnings = next_page["companies"][fresh]["filingNoteWork"]["topics"]["earnings"]
            self.assertEqual(earnings["state"], "interpretationPending")
            self.assertEqual((earnings["indexed"], earnings["remaining"]), (count, 0))
            self.assertEqual(earnings["nextComparison"]["receipt"], receipt)
            other_queue = first_page | {"filingNoteCheckpoint": first_page["filingNoteCheckpoint"] | {
                "issuers": {second: first_page["filingNoteCheckpoint"]["issuers"][fresh]}}}
            collector.return_value = {CODE: original_bundle}
            with (patch.object(publisher.rechecks, "load", return_value={}),
                  patch.object(publisher.filings, "fetch_original", return_value=many_notes["originalDocuments"][receipt]) as reserve):
                resumed_only = publisher.collect({"valuationReviews": docket}, POLICY, previous=other_queue)
                without_notes = other_queue | {"filingNoteCheckpoint": publisher.note_progress.seal({}, first_page["asOf"])}
                baseline_only = publisher.collect({"valuationReviews": docket}, POLICY, previous=without_notes)
            reserve.assert_called_once()
            summary = resumed_only["filingNoteContinuity"]["reservedContinuation"]
            self.assertEqual((summary["state"], summary["code"], summary["receipt"], summary["indexedBefore"]),
                             ("resumed", second, receipt, first_position))
            self.assertEqual(resumed_only["companies"][CODE], baseline_only["companies"][CODE])
            self.assertEqual(resumed_only["counts"], baseline_only["counts"])
            self.assertNotIn("reviewCeilingWon", resumed_only["companies"][second])
            self.assertEqual(resumed_only["cbEvidenceCoverage"], baseline_only["cbEvidenceCoverage"])
            other_queue["filingNoteCheckpoint"]["issuers"] = first_page["filingNoteCheckpoint"]["issuers"]
            with (patch.object(publisher.rechecks, "load", return_value={}),
                  patch.object(publisher.filings, "fetch_original", return_value=many_notes["originalDocuments"][receipt]) as reserve):
                off_list = publisher.collect({"valuationReviews": docket}, POLICY, previous=other_queue)
            reserve.assert_called_once()
            self.assertEqual(reserve.call_args.args[:2], (receipt, clock.now.return_value.strftime("%Y%m%d")))
            self.assertNotIn(fresh, off_list["companies"])
            self.assertEqual(off_list["counts"], baseline_only["counts"])
            reserve = off_list["filingNoteContinuity"]["reservedContinuation"]
            self.assertEqual((reserve["state"], reserve["code"]), ("resumed", fresh))
            self.assertGreater(off_list["filingNoteCheckpoint"]["issuers"][fresh]["documents"][receipt]["offset"],
                               first_position)
            late_code = "123459"
            listing["KOSDAQ"][late_code] = {"code": late_code, "market": "KOSDAQ", "name": "Late"}
            fresh_scan = scan_fixture([(int(fresh), True), (int(late_code), True)])
            published = OBSERVED + timedelta(hours=9)
            fresh_scan["updatedAt"] = published.isoformat()
            for track in fresh_scan["tracks"].values():
                for item in track["items"]:
                    item["priceTime"] = OBSERVED.replace(hour=15, minute=30).isoformat()
            collector.reset_mock(return_value=True)
            collector.return_value = {late_code: many_notes}
            clock.now.return_value = published + timedelta(minutes=5)
            with (patch.object(publisher.scan, "dart_codes", return_value={late_code: "01234567"}),
                  patch.object(publisher.market, "inspect_historical", return_value=mark) as historical,
                  patch.object(publisher.market, "inspect", side_effect=AssertionError("current quote not allowed")),
                  patch.object(publisher.rechecks, "notices", side_effect=AssertionError("keep same-day rechecks unchanged"))):
                supplemental = publisher.collect({"valuationReviews": docket}, POLICY, market_scan=fresh_scan,
                                                 previous=first_page, follow_scan=True)
                with self.assertRaisesRegex(publisher.scan_followup.Skip, "followupAlreadyPublished"):
                    publisher.collect({"valuationReviews": docket}, POLICY, market_scan=fresh_scan,
                                      previous=supplemental, follow_scan=True)
            collector.assert_called_once()
            self.assertEqual(collector.call_args.args[1], [late_code])
            self.assertEqual(collector.call_args.args[3], OBSERVED)
            historical.assert_called_once()
            self.assertEqual(historical.call_args.args[0]["code"], late_code)
            self.assertEqual(historical.call_args.args[1], OBSERVED)
            for field in ("companies", "counts", "discovery", "observedAt", "asOf", "executionEnabled"):
                self.assertEqual(supplemental[field], first_page[field])
            extra = supplemental["scanFollowup"]
            self.assertEqual(supplemental["reviewEvidenceHealth"], first_page["reviewEvidenceHealth"])
            self.assertEqual(extra["reviewEvidenceHealth"]["scope"], "supplement")
            self.assertEqual(list(extra["companies"]), [late_code])
            self.assertEqual(extra["companies"][late_code]["status"], "held")
            self.assertEqual(extra["discovery"]["scanSession"], OBSERVED.date().isoformat())
            self.assertEqual(extra["verifiedCloses"], 1)
            summary = publisher.scan_followup.report_coverage(extra)
            self.assertEqual((summary["selected"], summary["verifiedCloses"], summary["reconciled"]), (1, 1, 1))
            held = extra["companies"][late_code]
            partial = extra | {"verifiedCloses": 0, "companies": {late_code: held | {"closeWon": None,
                "discovery": held["discovery"] | {"sourceEvidenceReady": False}}}}
            with patch("builtins.print") as output:
                gap = publisher.scan_followup.report_coverage(partial)
            self.assertEqual(gap["missingCloses"], [late_code])
            self.assertEqual(gap["pending"][late_code]["reasonCodes"], held["reasonCodes"])
            self.assertTrue(output.call_args.args[0].startswith("::warning::"))
            empty = extra | {"companies": {}, "verifiedCloses": 0, "discovery": {"reviewedToday": 0, "deferred": 0}}
            with patch("builtins.print") as output:
                self.assertEqual(publisher.scan_followup.report_coverage(empty)["selected"], 0)
            self.assertTrue(output.call_args.args[0].startswith("::notice::"))
            with self.assertRaisesRegex(ValueError, "coverage"):
                publisher.scan_followup.report_coverage(extra | {"verifiedCloses": 0})
            with self.assertRaisesRegex(ValueError, "coverage"):
                publisher.scan_followup.report_coverage(extra | {"companies": {}})
            self.assertIn(fresh, supplemental["filingNoteCheckpoint"]["issuers"])
            self.assertIn(late_code, supplemental["filingNoteCheckpoint"]["issuers"])
            self.assertEqual(publisher.scan_followup.last_discovery(supplemental)["lastAttempted"],
                             dict.fromkeys((fresh, late_code), OBSERVED.date().isoformat()))
        self.assertFalse(result["executionEnabled"])
        self.assertEqual(result["counts"], {"held": 2, "calculated": 1})
        self.assertEqual(result["cbEvidenceCoverage"]["eligibleCount"], 0)
        self.assertEqual(sum(result["cbEvidenceCoverage"]["baselineStates"].values()), len(result["companies"]))
        self.assertEqual(result["cbEvidenceCoverage"]["states"], {})
        self.assertEqual(pinned_call.args[1], [CODE])
        self.assertFalse(pinned_call.kwargs["source_documents"])
        self.assertEqual(fresh_call.args[1], [fresh])
        self.assertEqual(result["companies"][fresh]["discovery"]["statementStatus"], "reconciled")
        self.assertEqual(result["companies"][fresh]["discovery"]["stage"], "valuationEvidencePending")
        self.assertEqual(result["companies"][fresh]["discovery"]["automaticReview"]["status"], "held")
        note_evidence = result["companies"][fresh]["filingEvidenceLedger"]
        self.assertEqual(note_evidence["valuationStatus"], "held")
        self.assertFalse(any(t["state"] == "usedByValuation" for t in note_evidence["topics"].values()))
        self.assertEqual(len(result["companies"][fresh]["discovery"]["originalReceipts"]), 3)
        self.assertNotIn("reviewCeilingWon", result["companies"][fresh])
        self.assertEqual(result["companies"][fresh]["thesisReview"]["evidenceStatus"], "observed")
        self.assertNotIn("priceRequirement", result["companies"][fresh]["thesisReview"])
        self.assertEqual(result["discovery"]["lastAttempted"], {fresh: OBSERVED.date().isoformat()})
        self.assertEqual(result["discovery"]["candidateTracking"]["observedStagesToday"],
                         {"assignment": 1, "filingRequest": 1, "originalRequest": 0, "sourcesReady": 0, "valuation": 0})
        self.assertEqual(result["companies"][second]["finding"], "No proof yet.")
        self.assertNotIn("reviewCeilingWon", result["companies"][second])
        self.assertEqual(result["discovery"]["pipeline"], {"queued": 1, "filingsRequested": 1,
                         "statementsReconciled": 1, "withOriginals": 1, "priced": 0, "held": 1,
                         "stages": {"valuationEvidencePending": 1}})
        self.assertFalse(approved["executionEnabled"])
        self.assertEqual(approved["companies"][fresh]["discovery"]["stage"], "priced")
        self.assertEqual(approved["companies"][fresh]["reviewCeilingWon"],
                         approved["companies"][CODE]["reviewCeilingWon"])
        self.assertTrue(all(t["state"] == "usedByValuation" for t in
                            approved["companies"][fresh]["filingEvidenceLedger"]["topics"].values()))
        self.assertEqual(without_evidence["companies"][fresh]["reviewCeilingWon"], approved["companies"][fresh]["reviewCeilingWon"])
        self.assertEqual(cb_unavailable["companies"][fresh]["reviewCeilingWon"], approved["companies"][fresh]["reviewCeilingWon"])
        cb_status = cb_unavailable["companies"][fresh]["filingEvidenceLedger"]["topics"]["dilution"]["cbRollforward"]
        self.assertEqual(cb_status["state"], "coverageUnavailable")
        self.assertEqual(cb_unavailable["cbEvidenceCoverage"]["states"]["coverageUnavailable"], 2)
        self.assertFalse(cb_status["usedForValuation"])
        self.assertFalse(cb_unavailable["executionEnabled"])
        self.assertNotIn("filingEvidenceLedger", without_evidence["companies"][fresh])
        self.assertEqual(approved["discovery"]["pipeline"]["priced"], 1)
        self.assertNotIn("automaticReview", approved["companies"][fresh]["discovery"])
        self.assertNotIn("holdDiagnostics", approved["companies"][fresh])
        self.assertEqual(failed["discovery"]["pipeline"]["filingsRequested"], 1)
        self.assertEqual(failed["discovery"]["pipeline"]["withOriginals"], 0)
        self.assertEqual(failed["companies"][fresh]["discovery"]["stage"], "statementsPending")
        self.assertTrue(failed["companies"][fresh]["nextChecks"])
        self.assertNotIn("reviewCeilingWon", failed["companies"][fresh])
        self.assertIn("filingFetchFailed", [b["code"] for b in failed["companies"][fresh]["holdDiagnostics"]["collectionFailure"]])
        self.assertEqual(delayed["asOf"], OBSERVED.date().isoformat())
        self.assertEqual(delayed["observedAt"][:10], delayed["asOf"])
        self.assertFalse(delayed["collectedAt"].startswith(delayed["asOf"]))
        self.assertEqual(delayed_statement_call.args[3].date(), OBSERVED.date())
        self.assertFalse(delayed["executionEnabled"])
        self.assertEqual(followup["companies"][fresh]["recheck"]["trigger"], "newFiling")
        self.assertEqual(followup["companies"][second]["recheck"]["outcome"], "stillHeld")
        self.assertNotIn("reviewCeilingWon", followup["companies"][second])
        self.assertIn(fresh, followup["holdRechecks"]["queue"])
        self.assertEqual(followup["holdRechecks"]["reviewedToday"], 2)

    def test_actual_friday_event_registered_on_saturday_targets_friday(self):
        registered = datetime.fromisoformat("2026-12-12T04:29:43+00:00")
        started = datetime.fromisoformat("2026-12-12T13:29:46+09:00")
        self.assertEqual(publisher.session_cutoff(started, registered).isoformat(), "2026-12-11T20:43:00+09:00")
        with self.assertRaisesRegex(ValueError, "weekday"):
            publisher.session_cutoff(started)

    def test_explicit_previous_session_is_allowed_after_next_market_open(self):
        start = datetime.fromisoformat("2026-12-15T09:27:00+09:00")
        self.assertEqual(publisher.explicit_session_cutoff(start, date(2026, 12, 14)).isoformat(),
                         "2026-12-14T20:43:00+09:00")
        for day in (date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 13), date(2026, 12, 8)):
            with self.assertRaises(ValueError):
                publisher.explicit_session_cutoff(start, day)
        with (patch.object(publisher, "datetime") as clock, self.assertRaises(publisher.SessionAlreadyPublished)):
            clock.now.return_value = start
            publisher.collect({}, POLICY, previous={"asOf": "2026-12-14", "mode": "dailyCollection"},
                              session_day=date(2026, 12, 14))

    def test_late_job_never_collects_after_the_next_weekday_opens(self):
        registered = datetime.fromisoformat("2026-12-14T11:44:00+00:00")
        started = datetime.fromisoformat("2026-12-15T09:00:00+09:00")
        with self.assertRaisesRegex(ValueError, "bounded catch-up window"):
            publisher.session_cutoff(started, registered)
        with (patch.object(publisher, "datetime") as clock, self.assertRaisesRegex(ValueError, "older session")):
            clock.now.return_value = datetime.fromisoformat("2026-12-14T20:45:00+09:00")
            publisher.collect({}, POLICY, previous={"asOf": "2026-12-15"}, scheduled_at=registered)

    def test_late_schedule_skips_only_when_the_daily_session_was_already_published(self):
        registered = datetime.fromisoformat("2026-12-16T05:13:12+00:00")
        prior = {"schema": 1, "asOf": "2026-12-15", "mode": "dailyCollection", "executionEnabled": False}
        with patch.object(publisher, "datetime") as clock:
            clock.now.return_value = registered.astimezone(publisher.scan.KST)
            with self.assertRaisesRegex(publisher.SessionAlreadyPublished, "2026-12-15"):
                publisher.collect({}, POLICY, previous=prior, scheduled_at=registered)
            for older in ({}, prior | {"asOf": "2026-12-14"}, prior | {"mode": "archivedVerification"}):
                with self.assertRaisesRegex(ValueError, "bounded catch-up window"):
                    publisher.collect({}, POLICY, previous=older, scheduled_at=registered)

    def test_bad_prices_and_execution_are_not_publishable(self):
        quoted = {"status": "calculated", "executionEligible": False, "reasonCodes": [],
                  "nextChecks": [], "reviewCeilingWon": 10, "rawReviewCeilingWon": 5,
                  "improvementScenarioWon": 20}
        with self.assertRaisesRegex(ValueError, "ordered prices"):
            publisher.compact("d", "t", "m", {}, {CODE: quoted}, {CODE: 10})
        with self.assertRaisesRegex(ValueError, "review-only"):
            publisher.compact("d", "t", "m", {}, {CODE: quoted | {"executionEligible": True}}, {CODE: 10})
