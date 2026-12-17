from datetime import datetime, timedelta
import unittest
from unittest.mock import Mock

import growth_first_entry as entry
import growth_regular_close as regular


CODE = "005690"
BOARD = "KOSPI"
WED = datetime.fromisoformat("2026-12-16T21:42:00+09:00")
THU = WED + timedelta(days=1)
FRI = WED + timedelta(days=2)
ROSTER = {CODE: {"code": CODE, "market": BOARD}}


def review(close):
    return {"name": "Sample", "status": "calculated", "closeWon": close, "reviewCeilingWon": 2400,
            "rawReviewCeilingWon": 2420, "valuationBaseWon": 1_000_000_000, "dilutedShares": 20_000,
            "assumptions": {"valueYears": 3, "assumedFeeBpsPerSide": 25},
            "sources": ["https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261112000058"],
            "reasonCodes": ["regularPriceAboveCeiling" if close > 2400 else "regularPriceWithinCeiling"]}


def mark(observed, *, opening=2500, closing=2300, shares=20_000):
    bar = [opening, max(opening, closing), min(opening, closing), closing]
    return {"basis": regular.HISTORICAL_BASIS, "status": "closeObserved", "priceWon": closing,
            "listedSharesAtClose": shares, "at": observed.replace(hour=9, minute=0).isoformat(),
            "witnesses": {"daum": {"url": "https://finance.daum.net/quotes/A" + CODE, "ohlc": bar, "volume": 4200},
                          "yahoo": {"url": f"https://finance.yahoo.com/quote/{CODE}.KS/history/", "ohlc": bar.copy(), "volume": 4200}}}


class FirstEntryEvidence(unittest.TestCase):
    def test_two_phases_freeze_without_overwriting_and_only_count_a_verified_open(self):
        etf = Mock(return_value={"code": "069500", "openWon": 40000})
        getter = Mock(side_effect=AssertionError("both stock bars already verified"))
        one = entry.update(None, {CODE: review(2500)}, ROSTER, {CODE: mark(WED, closing=2500)}, WED, WED,
                           get_stock=getter, get_etf=etf)
        self.assertEqual(one["newObservations"], {"firstPricedAboveCeiling": 1})
        before, = one["cases"]
        self.assertEqual(before["status"], "waitingForRegularOpen")
        two = entry.update({"firstEntryEvidence": one}, {CODE: review(2300)}, ROSTER, {CODE: mark(THU)}, THU, THU,
                           get_stock=getter, get_etf=etf)
        first = next(r for r in two["cases"] if r["phase"] == "firstPricedAboveCeiling")
        hit = next(r for r in two["cases"] if r["phase"] == "firstWithinCeiling")
        self.assertEqual(first["status"], "openAboveCeiling")
        self.assertEqual(first["openingPriceWon"], 2500)
        self.assertEqual(first["benchmarkStatus"], "openingRecorded")
        self.assertTrue(first["openingIsNotAFill"])
        self.assertEqual(before["status"], "waitingForRegularOpen")
        self.assertEqual(first["caseId"], hit["caseId"])
        three = entry.update({"firstEntryEvidence": two}, {CODE: review(2200)}, ROSTER,
                             {CODE: mark(FRI, opening=2300, closing=2200)}, FRI, FRI, get_stock=getter, get_etf=etf)
        self.assertEqual(len(three["cases"]), 2)
        self.assertEqual(three["newObservations"], {"openAtOrBelowCeiling": 1})
        self.assertFalse(three["executionEnabled"])
        self.assertFalse(three["performanceMeasured"])
        getter.assert_not_called()

    def test_no_signal_from_backfill_and_a_gap_is_not_replaced_with_later_prices(self):
        blocked = entry.update(None, {CODE: review(2300)}, ROSTER, {CODE: mark(WED)}, WED, THU)
        self.assertEqual(blocked["cases"], [])
        one = entry.update(None, {CODE: review(2300)}, ROSTER, {CODE: mark(WED)}, WED, WED)
        probes = Mock(side_effect=AssertionError("do not substitute later quotes"))
        two = entry.update({"firstEntryEvidence": one}, {}, ROSTER, {}, FRI, FRI, get_stock=probes, get_etf=probes)
        self.assertEqual(two["cases"][0]["status"], "sessionGapNotVerified")
        self.assertNotIn("openingPriceWon", two["cases"][0])
        probes.assert_not_called()

    def test_share_change_and_mismatched_source_prices_never_supply_a_price_mark(self):
        one = entry.update(None, {CODE: review(2300)}, ROSTER, {CODE: mark(WED)}, WED, WED)
        bad = mark(THU, shares=20_001)
        record, = one["cases"]
        self.assertEqual(entry.observe_open(record, bad, THU)["status"], "shareBasisChanged")
        good = mark(THU)
        good["witnesses"]["daum"]["ohlc"][0] -= 1
        self.assertEqual(entry.observe_open(record, good, THU)["status"], "nextRegularOpenUnverified")

    def test_etf_accepts_only_matching_unadjusted_daily_prices(self):
        t = int(THU.replace(hour=9, minute=0).timestamp())
        meta = {"symbol": "069500.KS", "currency": "KRW", "instrumentType": "ETF", "exchangeName": "KSC",
                "exchangeTimezoneName": "Asia/Seoul", "dataGranularity": "1d"}
        data = {"chart": {"error": None, "result": [{"meta": meta, "timestamp": [t], "indicators": {"quote": [
            {"open": [40000], "high": [40500], "low": [39950], "close": [40200], "volume": [4500]}]}}]}}
        naver = [{"localTradedAt": THU.date().isoformat(), "openPrice": "40,000", "highPrice": "40,500",
                  "lowPrice": "39,950", "closePrice": "40,200", "accumulatedTradingVolume": 4500}]
        self.assertEqual(entry.etf_open(BOARD, THU, Mock(side_effect=[naver, data]))["openWon"], 40000)
        naver[0]["openPrice"] = "39,980"
        with self.assertRaisesRegex(ValueError, "differ"):
            entry.etf_open(BOARD, THU, Mock(side_effect=[naver, data]))
