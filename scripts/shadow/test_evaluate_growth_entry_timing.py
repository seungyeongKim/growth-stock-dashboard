from datetime import date, datetime, time
from fractions import Fraction
import unittest

import evaluate_growth_entry_timing as research
import growth_entry_timing as timing
import growth_first_entry as entry
import growth_first_entry_ledger as ledger
from test_growth_entry_timing import CALENDAR
from test_growth_first_entry import BOARD, CODE, FRI, THU, WED, mark, review


SOURCE = "https://kind.krx.co.kr/fixture"
COMMON = date(2029, 12, 17)
OFFICIAL = CALENDAR | {
    str(year): {"source": timing.krx.SOURCE, "market": "KRX", "checkedAt": f"{year}-11-30T19:00:00+09:00",
                "closures": [f"{year}-01-01", f"{year}-05-01", f"{year}-09-24", f"{year}-12-31"]}
    for year in (2027, 2029)}
OFFICIAL["2027"]["checkedAt"] = "2026-12-18T03:00:00+09:00"


class CommonDateComparison(unittest.TestCase):
    def example(self, waiting="entered"):
        signal = entry.freeze(CODE, review(2500), BOARD, mark(WED, closing=2500), WED, WED)
        row = timing.anchor(signal) | {"openings": {}}
        expiry = row["waitThrough"]
        for stamp in timing.dates(THU.date(), FRI.date() if waiting == "entered" else date.fromisoformat(expiry)):
            day = date.fromisoformat(stamp)
            if timing.krx.state(day, OFFICIAL) != "scheduled" or (waiting == "unverified" and stamp == "2027-01-04"):
                continue
            opening = 2300 if waiting == "entered" and day == FRI.date() else 3000
            observed = datetime.combine(day, time(21), entry.regular.KST)
            row["openings"][stamp] = timing.observe(row, mark(observed, opening=opening), observed)
        archive = ledger.serialize({(signal["caseId"], signal["phase"]): signal}, date.fromisoformat(expiry))
        book = archive | {"entryTimingComparison": timing.serialize({row["caseId"]: row}, expiry,
                                                                    {k: OFFICIAL[k] for k in ("2026", "2027")})}
        return book, row

    def proof(self, row, *, close_session=COMMON, events=(), close_shares=20_000, calendar=None):
        return {"schema": 1, "mode": research.MODE, "asOf": close_session.isoformat(), "executionEnabled": False,
                "marketCalendar": calendar or OFFICIAL, "cases": {row["caseId"]: {
                    "closingQuote": mark(datetime.combine(close_session, time(21), entry.regular.KST),
                                         closing=4000, shares=close_shares),
                    "corporateActions": {"code": CODE, "status": "verifiedComplete",
                                         "from": "2026-12-17", "through": close_session.isoformat(),
                                         "sources": [SOURCE], "events": list(events)}}}}

    def test_complete_wait_without_entry_counts_as_cash_even_when_stock_rises(self):
        book, row = self.example("cash")
        result = research.report(book, COMMON, self.proof(row))
        outcome, = result["cases"]
        self.assertEqual(outcome["status"], "measuredResearchOnly")
        self.assertEqual(outcome["waitingEndPosition"], "cash")
        self.assertEqual(outcome["waitingEndWon"], research.START_WON)
        self.assertEqual(outcome["waitingReturnBps"], 0)
        self.assertGreater(outcome["immediateReturnBps"], 0)
        self.assertEqual(result["caseCoverage"]["measuredWithoutWaitingEntry"], 1)

    def test_cost_cash_dividend_ex_date_and_split_apply_consistently(self):
        book, row = self.example()
        events = [
            {"type": "cashDividend", "session": "2026-12-18", "paidOn": "2027-01-05",
             "grossWonPerShare": 100, "source": SOURCE},
            {"type": "split", "session": "2028-04-10", "oldShares": 1, "newShares": 2, "source": SOURCE},
            {"type": "cashDividend", "session": "2029-12-14", "paidOn": "2030-01-10",
             "grossWonPerShare": 100, "source": SOURCE},
        ]
        result, = research.report(book, COMMON, self.proof(row, events=events, close_shares=40_000))["cases"]
        shares = Fraction(research.START_WON * 10_000, 3000 * 10_025)
        self.assertEqual(result["immediateDividendsWonBeforeTax"], round(shares * 100))
        self.assertEqual(result["waitingDividendsWonBeforeTax"], 0)
        self.assertEqual(result["immediateEndWon"], round(shares * (100 + 2 * 4000 * Fraction(9975, 10000))))
        self.assertEqual(result["commonSession"], "2029-12-17")

    def test_unverified_wait_is_not_converted_to_cash(self):
        book, row = self.example("unverified")
        result = research.report(book, COMMON, self.proof(row))
        self.assertEqual(result["caseCoverage"]["matured"], 1)
        self.assertEqual(result["caseCoverage"]["measured"], 0)
        self.assertEqual(result["cases"][0]["status"], "waitingPathUnverified")
        self.assertNotIn("waitingEndWon", result["cases"][0])

    def test_no_substitution_for_common_session_or_missing_corporate_evidence(self):
        book, row = self.example()
        late = date(2029, 12, 18)
        self.assertEqual(research.report(book, late, self.proof(row, close_session=late))["cases"][0]["status"],
                         "commonCloseUnverified")
        proof = self.proof(row)
        proof["cases"][row["caseId"]]["corporateActions"]["status"] = "unverified"
        self.assertEqual(research.report(book, COMMON, proof)["cases"][0]["status"], "corporateActionsUnverified")
        proof = self.proof(row, close_shares=20_001)
        self.assertEqual(research.report(book, COMMON, proof)["cases"][0]["status"], "shareBasisUnreconciled")
        proof = self.proof(row, events=[{"type": "delisted", "session": "2029-11-15", "source": SOURCE}])
        proof["cases"][row["caseId"]].pop("closingQuote")
        self.assertEqual(research.report(book, COMMON, proof)["cases"][0]["status"], "unsupportedCorporateAction")

    def test_maturity_does_not_fake_performance_or_uses_future_proof(self):
        book, row = self.example()
        prior = date(2029, 12, 15)
        result = research.report(book, prior)
        self.assertEqual(result["cases"][0]["status"], "awaitingCommonHorizon")
        self.assertEqual(result["caseCoverage"]["measured"], 0)
        with self.assertRaisesRegex(ValueError, "future"):
            research.report(book, prior, self.proof(row))


if __name__ == "__main__":
    unittest.main()
