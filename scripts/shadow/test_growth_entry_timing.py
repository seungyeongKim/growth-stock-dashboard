from collections import Counter
from datetime import timedelta
import unittest
from unittest.mock import Mock

import growth_entry_timing as timing
import growth_first_entry as entry
from test_growth_first_entry import BOARD, CODE, FRI, ROSTER, THU, WED, mark, review


CALENDAR = {"2026": {"source": timing.krx.SOURCE, "market": "KRX", "checkedAt": WED.isoformat(),
                     "closures": ["2026-01-01", "2026-05-01", "2026-09-24", "2026-12-25", "2026-12-31"]}}


class EntryTimingComparison(unittest.TestCase):
    def fixture(self):
        return entry.freeze(CODE, review(2500), BOARD, mark(WED, closing=2500), WED, WED)

    def run_day(self, saved, cases, day, opening, *, shares=20_000, stock=None):
        return timing.update(saved, cases, ROSTER, {CODE: mark(day, opening=opening, shares=shares)}, day,
                             calendar=CALENDAR, get_stock=stock or Mock(return_value={}))

    def summarize(self, data, case, when):
        return timing.summarize(data[case["caseId"]], when.date().isoformat(), CALENDAR)

    def test_first_open_and_later_at_ceiling_have_same_anchor_and_horizon(self):
        case = self.fixture()
        start = self.run_day({}, [case], WED, 2500)
        one = self.run_day(start, [case], THU, 2520)
        note = self.summarize(one, case, THU)
        self.assertEqual(note["immediate"], {"state": "observedOpen", "session": "2026-12-17", "openWon": 2520})
        self.assertEqual(note["waitForCeiling"]["state"], "waiting")
        next_phase = entry.freeze(CODE, review(2300), BOARD, mark(FRI), FRI, FRI)
        two = self.run_day(one, [case, next_phase], FRI, 2400)
        self.assertEqual(len(two), 1)
        note = self.summarize(two, case, FRI)
        self.assertEqual(note["waitForCeiling"], {"state": "observedOpenAtOrBelowCeiling", "unverifiedWeekdays": 0,
                                                 "session": "2026-12-18", "openWon": 2400,
                                                 "unverifiedCalendarDays": 0, "missingTradingDayQuotes": 0, "confirmedClosedWeekdays": 0})
        self.assertEqual(note["commonReviewOnOrAfter"], "2029-12-16")
        self.assertEqual(timing.load(timing.serialize(two, "2026-12-18"), FRI.date(), {("a", "b"): case}), two)
        # Neither a later channel revision nor another check overwrites a confirmed observation.
        self.assertEqual(self.run_day(two, [case], FRI, 2300), two)

    def test_missing_first_open_cannot_be_replaced_by_the_later_open(self):
        case = self.fixture()
        before = self.run_day({}, [case], WED, 2500)
        later = self.run_day(before, [case], FRI, 2250)
        note = self.summarize(later, case, FRI)
        self.assertEqual(note["immediate"]["state"], "firstOpenUnverified")
        self.assertEqual(note["waitForCeiling"]["unverifiedWeekdays"], 1)
        self.assertEqual(note["waitForCeiling"]["openWon"], 2250)
        recovered = self.run_day(later, [case], FRI, 2250, stock=Mock(return_value=mark(THU, opening=2200)))
        note = self.summarize(recovered, case, FRI)
        self.assertEqual(note["immediate"]["openWon"], 2200)
        self.assertEqual(note["waitForCeiling"]["session"], THU.date().isoformat())
        self.assertEqual(note["waitForCeiling"]["unverifiedWeekdays"], 0)

    def test_intraday_low_share_change_and_expired_window_never_invent_an_entry(self):
        case = self.fixture()
        before = self.run_day({}, [case], WED, 2500)
        one = self.run_day(before, [case], THU, 2520)
        note = self.summarize(one, case, THU)
        self.assertEqual(note["waitForCeiling"]["state"], "waiting")  # Closing and low were below the ceiling.
        two = self.run_day(one, [case], FRI, 2000, shares=30_000)
        note = self.summarize(two, case, FRI)
        self.assertEqual(note["waitForCeiling"]["state"], "shareBasisChanged")
        self.assertNotIn("openWon", note["waitForCeiling"])
        expired_day = THU + timedelta(days=70)
        expired = self.run_day(one, [case], expired_day, 1900)
        note = self.summarize(expired, case, expired_day)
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

    def test_official_holiday_is_skipped_but_missing_quote_is_not(self):
        signal = WED + timedelta(days=8)
        holiday = signal + timedelta(days=1)
        monday = signal + timedelta(days=4)
        case = entry.freeze(CODE, review(2500), BOARD, mark(signal, closing=2500), signal, signal)
        opened = self.run_day({}, [case], signal, 2500)
        no_request = Mock(side_effect=AssertionError("a confirmed holiday cannot request stock prices"))
        observed = timing.update(opened, [case], ROSTER, {}, holiday, calendar=CALENDAR, get_stock=no_request)
        self.assertEqual(self.summarize(observed, case, holiday)["immediate"],
                         {"state": "notYetObserved", "session": "2026-12-28"})
        no_request.assert_not_called()
        missing = timing.update(observed, [case], ROSTER, {}, monday, calendar=CALENDAR, get_stock=Mock(return_value={}))
        outcome = self.summarize(missing, case, monday)
        self.assertEqual(outcome["immediate"]["state"], "firstOpenUnverified")
        self.assertEqual(outcome["waitForCeiling"]["missingTradingDayQuotes"], 1)
        self.assertEqual(outcome["waitForCeiling"]["confirmedClosedWeekdays"], 1)
        self.assertEqual(outcome["waitForCeiling"]["unverifiedCalendarDays"], 0)

    def test_missing_calendar_accepts_only_a_verified_bar_for_its_own_date(self):
        case = self.fixture()
        no_request = Mock(side_effect=AssertionError("use the already verified current quote"))
        activity = Counter()
        checked = timing.update({}, [case], ROSTER, {CODE: mark(THU)}, THU, get_stock=no_request, activity=activity)
        outcome = timing.summarize(checked[case["caseId"]], THU.date().isoformat())
        self.assertEqual(outcome["immediate"]["state"], "observedOpen")
        self.assertEqual(outcome["waitForCeiling"]["unverifiedCalendarDays"], 0)
        self.assertEqual(activity["calendarRecoveredFromQuote"], 1)
        # A stale or incomplete quote is not a trading day or a holiday.
        invalid = timing.update({}, [case], ROSTER, {CODE: mark(WED)}, THU, get_stock=no_request)
        outcome = timing.summarize(invalid[case["caseId"]], THU.date().isoformat())
        self.assertEqual(outcome["immediate"]["state"], "calendarUnverified")
        self.assertEqual(outcome["waitForCeiling"]["missingTradingDayQuotes"], 0)
        self.assertEqual(outcome["waitForCeiling"]["unverifiedCalendarDays"], 1)
        self.assertNotIn("openWon", outcome["immediate"])
        no_request.assert_not_called()

    def test_missing_calendar_retries_historical_gap_without_guessing_holidays(self):
        case = self.fixture()
        start = timing.update({}, [case], ROSTER, {CODE: mark(WED)}, WED)
        later_quote = mark(FRI, opening=2600)
        fetch = Mock(return_value=mark(THU, opening=2350))
        activity = Counter()
        checked = timing.update(start, [case], ROSTER, {CODE: later_quote}, FRI, get_stock=fetch, activity=activity)
        result = timing.summarize(checked[case["caseId"]], FRI.date().isoformat())
        self.assertEqual(result["immediate"]["openWon"], 2350)
        self.assertEqual(result["waitForCeiling"]["session"], THU.date().isoformat())
        self.assertEqual(activity["calendarRecoveredFromQuote"], 2)
        fetch.assert_called_once()

    def test_share_basis_change_with_missing_calendar_retains_verifiable_witness(self):
        case = self.fixture()
        checked = timing.update({}, [case], ROSTER, {CODE: mark(THU, shares=30000)}, THU)
        key = case["caseId"]
        day = THU.date().isoformat()
        row = checked[key]
        self.assertEqual(timing.summarize(row, day)["waitForCeiling"]["state"], "shareBasisChanged")
        self.assertEqual(timing.load(timing.serialize(checked, day), THU.date(), {key: case}), checked)
        event = row["openings"][day] | {"quote": mark(WED, shares=30000)}
        with self.assertRaisesRegex(ValueError, "dated quote witness"):
            timing.load(timing.serialize({key: row | {"openings": {day: event}}}, day), THU.date(), {key: case})

    def test_calendar_fetch_retries_once_and_records_the_final_failure_type(self):
        case = self.fixture()
        activity = Counter()
        fetch = Mock(side_effect=[OSError("temporary network"), CALENDAR["2026"]])
        result, missed = timing.refresh_calendar({}, [case], THU.date(), THU, fetch=fetch, activity=activity)
        self.assertEqual((result, missed), (CALENDAR, 0))
        self.assertEqual(activity["calendarFetchRecovered"], 1)
        self.assertEqual(fetch.call_count, 2)
        fetch = Mock(side_effect=TimeoutError("timed out"))
        result, missed = timing.refresh_calendar({}, [case], THU.date(), THU, fetch=fetch, activity=activity)
        self.assertEqual((result, missed), ({}, 1))
        self.assertEqual(activity["calendarFailureTimeoutError"], 1)
        self.assertEqual(fetch.call_count, 2)

    def test_existing_verified_open_survives_missing_year_calendar_but_not_an_unknown_earlier_day(self):
        case = self.fixture()
        state = self.run_day({}, [case], THU, 2520)
        row = state[case["caseId"]]
        note = timing.summarize(row, THU.date().isoformat())
        self.assertEqual(note["immediate"]["openWon"], 2520)
        self.assertEqual(note["waitForCeiling"]["unverifiedCalendarDays"], 0)
        # A later observation never proves that an earlier weekday was closed.
        later = timing.anchor(case) | {"openings": {FRI.date().isoformat(): timing.observe(row, mark(FRI, opening=2250), FRI)}}
        lost = timing.summarize(later, FRI.date().isoformat())
        self.assertEqual(lost["immediate"]["state"], "calendarUnverified")
        self.assertEqual(lost["waitForCeiling"]["unverifiedCalendarDays"], 1)
        self.assertEqual(lost["waitForCeiling"]["openWon"], 2250)
        conflict = {"2026": CALENDAR["2026"] | {"closures": CALENDAR["2026"]["closures"] + [THU.date().isoformat()]}}
        self.assertNotEqual(timing.summarize(row, THU.date().isoformat(), conflict)["immediate"]["state"], "observedOpen")

    def test_health_distinguishes_update_no_new_missing_and_retained(self):
        case = self.fixture()
        day = THU.date().isoformat()
        previous = timing.serialize(self.run_day({}, [case], WED, 2500), WED.date().isoformat(), CALENDAR)
        held = timing.refresh_comparison(previous, previous["pairs"], {}, None, ROSTER, {}, THU, THU)
        self.assertNotIn("entryTimingComparison", held)
        self.assertEqual(held["entryTimingHealth"]["status"], "carriedForward")
        self.assertEqual(held["entryTimingHealth"]["observationsAsOf"], previous["asOf"])
        self.assertEqual(timing.health(day, previous)["status"], "checkedNoNewObservations")
        self.assertEqual(timing.health(day, previous, {"verifiedOpen": 1})["status"], "updated")
        self.assertEqual(timing.health(day, previous, {"openUnverified": 1})["status"], "incomplete")

    def test_calendar_rejects_partial_wrong_year_or_replayed_rows(self):
        krx = timing.krx
        rows = [{"calnd_dd": d, "calnd_dd_dy": d, "holdy_nm": "KRX holiday"}
                for d in CALENDAR["2026"]["closures"]]
        self.assertEqual(krx.parse(2026, {"block1": rows}), CALENDAR["2026"]["closures"])
        krx.validate(CALENDAR)
        for invalid in ([*rows, rows[0]], rows[:1] + [{"calnd_dd": "2027-01-01"}]):
            with self.assertRaises(ValueError):
                krx.parse(2026, {"block1": invalid})
        with self.assertRaisesRegex(ValueError, "full KRX year"):
            krx.validate({"2026": CALENDAR["2026"] | {"closures": ["2026-01-01"]}})


if __name__ == "__main__":
    unittest.main()
