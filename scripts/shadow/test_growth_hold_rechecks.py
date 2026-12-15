from datetime import date
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock

import growth_hold_rechecks as rechecks
from test_build_growth_paper_evidence import engine


FRIDAY = date(2026, 12, 11)
MONDAY = date(2026, 12, 14)
TUESDAY = date(2026, 12, 15)
CHOICE = {"name": "Candidate", "track": "verified", "rank": 1}
HELD = {"status": "held", "reasonCodes": ["autoDilutionUnresolved"]}
FAILED = {"status": "held", "reasonCodes": ["filingFactsMissing"],
          "holdDiagnostics": {"collectionFailure": [{"code": "filingFetchFailed"}]}}
CODE = "123456"


class HoldRechecksTest(unittest.TestCase):
    def test_unfinished_note_page_is_due_next_weekday_without_opening_a_price(self):
        state = {}
        trigger = {"trigger": "scheduledRecheck", "newReceipts": []}
        first = rechecks.record(state, CODE, CHOICE, HELD, trigger, FRIDAY, attempted=True, reconciled=True,
                                note_continuation=True)
        self.assertEqual(first["nextCheckOn"], MONDAY.isoformat())
        self.assertEqual(first["outcome"], "stillHeld")
        self.assertFalse(rechecks.select(state, {}, FRIDAY, 8)[0])
        self.assertIn(CODE, rechecks.select(state, {}, MONDAY, 8)[0])

    def test_retry_backoff_and_missing_evidence_cannot_resolve_holds(self):
        state = {}
        rechecks.record(state, CODE, CHOICE, HELD, None, FRIDAY, attempted=True, reconciled=True)
        self.assertEqual(state[CODE]["nextCheckOn"], "2026-12-25")
        trigger = {"trigger": "newFiling", "newReceipts": ["20261211000001"]}
        attempt = rechecks.record(state, CODE, CHOICE, FAILED, trigger, MONDAY, attempted=True, reconciled=False)
        self.assertEqual(attempt["outcome"], "collectionFailed")
        self.assertEqual(attempt["resolvedReasons"], [])
        self.assertIn("autoDilutionUnresolved", state[CODE]["reasons"])
        self.assertEqual(attempt["nextCheckOn"], TUESDAY.isoformat())
        chosen, _ = rechecks.select(state, {CODE: trigger["newReceipts"]}, TUESDAY, 8)
        self.assertEqual(chosen[CODE]["trigger"], "collectionRetry")
        again = rechecks.record(state, CODE, CHOICE, FAILED, chosen[CODE], TUESDAY, attempted=True, reconciled=False)
        self.assertEqual(again["nextCheckOn"], "2026-12-17")
        self.assertEqual(rechecks.select(state, {}, date(2026, 12, 16), 8), ({}, 0))

    def test_select_caps_rechecks_and_prioritizes_new_filings(self):
        state = {f"{i:06d}": {"pinned": i < 5, "lastChecked": FRIDAY.isoformat(),
                              "nextCheckOn": MONDAY.isoformat(), "failures": 0} for i in range(10)}
        chosen, waiting = rechecks.select(state, {"000009": ["20261211000001"]}, MONDAY, 8)
        self.assertEqual(len(chosen), 4)
        self.assertEqual(waiting, 6)
        self.assertEqual(next(iter(chosen)), "000009")
        self.assertEqual(sum(state[c]["pinned"] for c in chosen), 2)

    def test_bootstraps_old_feed_and_keeps_a_dropped_candidate_only_temporarily(self):
        prior = {"asOf": FRIDAY.isoformat(), "companies": {CODE: HELD | {"name": "Candidate", "discovery": CHOICE}}}
        state = rechecks.load(prior, {}, {}, MONDAY, engine)
        self.assertIn(CODE, state)
        later = {"asOf": MONDAY.isoformat(), "holdRechecks": {"queue": state}}
        self.assertNotIn(CODE, rechecks.load(later, {}, {}, date(2027, 2, 1), engine))
        self.assertIn(CODE, rechecks.load(later, {}, {CODE: CHOICE}, date(2027, 2, 1), engine))

    def test_index_validates_receipt_and_does_not_treat_unavailable_as_no_news(self):
        corp = "01234567"
        receipt = {"rcept_no": "20261214000001", "rcept_dt": "20261214",
                   "report_nm": "분기보고서", "corp_code": corp}
        page = {"status": "000", "page_no": 1, "total_page": 1, "total_count": 1, "list": [receipt]}
        fetcher = Mock(return_value=json.dumps(page))
        api = SimpleNamespace(fetch=fetcher, DART="https://example.test", parallel=lambda f, codes, workers: map(f, codes))
        state = {CODE: {"lastEvidenceOn": FRIDAY.isoformat()}}
        for payload, expected in ((page, [receipt["rcept_no"]]), (page | {"total_page": 2}, None),
                                  (page | {"list": [receipt | {"corp_code": "99999999"}]}, None),
                                  ({"status": "013"}, [])):
            fetcher.return_value = json.dumps(payload)
            self.assertEqual(rechecks.notices(state, {CODE: corp}, TUESDAY, engine.filings, api, "test")[CODE], expected)
            self.assertEqual(fetcher.call_args.args[1]["end_de"], "20261214")
            self.assertEqual(fetcher.call_args.args[1]["bgn_de"], "20261211")
        fetcher.side_effect = RuntimeError("network down")
        self.assertEqual(rechecks.notices(state, {CODE: corp}, TUESDAY, engine.filings, api, "test"), {CODE: None})

    def test_new_filing_can_advance_an_existing_recheck_but_not_open_a_price(self):
        state = {}
        rechecks.record(state, CODE, CHOICE, HELD, None, FRIDAY, attempted=True, reconciled=True)
        self.assertEqual(rechecks.select(state, {}, MONDAY, 8), ({}, 0))
        notices = {CODE: ["20261211000001"]}
        due, _ = rechecks.select(state, notices, MONDAY, 8)
        result = rechecks.record(state, CODE, CHOICE, HELD, due[CODE], MONDAY, attempted=True, reconciled=True)
        self.assertEqual(result["outcome"], "stillHeld")
        self.assertEqual(rechecks.select(state, notices, TUESDAY, 8), ({}, 0))
        priced = HELD | {"status": "calculated", "reasonCodes": ["regularPriceWithinCeiling"]}
        attempt = rechecks.record(state, CODE, CHOICE, priced, due[CODE], TUESDAY, attempted=True, reconciled=True)
        self.assertNotIn(CODE, state)
        self.assertEqual(attempt["resolvedReasons"], ["autoDilutionUnresolved"])
