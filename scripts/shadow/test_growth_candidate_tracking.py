import unittest

from growth_candidate_tracking import note_assignment, update


def queue(day, *codes):
    return {"status": "ready", "screenedAt": day + "T16:00:18+09:00",
            "available": {code: {"name": code, "track": "verified", "rank": i} for i, code in enumerate(codes, 1)}}


def prior(day, q, state=None, companies=None):
    return {"asOf": day, "executionEnabled": False, "mode": "dailyCollection", "companies": companies or {},
            "discovery": {"screenedAt": q["screenedAt"], "candidateTracking": state or {}}}


class CandidateTracking(unittest.TestCase):
    def test_seed_keeps_waiting_candidates_and_does_not_treat_rank_change_as_failure(self):
        q = queue("2026-12-15", "000001", "000002")
        current = prior("2026-12-15", q)
        seed = {"scanAt": q["screenedAt"], "matchedReviewDates": ["2026-12-15"], "executionEnabled": False,
                "shortlisted": {c: r | {"handoff": "handoffNotObserved"} for c, r in q["available"].items()}}
        q2 = queue("2026-12-16", "000002", "000003")
        result = update(current, seed, q2, {}, {}, "2026-12-16")
        self.assertEqual(result["counts"], {"outsideShortlistUnreviewed": 1, "awaitingFirstReview": 2})
        self.assertEqual(result["records"]["000001"]["firstSeen"], "2026-12-15")
        self.assertIsNone(result["records"]["000001"]["scanOrder"])
        self.assertEqual(result["records"]["000002"]["waitingForFirstOriginalRequestDays"], 1)
        self.assertIs(result["executionEnabled"], False)
        unrelated = update(current, seed | {"scanAt": "2026-12-14T16:00:18+09:00"}, q2, {}, {}, "2026-12-16")
        self.assertNotIn("000001", unrelated["records"])

    def test_missing_scan_keeps_history_and_reentry_can_be_reviewed(self):
        q = queue("2026-12-15", "000001")
        start = update(None, None, q, {}, {}, "2026-12-15")
        state = prior("2026-12-15", q, start)
        missing = update(state, None, {"status": "scanUnavailable", "available": {}}, {}, {}, "2026-12-16")
        self.assertEqual(missing["records"]["000001"]["stage"], "currentShortlistUnknown")
        self.assertEqual(missing["records"]["000001"]["lastSeen"], "2026-12-15")
        q2 = queue("2026-12-17", "000001")
        held = {"status": "held", "discovery": {"stage": "statementsPending", "filingRequestIssued": True},
                "holdDiagnostics": {"collectionFailure": [{"code": "filingFetchFailed"}]}}
        next_result = update(prior("2026-12-16", q, missing), None, q2, {}, {"000001": held}, "2026-12-17")
        row = next_result["records"]["000001"]
        self.assertEqual((row["firstSeen"], row["firstFilingRequest"], row["lastOutcome"]),
                         ("2026-12-15", "2026-12-17", "reviewCollectionFailed"))
        self.assertEqual(row["waitingForFirstOriginalRequestDays"], 2)

    def test_preflight_assignment_never_counts_as_request(self):
        q = queue("2026-12-15", "000001")
        blocked = {"status": "held", "discovery": {"stage": "screenUnconfirmed", "filingRequestIssued": False},
                   "holdDiagnostics": {"collectionFailure": [{"code": "sameDayCloseUnverified"}]}}
        failed = update(None, None, q, {}, {"000001": blocked}, "2026-12-15")
        row = failed["records"]["000001"]
        self.assertEqual(row["firstAssignment"], "2026-12-15")
        self.assertIsNone(row["firstFilingRequest"])
        self.assertIsNone(row["firstOriginalRequest"])
        self.assertEqual(row["stage"], "currentScreenUnconfirmed")
        self.assertEqual(failed["observedStagesToday"], {"assignment": 1, "filingRequest": 0, "originalRequest": 0,
                                                        "sourcesReady": 0, "valuation": 0})
        partial = {"status": "held", "discovery": {"stage": "originalsOrEventCoveragePending",
                                                    "filingRequestIssued": True, "originalRequestIssued": True}}
        next_result = update(prior("2026-12-15", q, failed), None, q, {}, {"000001": partial}, "2026-12-16")
        row = next_result["records"]["000001"]
        self.assertEqual(row["firstAssignment"], "2026-12-15")
        self.assertEqual(row["firstOriginalRequest"], "2026-12-16")
        self.assertIsNone(row["firstSourcesReady"])
        self.assertIsNone(row["firstValuation"])

    def test_legacy_without_receipts_is_unknown_not_never_requested(self):
        row = {}
        note_assignment(row, {"status": "held", "discovery": {"stage": "originalsOrEventCoveragePending",
                                                              "statementStatus": "reconciled", "originalReceipts": []}},
                        "2026-12-15")
        self.assertEqual(row["firstFilingRequest"], "2026-12-15")
        self.assertIsNone(row["lastAssignmentProgress"]["originalRequestIssued"])
        self.assertNotIn("firstOriginalRequest", row)


if __name__ == "__main__":
    unittest.main()
