from copy import deepcopy
from datetime import date
import importlib
import unittest


paper = importlib.import_module("run-growth-paper")
POLICY = paper.read(paper.ROOT / "growth-paper-policy.json")
CODE = "123456"
RECEIPT = "20261113000123"
ANNUAL = "20260323000123"


def record(day, price=8000, receipt=RECEIPT, status="closeObserved", track="verified", code=CODE):
    bar = [price, price, price, price]
    return {"code": code, "track": track, "market":"KOSDAQ", "financialStatus": "financialPass", "excluded": None,
            "metrics": {"scope": "OFS", "annualReceipt": ANNUAL, "recentReceipt": receipt},
            "marketQuote": {"status": status, "priceWon": price, "at": day+"T15:30:00+09:00",
                            "volume": 1000, "tradability": "tradable", "session": "CLOSE",
                            "basis": paper.regular.BASIS, "listedSharesAtClose": 10000,
                            "witnesses": {"daum": {"url":f"https://finance.daum.net/quotes/A{code}","ohlc":bar,"volume":1000},
                                          "yahoo": {"url":f"https://finance.yahoo.com/quote/{code}.KQ/history/","ohlc":bar,"volume":1001}}}}


def capture(day, *rows, complete=True, new_period=False):
    observed = paper.local(day+"T20:23:00+09:00")
    rows = list(rows)
    verified = sum(paper.regular.valid(r["marketQuote"],r["code"],r["market"],observed) for r in rows)
    if complete and not verified:
        rows.append(record(day,track=None,code="999999"))
        verified += 1
    payload = {"asOf": day, "observedAt": day+"T20:23:00+09:00", "mode": "researchOnly",
               "status": "baselineInputsRecorded" if complete else "captureIncomplete",
               "listingStatus": "kindObserved", "dartStatus": "fullRosterRequested",
               "period": {"annual": 2025, "interim": [2026, "11014" if new_period else "11012"]},
               "paperRegularClose": {"basis":paper.regular.BASIS,"verified":verified,"requested":[r["code"] for r in rows]},
               "blockers": [] if complete else ["wholeRosterFinancialInputsIncomplete"], "rows": rows}
    return paper.shadow.sealed(payload, {"version": "fixture"})


def evidence(**changes):
    value = {"verifiedAt": "2026-11-30T18:00:00+09:00", "scope": "OFS", "annualReceipt": ANNUAL,
             "recentReceipt": RECEIPT, "periodEnd": "2026-06-30",
             "sources": ["https://kind.krx.co.kr/external/a", "https://dart.fss.or.kr/b"],
             "scopeComparable": True, "earningsNormalized": True, "cashReconciled": True, "capitalChecked": True,
             "dilutedShares": 9_000_000, "entryCeilingWon": 10000, "upperValueWon": 14500,
             "postInvestmentCashWon": 3_000_000, "thesis": "intact", "finding": "synthetic test evidence"}
    return value | changes


def tick(day, previous=None, price=8000, fact=None, complete=True, new_period=False, **row):
    source = capture(day, record(day, price, **row), complete=complete, new_period=new_period)
    registry = {"schema": 1, "issuers": {CODE: fact} if fact is not None else {}}
    return paper.run(source, registry, POLICY, previous)


