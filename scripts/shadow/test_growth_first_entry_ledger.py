from datetime import date, timedelta
from importlib import import_module
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import growth_first_entry as entry
import growth_first_entry_ledger as ledger
import growth_entry_timing as timing
from test_growth_first_entry import BOARD, CODE, ROSTER, THU, WED, mark, review


class DurableFirstEntryLedger(unittest.TestCase):
    def advance(self, archive, day, *, price=2300, takes=True):
        etf = Mock(return_value={"code": entry.ETFS[BOARD], "session": day.date().isoformat(), "openWon": 40000})
        rows = {CODE: review(price)} if takes else {}
        journal = entry.update(None, rows, ROSTER, {CODE: mark(day, opening=2350, closing=price)}, day, day,
                               archived=archive, get_etf=etf)
        return journal, ledger.merge(archive, journal)

    def test_frozen_cases_outlive_the_preview_and_same_basis_does_not_start_again(self):
        _, opened = self.advance({}, WED)
        _, paired = self.advance(opened, THU)
        future = THU + timedelta(weeks=157)
        journal, carried = self.advance(paired, future)
        public = ledger.preview(journal, carried)
        self.assertEqual(journal["newObservations"], {})
        self.assertEqual(carried, paired)
        self.assertEqual(public["cases"], [])
        self.assertEqual(public["longTerm"], {"archivedCases": 1, "verifiedOpeningPairs": 1,
                                             "dueForThreeYearReview": 1, "oldestSignalDate": "2026-12-16"})
        saved = ledger.serialize(carried, future.date())
        self.assertEqual(ledger.read(saved), (future.date(), paired))
        self.assertFalse(saved["performanceMeasured"])

    def test_above_ceiling_remains_in_denominator_without_becoming_a_qualifying_open(self):
        _, initial = self.advance({}, WED, price=2500)
        journal, archived = self.advance(initial, THU, takes=False)
        row, = archived.values()
        self.assertEqual(row["status"], "openAtOrBelowCeiling")
        self.assertEqual(ledger.preview(journal, archived)["longTerm"]["verifiedOpeningPairs"], 0)
        self.assertEqual(row["phase"], "firstPricedAboveCeiling")

    def test_no_dropped_cases_from_a_filled_preview_and_merge_is_idempotent(self):
        with patch.object(entry, "MAX_RECORDS", 0):
            first, saved = self.advance({}, WED)
            self.assertEqual(ledger.preview(first, saved)["cases"], [])
            second, resolved = self.advance(saved, THU)
        self.assertEqual(len(resolved), 1)
        self.assertEqual(ledger.merge(resolved, second), resolved)
        [row] = second["cases"]
        for change in ({"name": "rewritten"}, {"openingPriceWon": 2300}, {"openingIsNotAFill": False}):
            with self.assertRaises(ValueError):
                ledger.merge(resolved, second | {"cases": [row | change]})

    def test_ledgers_reject_duplicates_and_bogus_execution(self):
        _, saved = self.advance({}, WED)
        state = ledger.serialize(saved, WED.date())
        for variant in (state | {"cases": state["cases"] * 2}, state | {"executionEnabled": True},
                        state | {"performanceMeasured": True}):
            with self.assertRaises(ValueError):
                ledger.read(variant)
        self.assertEqual(ledger.anniversary(date(2028, 2, 29), 3), date(2031, 3, 1))

    def test_daily_publisher_writes_evidence_beyond_the_public_limit_and_reads_it_back(self):
        publish = import_module("publish-growth-review")
        initial, archived = self.advance({}, WED)
        resolved, expected = self.advance(archived, THU)
        with TemporaryDirectory() as tmp:
            path, feed = Path(tmp) / "ledger.json", Path(tmp) / "feed.json"
            publish.paper.write(path, {"schema": 1, "mode": ledger.MODE, "through": None, "cases": [],
                                      "executionEnabled": False, "performanceMeasured": False})
            with patch.object(sys, "argv", ["publish", "--collect", "--first-entry-ledger", str(path), "--output", str(feed)]), \
                    patch.object(entry, "MAX_RECORDS", 0), patch.object(publish, "collect") as collect:
                for when, journal, before in ((WED, initial, {}), (THU, resolved, archived)):
                    collect.return_value = {"asOf": when.date().isoformat(), "observedAt": when.isoformat(),
                                            "firstEntryEvidence": journal, "executionEnabled": False}
                    publish.main()
                    self.assertEqual(collect.call_args.kwargs["entry_history"], before)
                    self.assertEqual(publish.paper.read(feed)["firstEntryEvidence"]["cases"], [])
            self.assertEqual(ledger.read(publish.paper.read(path)), (THU.date(), expected))

    def test_timing_uses_the_same_durable_ledger_even_if_public_preview_is_empty(self):
        publish = import_module("publish-growth-review")
        initial, archived = self.advance({}, WED, price=2500)
        pairs = timing.update({}, archived.values(), ROSTER, {}, WED)
        timing_state = timing.serialize(pairs, WED.date().isoformat())
        with TemporaryDirectory() as tmp:
            path, feed = Path(tmp) / "ledger.json", Path(tmp) / "feed.json"
            publish.paper.write(path, {"schema": 1, "mode": ledger.MODE, "through": None, "cases": [],
                                      "executionEnabled": False, "performanceMeasured": False})
            with patch.object(sys, "argv", ["publish", "--collect", "--first-entry-ledger", str(path), "--output", str(feed)]), \
                    patch.object(entry, "MAX_RECORDS", 0), patch.object(publish, "collect") as collect:
                collect.return_value = {"asOf": WED.date().isoformat(), "observedAt": WED.isoformat(),
                                        "firstEntryEvidence": initial, "entryTimingComparison": timing_state,
                                        "executionEnabled": False}
                publish.main()
                self.assertEqual(publish.paper.read(path)["entryTimingComparison"], timing_state)
                public = publish.paper.read(feed)["entryTimingComparison"]
                self.assertEqual(public["total"], 1)
                self.assertNotIn("pairs", public)
                next_journal, _ = self.advance(archived, THU, takes=False)
                collect.return_value = {"asOf": THU.date().isoformat(), "observedAt": THU.isoformat(),
                                        "firstEntryEvidence": next_journal, "executionEnabled": False}
                publish.main()
                self.assertEqual(collect.call_args.kwargs["entry_comparisons"], pairs)
                durable = publish.paper.read(path)
                self.assertEqual(durable["through"], THU.date().isoformat())
                self.assertEqual(durable["entryTimingComparison"], timing_state)
                self.assertEqual(durable["entryTimingHealth"]["status"], "carriedForward")
                self.assertEqual(publish.paper.read(feed)["entryTimingComparison"]["asOf"], WED.date().isoformat())
