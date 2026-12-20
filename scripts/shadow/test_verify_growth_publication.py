from copy import deepcopy
import unittest

import growth_entry_timing as timing
import growth_first_entry as entry
import growth_first_entry_ledger as ledger
import verify_growth_publication as verifier
from test_growth_first_entry import CODE, BOARD, THU, FRI, mark, review


def fixture():
    signal = entry.freeze(CODE, review(2500), BOARD, mark(THU, closing=2500), THU, THU)
    day = FRI.date().isoformat()
    row = timing.anchor(signal) | {"openings": {}}
    row["openings"][day] = timing.observe(row, mark(FRI, opening=2600), FRI)
    index = {(signal["caseId"], signal["phase"]): signal}
    book = ledger.serialize(index, FRI.date())
    state = timing.serialize({row["caseId"]: row}, day)
    book["entryTimingComparison"] = state
    feed = {"schema": 1, "asOf": day, "mode": "dailyCollection", "executionEnabled": False,
            "observedAt": FRI.isoformat(), "companies": {CODE: {"status": "held"}}, "counts": {"held": 1},
            "entryTimingComparison": timing.preview(state), "entryTimingHealth": timing.health(day, state),
            "firstEntryEvidence": {"schema": 1, "asOf": day, "executionEnabled": False, "performanceMeasured": False, "cases": [signal]}}
    return feed, book


class PublicationVerification(unittest.TestCase):
    def test_actual_open_preview_and_missing_optional_coverage(self):
        feed, book = fixture()
        r = verifier.verify(feed, book)
        self.assertEqual(r["integrity"], "verified")
        self.assertEqual(r["firstEntry"]["comparisonCases"], 1)
        self.assertIn("reviewEvidenceHealthNotPublishedYet", r["coverageWarnings"])
        malformed = deepcopy(feed)
        malformed["entryTimingComparison"]["recent"][0]["immediate"]["openWon"] = 999
        with self.assertRaisesRegex(ValueError, "preview differs"):
            verifier.verify(malformed, book)

    def test_existing_verified_open_or_retained_history_cannot_disappear(self):
        feed, book = fixture()
        lost = deepcopy(book)
        lost["entryTimingComparison"]["pairs"] = {}
        with self.assertRaisesRegex(ValueError, "comparison disappeared"):
            verifier.verify(feed, lost, old_book=book)
        prior = {"valuationWatch": {"records": {CODE: {"normalizedHistory": {"observations": [{"basisId": "a"}]}}}}}
        watch = {"schema": 1, "asOf": feed["asOf"], "executionEnabled": False,
                 "counts": {"recheckRequired": 1}, "records": {CODE: {"code": CODE, "state": "recheckRequired", "normalizedHistory": {"observations": []}}}}
        with self.assertRaisesRegex(ValueError, "retained evidence"):
            verifier.verify_watch(feed | {"valuationWatch": watch}, prior, [])

    def test_held_price_and_execution_state_fail_before_publishing(self):
        feed, book = fixture()
        feed["companies"][CODE]["reviewCeilingWon"] = 2400
        with self.assertRaisesRegex(ValueError, "held company"):
            verifier.verify(feed, book)
        with self.assertRaisesRegex(ValueError, "header"):
            verifier.verify(feed | {"executionEnabled": True}, book)
