from datetime import timedelta
import unittest

import growth_discovery_review as discovery
import growth_note_progress as notes_progress
from test_build_growth_paper_evidence import CODE, OBSERVED, bundle as base_bundle, engine, original
from test_growth_review_prices import fixture
from test_run_growth_paper import POLICY


def bundle():
    raw = base_bundle()
    receipt = raw["prior"]["list"][0]["rcept_no"]
    raw["originalDocuments"][receipt] = original(receipt)
    return raw


def scan(*groups):
    rows = [{ "code": f"{i:06d}", "name": f"Issuer {i}", "market": "KOSDAQ", "rank": rank + 1,
              "track": track, "newInTop": new}
            for track, group in zip(POLICY["entryTracks"], groups)
            for rank, (i, new) in enumerate(group)]
    return {"updatedAt": "2026-11-30T22:00:00+09:00", "tracks": {
        t: {"items": [r for r in rows if r["track"] == t]} for t in POLICY["entryTracks"]}}


class DiscoveryReview(unittest.TestCase):
    def test_prioritizes_new_codes_and_rotates_once_attempted(self):
        source = scan([(i, False) for i in range(12)], [(2, True), (12, True)], [(3, True)])
        first = discovery.plan(source, {}, {"000012": {}}, OBSERVED, POLICY, engine)
        self.assertEqual(len(first["selected"]), 8)
        self.assertEqual(first["eligible"], 12)
        self.assertEqual(first["deferred"], 4)
        self.assertEqual(list(first["selected"])[0:2], ["000002", "000003"])
        self.assertNotIn("000012", first["selected"])
        prior = dict.fromkeys(first["selected"], "2026-12-01")
        second = discovery.plan(source, prior, {}, engine.local("2026-12-02T20:43:00+09:00"), POLICY, engine)
        self.assertIn("000012", second["selected"])
        self.assertTrue(set(second["selected"]).difference(first["selected"]))
        self.assertEqual(len(discovery.plan(source, {}, dict.fromkeys(map(str, range(18))),
                                            OBSERVED, POLICY, engine)["selected"]), 2)

    def test_bad_or_expired_scan_never_replaces_pinned_reviews(self):
        source = scan([(1, True)])
        for stamp, status in (("2026-12-02T20:01:00+09:00", "scanNotCurrent"),
                              ("2026-10-01T20:01:00+09:00", "scanNotCurrent"),
                              ("invalid", "scanUnavailable")):
            queue = discovery.plan(source | {"updatedAt": stamp}, {}, {}, OBSERVED, POLICY, engine)
            self.assertEqual(queue["status"], status)
            self.assertEqual(queue["selected"], {})

    def test_collects_originals_and_does_not_promote_keyword_silence(self):
        source, _, facts, cfg = fixture()
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts, bundle(), OBSERVED, engine.filings)
        self.assertEqual(len(draft["originalReceipts"]), 3)
        self.assertFalse(draft["reasonCodes"])
        quote = {"closeWon": 8000, "listedShares": 1200}
        hold = discovery.result_for(draft, facts, None, quote, OBSERVED, POLICY, engine)
        self.assertEqual(hold["status"], "held")
        self.assertNotIn("reviewCeilingWon", hold)
        self.assertTrue(hold["nextChecks"])
        self.assertTrue(hold["sources"])
        bound = cfg | {"reviewedDocumentHashes": draft["documentHashes"],
                       "reviewedActionableFindings": draft["actionableFindingIds"]}
        result = discovery.result_for(draft, facts, bound, quote, OBSERVED, POLICY, engine)
        self.assertEqual(result["status"], "calculated")
        self.assertFalse(result["executionEligible"])
        damaged = draft | {"documentHashes": {}}
        self.assertEqual(discovery.result_for(damaged, facts, bound, quote, OBSERVED, POLICY, engine)["status"], "held")

    def test_unsafe_original_finding_gets_specific_next_check(self):
        source, _, facts, _ = fixture()
        raw = bundle()
        receipt = facts["recentReceipt"]
        raw["originalDocuments"][receipt] = original(receipt, "<P>일회성 처분이익 123억원을 인식하였습니다.</P>")
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts, raw, OBSERVED, engine.filings)
        self.assertEqual(draft["topics"], ["earnings"])
        self.assertIn("discoveryUnresolvedNotes", draft["reasonCodes"])
        self.assertIn(discovery.TOPICS["earnings"], draft["nextChecks"])

    def test_same_day_event_stays_held_but_is_not_a_missing_archive(self):
        source, _, facts, cfg = fixture()
        receipt = OBSERVED.strftime("%Y%m%d") + "900001"
        event = {"receipt": receipt, "source": engine.filings.PUBLIC_DOC + receipt}
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts | {"eventFlags": [event]},
                                      bundle(), OBSERVED, engine.filings)
        self.assertEqual(draft["missingOriginalReceipts"], [])
        self.assertEqual(draft["deferredOriginalReceipts"], [receipt])
        self.assertEqual(draft["originalDiagnostics"][receipt], {"issue": "originalDocumentOutsideCutoff"})
        bound = cfg | {"reviewedDocumentHashes": draft["documentHashes"],
                       "reviewedActionableFindings": draft["actionableFindingIds"]}
        result = discovery.result_for(draft, facts, bound, {"closeWon": 8000, "listedShares": 1200}, OBSERVED, POLICY, engine)
        self.assertEqual(result["status"], "held")
        self.assertNotIn("reviewCeilingWon", result)

    def test_readable_document_over_review_limit_is_not_a_download_gap(self):
        source, _, facts, _ = fixture()
        receipt = facts["recentReceipt"]
        raw = bundle()
        details = "".join(f"<P>일회성 처분이익 {i}억원을 인식하였습니다.</P>" for i in range(1, 15))
        raw["originalDocuments"][receipt] = original(receipt, details)
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts, raw, OBSERVED, engine.filings)
        self.assertEqual(draft["missingOriginalReceipts"], [])
        self.assertEqual(draft["originalDiagnostics"][receipt]["reviewLimitTopics"], ["earnings"])
        self.assertIn("discoveryOriginalsIncomplete", draft["reasonCodes"])
        self.assertTrue(any("검토 한도" in check for check in draft["nextChecks"]))

    def test_exhausting_pages_cannot_clear_unresolved_notes_for_valuation(self):
        source, _, facts, cfg = fixture()
        item = source["payload"]["rows"][0]
        receipt = facts["recentReceipt"]
        raw = bundle()
        count = notes_progress.PAGE_SIZE + 5
        raw["originalDocuments"][receipt] = original(receipt, "".join(
            f"<P>일회성 처분이익 {i}억원을 인식하였습니다.</P>" for i in range(1, count + 1)))
        next_day = OBSERVED + timedelta(days=1)
        checkpoint, first = notes_progress.update(raw, facts, None, OBSERVED.date().isoformat())
        complete, second = notes_progress.update(raw, facts, checkpoint, next_day.date().isoformat())
        self.assertGreater(first[receipt]["remainingUnindexed"], 0)
        self.assertEqual(second[receipt]["remainingUnindexed"], 0)
        draft = discovery.filing_draft(item, facts, raw, next_day, engine.filings, checkpoint=complete)
        approved_ids = cfg | {"reviewedDocumentHashes": draft["documentHashes"],
                              "reviewedActionableFindings": draft["actionableFindingIds"]}
        held = discovery.result_for(draft, facts, approved_ids, {"closeWon": 8000, "listedShares": 1200}, next_day,
                                    POLICY, engine)
        self.assertTrue(second[receipt]["requiresSemanticReview"])
        self.assertNotIn("discoveryOriginalsIncomplete", draft["reasonCodes"])
        self.assertEqual(len(draft["findingRequirements"]), count)
        self.assertEqual(held["status"], "held")
        self.assertNotIn("reviewCeilingWon", held)

    def test_prior_report_is_part_of_discovery_authorization(self):
        source, _, facts, _ = fixture()
        raw = bundle()
        del raw["originalDocuments"][facts["priorPeriodReceipt"]]
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts, raw, OBSERVED, engine.filings)
        self.assertIn(facts["priorPeriodReceipt"], draft["missingOriginalReceipts"])
        self.assertIn("discoveryOriginalsIncomplete", draft["reasonCodes"])

    def test_manual_adjustment_needs_finding_specific_binding_and_current_document(self):
        source, _, facts, cfg = fixture()
        raw = bundle()
        receipt = facts["recentReceipt"]
        raw["originalDocuments"][receipt] = original(receipt, "<P>일회성 처분이익 500,000원을 인식하였습니다.</P>")
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts, raw, OBSERVED, engine.filings)
        fid, = draft["findingRequirements"]
        requirement = draft["findingRequirements"][fid]
        bound = cfg | {"reviewedDocumentHashes": draft["documentHashes"],
                       "reviewedActionableFindings": draft["actionableFindingIds"]}
        q = {"closeWon": 8000, "listedShares": 1200}
        def value(registry, evidence=draft):
            return discovery.result_for(evidence, facts, registry, q, OBSERVED, POLICY, engine)
        self.assertEqual(value(bound)["status"], "held")
        resolution = {k: requirement[k] for k in ("receipt", "category", "documentSha256")} | {
            "treatment": "earningsAdjustment", "effectId": "one-off", "rationale": "Approved disposal adjustment",
            "evidenceSources": [requirement["source"]]}
        approved = bound | {"findingResolutions": {fid: resolution}}
        self.assertEqual(value(approved)["status"], "calculated")
        self.assertFalse(value(approved)["executionEligible"])
        damaged = approved | {"findingResolutions": {fid: resolution | {"documentSha256": "invalid"}}}
        self.assertEqual(value(damaged)["status"], "held")
        raw["originalDocuments"][receipt] = original(receipt, "<P>일회성 처분이익 600,000원을 인식하였습니다.</P>")
        corrected = discovery.filing_draft(source["payload"]["rows"][0], facts, raw, OBSERVED, engine.filings)
        self.assertEqual(value(approved, corrected)["status"], "held")

    def test_event_batch_retains_verified_earlier_receipts_and_detects_correction(self):
        source, _, facts, _ = fixture()
        events = ["20261118000001", "20261119000002", "20261120000003"]
        facts["eventFlags"] = [{"receipt": r, "source": engine.filings.PUBLIC_DOC+r} for r in events]
        first, second = bundle(), bundle()
        receipts = notes_progress.event_requests(events, None)
        first["materialEventDocuments"] = {r: original(r) for r in receipts}
        checkpoint, _ = notes_progress.update(first, facts, None, OBSERVED.date().isoformat())
        next_batch = notes_progress.event_requests(events, checkpoint)
        self.assertIn(events[-1], next_batch)
        second["materialEventDocuments"] = {r: original(r) for r in next_batch}
        following = OBSERVED + timedelta(days=1)
        stored, _ = notes_progress.update(second, facts, checkpoint, following.date().isoformat())
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts, second, following, engine.filings, checkpoint=stored)
        self.assertEqual(len(draft["documentHashes"]), 6)
        self.assertEqual(len(draft["manifestCoverage"]["retainedEvents"]), 1)
        self.assertNotIn("discoveryOriginalsIncomplete", draft["reasonCodes"])
        self.assertIn("discoveryUnresolvedEvents", draft["reasonCodes"])
        correction = "20261201000234"
        facts["eventFlags"].append({"receipt": correction, "source": engine.filings.PUBLIC_DOC+correction})
        draft = discovery.filing_draft(source["payload"]["rows"][0], facts, second, following, engine.filings, checkpoint=stored)
        self.assertIn(correction, draft["deferredOriginalReceipts"])
        self.assertIn("discoveryOriginalsIncomplete", draft["reasonCodes"])
