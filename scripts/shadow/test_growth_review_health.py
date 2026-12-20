import unittest

import growth_review_health as health


DAY = "2026-12-21"


class ReviewEvidenceHealth(unittest.TestCase):
    def test_hold_topics_overlap_and_missing_diagnostics_are_not_a_weakness(self):
        report = health.hold_summary({"a": {"status": "held", "holdDiagnostics": {"collectionFailure": [{}], "interpretationNeeded": [{}]}},
                                      "b": {"status": "held"}, "c": {"status": "calculated"}})
        self.assertEqual(report, {"held": 2, "categoriesOverlap": True, "collectionFailure": 1, "interpretationNeeded": 1,
                                  "confirmedWeakness": 0, "unclassified": 1})
    def test_pending_is_not_a_failure_and_approved_missing_archive_is(self):
        row = {"lastMonitoredOn": DAY, "state": "detailedReviewHeld"}
        pending = health.build(DAY, {"123456": row}, {"123456"}, {"123456"}, {}, {}, None)
        self.assertEqual(pending["status"], "awaitingEvidence")
        self.assertEqual(pending["fullApproved"], 0)
        self.assertFalse(pending["archiveGaps"])
        row = row | {"state": "recalculated", "lastFullReviewOn": DAY}
        missing = health.build(DAY, {"123456": row}, {"123456"}, {"123456"}, {}, {}, None)
        self.assertEqual(missing["status"], "incomplete")
        self.assertEqual(len(missing["archiveGaps"]), 2)
        self.assertEqual(missing["recordOutcomes"]["normalizedHistory"], {"missingOutcome": 1})

    def test_duplicate_success_and_stale_peer_are_distinguished(self):
        row = {"lastMonitoredOn": DAY, "state": "recalculated", "lastFullReviewOn": DAY,
               "normalizedHistoryStatus": "reviewedEvidenceStored", "valueRevisionIdentityVerified": True,
               "normalizedHistory": {}, "valueRevisionHistory": {},
               "latestReviewedEvidenceCheck": {"asOf": DAY, "usedForValuation": False, "normalizedHistory": "unchangedBasis", "valueRevision": "recorded"}}
        p = {"quoteDate": DAY, "eligible": 10, "matched": 9}
        r = health.build(DAY, {"123456": row}, {"123456"}, {"123456"}, {}, {"industryMultipleReference": p}, (p, {}))
        self.assertEqual(r["status"], "checked")
        self.assertEqual(r["recordOutcomes"]["normalizedHistory"], {"unchangedBasis": 1})
        self.assertEqual(r["recordOutcomes"]["valueRevision"], {"recorded": 1})
        quote_only = health.build(DAY, {"123456": row | {"state": "unchangedBasis"}}, {"123456"}, set(), {},
                                  {"industryMultipleReference": p}, (p, {}))
        self.assertEqual(quote_only["status"], "checked")
        self.assertEqual(quote_only["fullApproved"], 0)
        self.assertEqual(health.peer_state({"industryMultipleReference": {"quoteDate": "2026-12-01"}}, None, DAY)["state"], "awaitingFreshUniverseScan")
        self.assertEqual(health.peer_state({"updatedAt": "2026-12-22T05:00:00+09:00", "industryMultipleReference": p}, None, DAY)["state"], "scanAfterReviewCutoff")
        self.assertEqual(health.peer_state({"updatedAt": "2026-12-21T05:00:00+09:00", "industryMultipleReference": p}, None, DAY)["state"], "unverifiedSnapshot")