class PaperLifecycle(unittest.TestCase):
    def test_entry_add_exit_across_future_days(self):
        original = evidence()
        s0 = tick("2026-12-01", fact=original)
        self.assertEqual(s0["report"]["nextIntent"]["action"], "entry")
        self.assertIsNone(s0["book"]["position"])
        s1 = tick("2026-12-02", s0, price=8200, fact=original)
        self.assertEqual(s1["book"]["fills"][0]["priceWon"], 8200)
        self.assertEqual(s1["book"]["fills"][0]["day"], "2026-12-02")
        self.assertEqual(s1["report"]["decision"], "hold")
        s2 = tick("2026-12-03", s1, price=6000, fact=original)
        self.assertIsNone(s2["report"]["nextIntent"])
        new = "20261203000123"
        revision = evidence(recentReceipt=new, verifiedAt="2026-12-03T20:00:00+09:00", periodEnd="2026-09-30")
        correction_only = tick("2026-12-04", s2, price=6500, receipt=new, fact=revision | {"periodEnd": "2026-06-30"})
        self.assertEqual(correction_only["report"]["decision"], "hold")
        s3 = tick("2026-12-04", s2, price=6500, receipt=new, fact=revision, new_period=True)
        self.assertEqual(s3["report"]["decision"], "newReportSupportsAdd")
        s4 = tick("2026-12-07", s3, price=7000, receipt=new, fact=revision, new_period=True)
        self.assertTrue(s4["book"]["position"]["added"])
        broken = revision | {"thesis": "broken", "finding": "synthetic lost customer"}
        s5 = tick("2026-12-08", s4, price=6000, receipt=new, fact=broken, new_period=True)
        self.assertEqual(s5["report"]["nextIntent"]["action"], "exit")
        self.assertIsNotNone(s5["book"]["position"])
        s6 = tick("2026-12-09", s5, price=5900, receipt=new, fact=broken, new_period=True)
        self.assertIsNone(s6["book"]["position"])
        self.assertEqual([r["action"] for r in s6["book"]["fills"]], ["entry", "add", "exit"])
        self.assertFalse(s6["report"]["realOrders"])

    def test_trim_only_once_and_keeps_remaining_holdings(self):
        original = evidence()
        first = tick("2026-12-01", fact=original)
        held = tick("2026-12-02", first, fact=original)
        top = tick("2026-12-03", held, 14900, original)
        self.assertEqual(top["report"]["nextIntent"]["action"], "trim")
        balance = tick("2026-12-04", top, 14600, original)
        self.assertTrue(balance["book"]["position"]["trimmed"])
        self.assertLess(balance["book"]["position"]["shares"], held["book"]["position"]["shares"])
        self.assertIsNone(balance["report"]["nextIntent"])

    def test_bad_price_or_changed_evidence_invalidates_pending(self):
        fact = evidence()
        first = tick("2026-12-01", fact=fact)
        high = tick("2026-12-02", first, 10500, fact)
        self.assertEqual(high["report"]["expiredOrFilledPreviousIntent"]["reason"], "buyConditionsChangedOrLimitMissed")
        revised = tick("2026-12-02", first, 7000, fact | {"finding": "updated"})
        self.assertEqual(revised["report"]["expiredOrFilledPreviousIntent"]["reason"], "evidenceChangedBeforeFill")
        disrupted = tick("2026-12-02", first, 7000, fact, complete=False)
        self.assertEqual(disrupted["report"]["expiredOrFilledPreviousIntent"]["reason"], "captureIncomplete")
        self.assertIsNone(disrupted["report"]["nextIntent"])
        gap = tick("2026-12-10", first, 7000, fact)
        self.assertEqual(gap["report"]["expiredOrFilledPreviousIntent"]["reason"], "intentExpiredAfterGap")
        for state in (high, revised, disrupted, gap):
            self.assertEqual(state["book"]["fills"], [])

    def test_data_issues_and_break_in_comparability_are_not_entries(self):
        states = (
            (None, "evidenceMissing"),
            (evidence(scope="CFS"), "receiptOrScopeMismatch"),
            (evidence(verifiedAt="2026-12-02T20:00:00+09:00"), "staleOrFutureEvidence"),
            (evidence(sources=["https://kind.krx.co.kr.evil.test/stub", "https://dart.fss.or.kr/a"]), "insufficientOriginalSources"),
            (evidence(capitalChecked=False), "evidenceIncomplete"),
        )
        for fact, reason in states:
            state = tick("2026-12-01", fact=fact)
            self.assertEqual(state["report"]["assessments"][CODE]["reasons"], [reason])
            self.assertIsNone(state["report"]["nextIntent"])
        s = tick("2026-12-01", fact=evidence(postInvestmentCashWon=-100))
        self.assertEqual(s["report"]["assessments"][CODE]["state"], "watchThesisOrCash")

    def test_held_company_is_not_liquidated_on_missing_data(self):
        s = tick("2026-12-01", fact=evidence())
        held = tick("2026-12-02", s, fact=evidence())
        missing = tick("2026-12-03", held, fact=None, status="quoteMissing", track=None)
        self.assertEqual(missing["report"]["decision"], "holdingNeedsVerifiedData")
        self.assertIsNone(missing["report"]["nextIntent"])
        self.assertEqual(held["book"]["position"], missing["book"]["position"])

    def test_full_market_not_fixed_list_and_single_slot(self):
        today = "2026-12-01"
        rows = [record(today, track="salesWatch", code=f"{n:06d}") for n in range(30)]
        rows += [record(today, 9000, code=CODE), record(today, 8500, code="0009K0")]
        catalog = {"schema": 1, "issuers": {CODE: evidence(), "0009K0": evidence()}}
        result = paper.run(capture(today, *rows), catalog, POLICY)
        self.assertEqual(result["report"]["universeSize"], 32)
        self.assertEqual(result["report"]["nextIntent"]["code"], "0009K0")
        self.assertFalse(result["report"]["realOrders"])

    def test_reprocessing_same_day_is_idempotent_and_tampering_fails(self):
        s = tick("2026-12-01", fact=evidence())
        self.assertEqual(s, tick("2026-12-01", s, fact=evidence()))
        with self.assertRaisesRegex(ValueError, "same-day"):
            tick("2026-12-01", s, price=7000, fact=evidence())
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            tick("2026-11-30", s, fact=evidence())
        corrupt = deepcopy(s)
        corrupt["book"]["cashWon"] += 1
        with self.assertRaisesRegex(ValueError, "state hash"):
            tick("2026-12-02", corrupt, fact=evidence())
        with self.assertRaisesRegex(ValueError, "state hash"):
            tick("2026-12-02", {}, fact=evidence())
        bad = capture("2026-12-01", record("2026-12-01"))
        bad["payload"]["rows"][0]["marketQuote"]["priceWon"] = 1
        with self.assertRaisesRegex(ValueError, "capture hash"):
            paper.run(bad, {"schema": 1, "issuers": {}}, POLICY)

    def test_old_quote_and_policy_change_fail_closed(self):
        today = "2026-12-01"
        row = record(today)
        row["marketQuote"]["at"] = "2026-11-30T15:30:00+09:00"
        current = paper.run(capture(today, row), {"schema": 1, "issuers": {CODE: evidence()}}, POLICY)
        self.assertEqual(current["report"]["assessments"][CODE]["reasons"], ["noSameDayTradableClose"])
        later = date(2026, 12, 2).isoformat()
        with self.assertRaisesRegex(ValueError, "policy changed"):
            paper.run(capture(later, record(later)), {"schema": 1, "issuers": {}},
                      POLICY | {"version": "new"}, current)

    def test_aggregate_close_with_no_independent_witnesses_is_not_a_trade_price(self):
        today = "2026-12-01"
        row = record(today)
        row["marketQuote"] = paper.shadow.mark(
            {"localTradedAt": today+"T15:30:00+09:00", "marketStatus": "CLOSE", "closePriceRaw": "8,000",
             "accumulatedTradingVolumeRaw": "1,000", "tradableStatus": "tradable"},
            paper.local(today+"T20:23:00+09:00"))
        result = paper.run(capture(today, row), {"schema": 1, "issuers": {CODE: evidence()}}, POLICY)
        self.assertIsNone(result["report"]["assessments"][CODE]["closeWon"])
        self.assertIsNone(result["report"]["nextIntent"])
