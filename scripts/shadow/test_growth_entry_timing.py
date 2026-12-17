from datetime import timedelta
import unittest
from unittest.mock import Mock

import growth_entry_timing as timing
import growth_first_entry as entry
from test_growth_first_entry import BOARD, CODE, FRI, ROSTER, THU, WED, mark, review


class EntryTimingComparison(unittest.TestCase):
    def fixture(self):
        return entry.freeze(CODE, review(2500), BOARD, mark(WED, closing=2500), WED, WED)

    def run_day(self, saved, cases, day, opening, *, shares=20_000, stock=None):
        return timing.update(saved, cases, ROSTER, {CODE: mark(day, opening=opening, shares=shares)}, day,
                             get_stock=stock or Mock(return_value={}))

    def test_first_open_and_later_at_ceiling_have_same_anchor_and_horizon(self):
        case = self.fixture()
        start = self.run_day({}, [case], WED, 2500)
        one = self.run_day(start, [case], THU, 2520)
        note = timing.summarize(one[case["caseId"]], THU.date().isoformat())
        self.assertEqual(note["immediate"], {"state": "observedOpen", "session": "2026-12-17", "openWon": 2520})
        self.assertEqual(note["waitForCeiling"]["state"], "waiting")
        next_phase = entry.freeze(CODE, review(2300), BOARD, mark(FRI), FRI, FRI)
        two = self.run_day(one, [case, next_phase], FRI, 2400)
        self.assertEqual(len(two), 1)
        note = timing.summarize(two[case["caseId"]], FRI.date().isoformat())
        self.assertEqual(note["waitForCeiling"], {"state": "observedOpenAtOrBelowCeiling", "unverifiedWeekdays": 0,
                                                 "session": "2026-12-18", "openWon": 2400})
        self.assertEqual(note["commonReviewOnOrAfter"], "2029-12-16")
        self.assertEqual(timing.load(timing.serialize(two, "2026-12-18"), FRI.date(), {("a", "b"): case}), two)
        # Neither a later channel revision nor another check overwrites a confirmed observation.
        self.assertEqual(self.run_day(two, [case], FRI, 2300), two)

    def test_missing_first_open_cannot_be_replaced_by_the_later_open(self):
        case = self.fixture()
        before = self.run_day({}, [case], WED, 2500)
        later = self.run_day(before, [case], FRI, 2250)
        note = timing.summarize(later[case["caseId"]], FRI.date().isoformat())
        self.assertEqual(note["immediate"]["state"], "firstOpenUnverified")
        self.assertEqual(note["waitForCeiling"]["unverifiedWeekdays"], 1)
        self.assertEqual(note["waitForCeiling"]["openWon"], 2250)
        recovered = self.run_day(later, [case], FRI, 2250, stock=Mock(return_value=mark(THU, opening=2200)))
        note = timing.summarize(recovered[case["caseId"]], FRI.date().isoformat())
        self.assertEqual(note["immediate"]["openWon"], 2200)
        self.assertEqual(note["waitForCeiling"]["session"], THU.date().isoformat())
        self.assertEqual(note["waitForCeiling"]["unverifiedWeekdays"], 0)

    def test_intraday_low_share_change_and_expired_window_never_invent_an_entry(self):
        case = self.fixture()
        before = self.run_day({}, [case], WED, 2500)
        one = self.run_day(before, [case], THU, 2520)
        note = timing.summarize(one[case["caseId"]], THU.date().isoformat())
        self.assertEqual(note["waitForCeiling"]["state"], "waiting")  # Closing and low were below the ceiling.
        two = self.run_day(one, [case], FRI, 2000, shares=30_000)
        note = timing.summarize(two[case["caseId"]], FRI.date().isoformat())
        self.assertEqual(note["waitForCeiling"]["state"], "shareBasisChanged")
        self.assertNotIn("openWon", note["waitForCeiling"])
        expired_day = THU + timedelta(days=70)
        expired = self.run_day(one, [case], expired_day, 1900)
        note = timing.summarize(expired[case["caseId"]], expired_day.date().isoformat())
        self.assertEqual(note["waitForCeiling"]["state"], "windowUnverified")
        self.assertNotIn("openWon", note["waitForCeiling"])

    def test_cannot_add_altered_basis_or_unverified_prices_to_durable_ledger(self):
        case = self.fixture()
        state = self.run_day({}, [case], THU, 2520)
        key = case["caseId"]
        day = THU.date().isoformat()
        for row in (state[key] | {"ceilingWon": 2500},
                    state[key] | {"openings": {day: {"status": "openUnverified", "openWon": 2400}}}):
            with self.assertRaises(ValueError):
                timing.load(timing.serialize({key: row}, day), THU.date(), {key: case})


if __name__ == "__main__":
    unittest.main()
