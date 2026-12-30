import json
import os
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import date, datetime, timedelta
import unittest
from unittest.mock import patch

import observe_growth_rank_evidence as watch
from growth_selection_audit import digest
from test_build_growth_paper_evidence import bundle, CODE, OBSERVED, PERIOD
from test_growth_review_prices import fixture


class RankEvidenceTest(unittest.TestCase):
    def test_both_automatic_consumers_require_the_triggering_scan_and_frozen_rows(self):
        check = watch.publisher.scan_followup.check_trigger
        scan = {"updatedAt": "2026-12-24T02:52:58+09:00", "tracks": {}}
        body = {"scanAt": scan["updatedAt"], "scanSha256": digest(scan), "rows": {}}
        audit = body | {"auditSha256": digest(body)}
        run = {"id": 1, "run_started_at": "2026-12-23T17:52:44Z", "updated_at": "2026-12-23T18:02:37Z"}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "event.json"
            with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_run", GITHUB_EVENT_PATH=str(path)):
                path.write_text(json.dumps({"workflow_run": run}), encoding="utf-8")
                check(scan, audit)
                for stale, changed in ((scan | {"new": True}, audit), (scan, audit | {"rows": {"x": {}}}),
                                       (None, audit), (scan, None)):
                    with self.assertRaises(ValueError):
                        check(stale, changed)
                for key, at in (("run_started_at", "2026-12-23T17:53:01Z"),
                                ("updated_at", "2026-12-23T17:52:57Z"), ("updated_at", "2026-12-23T18:03:00")):
                    path.write_text(json.dumps({"workflow_run": run | {key:at}}), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "triggering run"):
                        check(scan, audit)
            with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                check(None, None)

    def fixture(self):
        _, _, facts, _ = fixture()
        group = {"market": "KOSDAQ", "industry": "Fixture industry", "scope": facts["scope"], "track": "verified"}
        scan_at = "2026-11-30T20:15:00+09:00"
        peer = "123459"
        base = {"receipt": facts["recentReceipt"], "scope": facts["scope"], "periodEnd": facts["periodEnd"],
                "source": watch.publisher.filings.PUBLIC_DOC + facts["recentReceipt"],
                "salesWon": facts["recent"]["salesWon"], "operatingWon": facts["recent"]["operatingWon"]}
        audit = {"schema": 1, "executionEnabled": False, "scanAt": scan_at, "recentPeriod": "2026 Q3 누적",
                 "rows": {code: group | {"name": code, "stage": stage, "annualReceipt": facts["annualReceipt"],
                                        "recentReceipt": facts["recentReceipt"]}
                          for code, stage in ((CODE, "shortlisted"), (peer, "rankCutoff"))}}
        audit["auditSha256"] = digest(audit)
        pair = {"comparisonGroup": group, "shortlisted": CODE, "rankCutoff": peer,
                "shortlistedBaseline": base, "rankCutoffBaseline": base}
        plan = {"mode": "researchOnlyFrozenRankComparison", "executionEnabled": False, "pairs": [pair],
                "auditSha256": audit["auditSha256"], "scanAt": scan_at}
        return plan | {"planSha256": digest(plan)}, audit, peer

    def test_real_frozen_snapshot_validates_before_any_collection(self):
        research = Path(watch.publisher.ROOT) / "research"
        read = lambda name: json.loads((research / name).read_text(encoding="utf-8"))
        plan, audit = read("growth-rank-comparison-latest.json"), read("growth-selection-latest.json")
        scanned, _ = watch.read_cohort(plan, audit)
        sample, _ = watch.select_batch(plan, scanned.date())
        self.assertEqual(len(sample), min(watch.MAX_PAIRS, len(plan["pairs"])))

    def test_delayed_scan_uses_prior_session_and_actual_filing_cutoff(self):
        plan, audit, peer = self.fixture()
        scanned = datetime(2026, 12, 24, 2, 52, tzinfo=watch.publisher.scan.KST)
        price = scanned.replace(day=23, hour=20)
        scan = {"updatedAt": scanned.isoformat(), "tracks": {"verified": {"items": [
            {"priceTime": price.isoformat()}, {"priceTime": price.isoformat()}]}}}
        audit.update(scanAt=scan["updatedAt"], scanSha256=digest(scan))
        audit["auditSha256"] = digest({k:v for k,v in audit.items() if k != "auditSha256"})
        plan.update(scanAt=scan["updatedAt"], auditSha256=audit["auditSha256"])
        plan["planSha256"] = digest({k:v for k,v in plan.items() if k != "planSha256"})
        now = scanned + timedelta(minutes=10)
        with (patch.object(watch.publisher.scan, "dart_codes", return_value={CODE:"01234567"}),
              patch.object(watch.publisher.filings, "collect_raw", return_value={}) as collect):
            result = watch.report(plan, audit, now.date(), "test", now=now, automatic_scan=scan,
                                  since=(scanned-timedelta(minutes=1)).isoformat())
            self.assertEqual(collect.call_args.args[3], scanned)
            self.assertEqual(result["closedSession"], "2026-12-23")
            self.assertEqual(result["asOf"], "2026-12-24")
            self.assertEqual(result["batch"], 1)
            self.assertFalse(result["executionEnabled"])
            for other in (None, scan | {"changed": True}, scan):
                with self.assertRaisesRegex(ValueError, "closed session"):
                    watch.report(plan, audit, now.date(), "test", now=now, automatic_scan=other,
                                 since=None if other is scan else scanned.isoformat())
            collect.assert_called_once()

    def test_overnight_proof_rejects_mixed_dates_and_stale_or_future_prices(self):
        scanned = datetime(2026, 12, 24, 2, 52, tzinfo=watch.publisher.scan.KST)
        price = scanned.replace(day=23, hour=20)
        for invalid in (price - timedelta(days=1), price.replace(hour=14), scanned, scanned+timedelta(hours=1)):
            scan = {"updatedAt": scanned.isoformat(), "tracks": {"verified": {"items": [
                {"priceTime": p.isoformat()} for p in (price, invalid)]}}}
            audit = {"scanAt": scanned.isoformat(), "scanSha256": digest(scan)}
            with self.assertRaisesRegex(ValueError, "closed session"):
                watch.observation_cutoff(scanned.date(), scanned, scanned, audit, scan)

    def test_issuer_zip_failure_uses_same_period_index_without_changing_cohort(self):
        plan, audit, peer = self.fixture()
        with (patch.object(watch.publisher.scan, "dart_codes", side_effect=RuntimeError("offline")),
              patch.object(watch.publisher.scan, "filing_codes", return_value={CODE:"01234567",peer:"01234567"}) as idx,
              patch.object(watch.publisher.filings, "collect_raw", return_value={CODE:bundle(),peer:bundle()}) as collect):
            result = watch.report(plan, audit, OBSERVED.date(), "test", now=OBSERVED)
        rows, codes, period, cutoff = collect.call_args.args[:4]
        idx.assert_called_once_with("test", period["annual"], period["interim"], cutoff.date())
        self.assertEqual(set(codes), {CODE, peer})
        self.assertEqual(rows[peer]["dartCorpCode"],"01234567")
        self.assertEqual(result["pairedCoverage"], {"bothReconciled":1})
        self.assertEqual(result["planSha256"],plan["planSha256"])
        self.assertFalse(result["executionEnabled"])

    def test_unavailable_index_is_not_missing_reports_or_a_losing_pair(self):
        plan, audit, peer = self.fixture()
        with (patch.object(watch.publisher.scan,"dart_codes", side_effect=RuntimeError()),
              patch.object(watch.publisher.scan,"filing_codes", side_effect=RuntimeError()),
              patch.object(watch.publisher.filings,"collect_raw",side_effect=AssertionError("unknown issuer"))):
            result=watch.report(plan,audit,OBSERVED.date(),"test",now=OBSERVED)
        self.assertEqual(result["pairedCoverage"], {"neitherReconciled":1})
        for role in watch.ROLES:
            self.assertEqual(result["results"][0][role]["issue"],"dartIssuerMappingUnavailable")

    def test_both_roles_use_the_same_dates_pipeline_and_no_quotes(self):
        plan, audit, peer = self.fixture()
        corp = "01234567"
        with (patch.object(watch.publisher.scan, "dart_codes", return_value={CODE: corp, peer: corp}),
              patch.object(watch.publisher.filings, "collect_raw", return_value={CODE: bundle(), peer: bundle()}) as collect):
            result = watch.report(plan, audit, OBSERVED.date(), "test", now=OBSERVED)
        rows, codes, period, cutoff = collect.call_args.args[:4]
        self.assertEqual(set(codes), {CODE, peer})
        self.assertEqual(rows[CODE]["metrics"], rows[peer]["metrics"])
        self.assertEqual((period["annual"], period["interim"][:2]), (PERIOD["annual"], tuple(PERIOD["interim"][:2])))
        self.assertEqual(cutoff.date(), OBSERVED.date())
        self.assertFalse(result["executionEnabled"])
        self.assertFalse(result["growthOutcomeMeasured"])
        self.assertEqual(result["pairedCoverage"], {"bothReconciled": 1})
        a, b = (result["results"][0][role] for role in watch.ROLES)
        self.assertEqual(a["checks"], b["checks"])
        self.assertTrue(a["readableOriginals"])
        for side in (a, b):
            self.assertEqual(side["priceStatus"], "notEvaluated")
            self.assertNotIn("reviewCeilingWon", side)
            self.assertNotIn("dilution", side["checks"])

    def test_one_side_without_evidence_is_not_a_losing_stock(self):
        plan, audit, peer = self.fixture()
        with (patch.object(watch.publisher.scan, "dart_codes", return_value={CODE: "01234567"}),
              patch.object(watch.publisher.filings, "collect_raw", return_value={
                  CODE: bundle(), peer: {"issue": "openDartRequestFailed"}})):
            result = watch.report(plan, audit, OBSERVED.date(), "test", now=OBSERVED)
        self.assertEqual(result["pairedCoverage"], {"oneReconciled": 1})
        self.assertEqual(result["results"][0]["rankCutoff"]["stage"], "collectionUnavailable")
        self.assertFalse(result["growthOutcomeMeasured"])

    def test_old_or_modified_plan_is_rejected_before_sources(self):
        plan, audit, _ = self.fixture()
        with patch.object(watch.publisher.scan, "dart_codes", side_effect=AssertionError("unexpected collection")):
            with self.assertRaisesRegex(ValueError, "new frozen"):
                watch.report(plan, audit, OBSERVED.date(), "test", since=OBSERVED.isoformat(), now=OBSERVED)
            with self.assertRaisesRegex(ValueError, "same frozen audit"):
                watch.report(plan | {"pairs": []}, audit, OBSERVED.date(), "test", now=OBSERVED)

    def test_repeat_on_same_cohort_rotates_bounded_batches(self):
        pairs = [{"shortlisted": f"{n:06d}", "rankCutoff": f"{n+10:06d}"} for n in range(3)]
        plan = {"scanAt": datetime(2026, 12, 15, tzinfo=watch.publisher.scan.KST).isoformat(), "pairs": pairs}
        self.assertEqual(watch.select_batch(plan, date(2026, 12, 17)), (pairs[:2], 1))
        self.assertEqual(watch.select_batch(plan, date(2026, 12, 22)), (pairs[2:], 2))

    def test_published_handoff_requires_same_scan_and_no_later_feed(self):
        plan, _, peer = self.fixture()
        feed = {"mode": "dailyCollection", "executionEnabled": False, "asOf": OBSERVED.date().isoformat(),
                "observedAt": OBSERVED.isoformat(), "discovery": {"screenedAt": plan["scanAt"]},
                "companies": {CODE: {"discovery": {"stage": "valuationEvidencePending"}}}}
        get = lambda data, code: watch.published_handoff(data, plan["scanAt"], OBSERVED.date(), code)
        self.assertEqual(get(feed, CODE), "discoveryReviewObserved")
        self.assertEqual(get(feed, peer), "notObservedInPublishedFeed")
        self.assertEqual(get(feed | {"asOf": "2026-12-17"}, peer), "noMatchingReviewFeed")


if __name__ == "__main__":
    unittest.main()
