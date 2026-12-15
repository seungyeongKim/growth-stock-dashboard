import unittest

import growth_selection_audit as audit


SCAN_AT = "2026-12-10T20:11:00+09:00"
FIRST, SECOND, THIRD, WATCH, NO_INPUT, REJECTED, NO_QUOTE = (
    f"{i:06d}" for i in range(1, 8)
)


def item(code, rank):
    return {"code": code, "rank": rank, "name": code}


def scan():
    return {"updatedAt": SCAN_AT, "markets": {"KOSPI": 7}, "eligibleCount": 7,
            "universeSource": "fixture", "annualPeriod": "2025 FY", "recentPeriod": "2026 Q3",
            "tracks": {"verified": {"qualified": 3, "items": [item(FIRST, 1), item(SECOND, 2)]},
                       "profitLed": {"qualified": 0, "items": []},
                       "salesImproving": {"qualified": 0, "items": []},
                       "salesWatch": {"qualified": 1, "items": [item(WATCH, 1)]}}}


def observations():
    return {FIRST: {"decision": "qualified", "track": "verified"},
            SECOND: {"decision": "qualified", "track": "verified"},
            THIRD: {"decision": "qualified", "track": "verified"},
            WATCH: {"decision": "qualified", "track": "salesWatch"},
            NO_INPUT: {"decision": "annualMissing"}, REJECTED: {"decision": "recentFail"},
            NO_QUOTE: {"decision": "quoteMissing", "track": "profitLed"}}


def feed(day, companies, scan_at=SCAN_AT):
    return {"asOf": day, "observedAt": day + "T20:43:00+09:00", "executionEnabled": False,
            "mode": "dailyCollection", "discovery": {"screenedAt": scan_at}, "companies": companies}


def reviewed(status, stage, *reasons):
    return {"status": status, "discovery": {"stage": stage}, "reasonCodes": list(reasons)}


class SelectionAuditTest(unittest.TestCase):
    def test_freezes_rank_cut_and_distinguishes_rejection_from_missing(self):
        snapshot = audit.freeze(scan(), observations(), "fixture")
        rows = snapshot["rows"]
        self.assertEqual(rows[FIRST]["stage"], "shortlisted")
        self.assertEqual(rows[THIRD]["stage"], "rankCutoff")
        self.assertEqual(rows[WATCH]["stage"], "observationOnly")
        self.assertEqual(rows[NO_INPUT]["stage"], "inputMissing")
        self.assertEqual(rows[NO_QUOTE]["stage"], "rankingQuoteUnverified")
        self.assertEqual(rows[REJECTED]["stage"], "screenRejected")
        report = audit.summarize(scan(), [], snapshot)
        self.assertEqual(report["marketStageCounts"]["rankCutoff"], 1)
        self.assertEqual(report["handoffCounts"], {"handoffNotObserved": 2})
        self.assertFalse(report["longTermFindingAbilityMeasured"])

    def test_archive_does_not_fabricate_rank_cut_names_or_pending_orders(self):
        older = feed("2026-12-10", {FIRST: reviewed("calculated", "priced", "regularPriceWithinCeiling")},
                     "2026-12-09T20:11:00+09:00")
        recent = feed("2026-12-11", {FIRST: reviewed("calculated", "priced", "regularPriceAboveCeiling")})
        report = audit.summarize(scan(), [older, recent])
        self.assertEqual(report["activeOutsideRankCut"], 1)
        self.assertIsNone(report["marketStageCounts"])
        self.assertEqual(set(report["shortlisted"]), {FIRST, SECOND})
        self.assertEqual(report["handoffCounts"], {"priceAboveReviewCeiling": 1, "handoffNotObserved": 1})

    def test_review_survives_rotation_and_separates_evidence_and_price(self):
        held = reviewed("held", "originalsOrEventCoveragePending", "originalFetchFailed") | {
            "holdDiagnostics": {"collectionFailure": [{"code": "originalFetchFailed"}]}}
        after = feed("2026-12-15", {FIRST: reviewed("calculated", "priced", "regularPriceAboveCeiling"),
                                    SECOND: {"status": "held"}})
        first = feed("2026-12-14", {FIRST: held, THIRD: reviewed("held", "valuationEvidencePending")})
        report = audit.summarize(scan(), [after, first])
        self.assertEqual([r["stage"] for r in report["shortlisted"][FIRST]["history"]],
                         ["reviewCollectionFailed", "priceAboveReviewCeiling"])
        self.assertEqual(report["shortlisted"][SECOND]["handoff"], "alreadyInReviewRegistry")
        self.assertEqual(report["reviewedOutsideThisShortlist"], [THIRD])

    def test_refuses_mismatched_scan_corrupted_audit_and_different_days(self):
        published = scan()
        snapshot = audit.freeze(published, observations(), "fixture")
        with self.assertRaisesRegex(ValueError, "does not match"):
            audit.summarize(published | {"eligibleCount": 999}, [], snapshot)
        with self.assertRaisesRegex(ValueError, "does not match"):
            audit.summarize(published, [], snapshot | {"scannerSha256": "corrupted"})
        with self.assertRaisesRegex(ValueError, "counts differ"):
            audit.freeze(published, {FIRST: observations()[FIRST]}, "fixture")
        with self.assertRaisesRegex(ValueError, "invalid daily review"):
            audit.summarize(published, [feed("2026-12-09", {})])
        with self.assertRaisesRegex(ValueError, "conflicting daily review"):
            audit.summarize(published, [feed("2026-12-11", {}), feed("2026-12-11", {FIRST: {}})])

    def test_expected_handoff_distinguishes_unpublished_day_from_wrong_scan(self):
        expected = "2026-12-15"
        old = feed("2026-12-14", {})
        wrong = feed(expected, {}, "2026-12-09T20:11:00+09:00")
        correct = feed(expected, {FIRST: reviewed("held", "valuationEvidencePending", "autoDilutionUnresolved")})
        self.assertEqual(audit.handoff_status(scan(), [old], expected)["status"], "dailyReviewNotPublished")
        self.assertEqual(audit.handoff_status(scan(), [old, wrong], expected)["status"], "marketScanMismatch")
        self.assertEqual(audit.handoff_status(scan(), [old, correct], expected)["handoffCounts"],
                         {"reviewEvidencePending": 1, "handoffNotObserved": 1})


if __name__ == "__main__":
    unittest.main()
