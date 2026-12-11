import unittest

import growth_discovery_review as discovery
from test_build_growth_paper_evidence import CODE, OBSERVED, bundle, engine, original
from test_growth_review_prices import fixture
from test_run_growth_paper import POLICY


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
        self.assertEqual(len(draft["originalReceipts"]), 2)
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
