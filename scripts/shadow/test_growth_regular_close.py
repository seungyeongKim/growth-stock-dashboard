import datetime as dt
import unittest

import growth_regular_close as close


OBSERVED = dt.datetime(2026,12,10,17,50,tzinfo=close.KST)
CODE = "214450"
ROW = {"code":CODE,"market":"KOSDAQ","marketQuote":{"status":"notVerifiedClose","session":"OPEN",
        "at":"2026-12-10T17:20:00+09:00","tradability":"tradable","priceWon":250500}}


def providers(d=252000,y=252000,venue="KOE",stamp=None):
    day = stamp or int(dt.datetime(2026,12,10,15,30,17,tzinfo=close.KST).timestamp())
    primary = {"data":[{"symbolCode":"A"+CODE,"exchangeCountry":"KOREA","date":"2026-12-10 00:00:00",
                "openingPrice":252000,"highPrice":255000,"lowPrice":248000,"tradePrice":d,
                "accTradeVolume":100513,"listedSharesCount":10389648}]}
    secondary = {"chart":{"error":None,"result":[{"meta":{"symbol":CODE+".KQ","currency":"KRW",
        "instrumentType":"EQUITY","exchangeName":venue,"exchangeTimezoneName":"Asia/Seoul","dataGranularity":"1d",
        "regularMarketTime":day,"regularMarketPrice":y},"timestamp":[day],
        "indicators":{"quote":[{"open":[252000],"high":[255000],"low":[248000],"close":[y],"volume":[100592]}]}}]}}
    return lambda url,*args: primary if "finance.daum.net" in url else secondary


class RegularQuotes(unittest.TestCase):
    def test_historical_bar_uses_its_own_date_not_todays_market_metadata(self):
        getter = providers()
        def dated(url,*args):
            data = getter(url,*args)
            if "finance.daum.net" not in url:
                meta = data["chart"]["result"][0]["meta"]
                meta["regularMarketTime"] += 24 * 60 * 60
                meta["regularMarketPrice"] = 1
            return data
        historical = close.inspect_historical({"code": CODE, "market": "KOSDAQ"}, OBSERVED, dated)
        self.assertTrue(close.valid_historical(historical, CODE, "KOSDAQ", OBSERVED))
        self.assertFalse(close.valid(historical, CODE, "KOSDAQ", OBSERVED))
        self.assertEqual(historical["tradability"], "historicalOnly")
        self.assertEqual(close.inspect(ROW, OBSERVED, dated)["status"], "yahooRegularCloseTimeUnverified")

    def test_historical_bar_rejects_wrong_date_and_disagreeing_close(self):
        row = {"code": CODE, "market": "KOSDAQ"}
        old = int((OBSERVED-dt.timedelta(days=1)).timestamp())
        self.assertEqual(close.inspect_historical(row, OBSERVED, providers(stamp=old))["status"],
                         "yahooRegularDayNotUnique")
        self.assertEqual(close.inspect_historical(row, OBSERVED, providers(y=250500))["status"],
                         "regularDailyPricesDisagree")

    def test_same_day_regular_witnesses_override_different_aggregate_print_only(self):
        mark = close.inspect(ROW,OBSERVED,providers())
        self.assertEqual(mark["priceWon"],252000)
        self.assertEqual(mark["status"],"closeObserved")
        self.assertTrue(close.valid(mark,CODE,"KOSDAQ",OBSERVED))
        tampered = mark | {"priceWon":250500}
        self.assertFalse(close.valid(tampered,CODE,"KOSDAQ",OBSERVED))

    def test_venue_dates_and_disagreement_fail_closed(self):
        self.assertEqual(close.inspect(ROW,OBSERVED,providers(y=250500))["status"],"regularDailyPricesDisagree")
        self.assertEqual(close.inspect(ROW,OBSERVED,providers(venue="KSC"))["status"],"yahooRegularSeriesIdentityMismatch")
        old = int((OBSERVED-dt.timedelta(days=1)).timestamp())
        self.assertEqual(close.inspect(ROW,OBSERVED,providers(stamp=old))["status"],"yahooRegularCloseTimeUnverified")
        paused = ROW | {"marketQuote":{"tradability":"halt"}}
        self.assertEqual(close.inspect(paused,OBSERVED,providers())["status"],"currentTradabilityUnverified")

    def test_bounded_recheck_preserves_disputed_evidence_and_requires_full_second_witness(self):
        initial = close.inspect(ROW, OBSERVED, providers(y=250500))
        agreed = close.inspect(ROW, OBSERVED, providers())
        calls = []
        def lookup(code):
            calls.append(code)
            return code, agreed if code == CODE else initial
        def parallel(fn, codes, workers):
            return [fn(code) for code in codes]
        marks = {CODE: initial, **{f"9{i:05d}": initial for i in range(6)}, "000001": agreed}
        rechecked, tried = close.recheck_marks(marks, lookup, parallel)
        self.assertEqual(len(calls), close.RECHECK_LIMIT)
        self.assertIn(CODE, tried)
        self.assertNotIn("000001", tried)
        self.assertTrue(close.valid(rechecked[CODE], CODE, "KOSDAQ", OBSERVED))
        self.assertEqual(rechecked["900000"], initial)
        self.assertEqual(rechecked["900005"], initial)
        report = close.diagnostic(initial, rechecked[CODE], True, True)
        self.assertEqual(report["initial"]["daumOHLC"][-1], 252000)
        self.assertEqual(report["initial"]["yahooOHLC"][-1], 250500)
        self.assertEqual(report["final"]["status"], "closeObserved")
        self.assertFalse(report["usedForValuation"])
        self.assertFalse(close.valid(rechecked["900000"], "900000", "KOSDAQ", OBSERVED))

    def test_unselected_aggregate_price_never_enters_paper_close(self):
        payload = {"observedAt":OBSERVED.isoformat(),"blockers":["noVerifiedSameDayClose"],
                   "rows":[ROW, ROW | {"code":"000660","market":"KOSPI"}]}
        checked = close.verify_queue(payload,[CODE], lambda r,t:close.inspect(r,t,providers()))
        self.assertEqual(checked["paperRegularClose"]["verified"],1)
        self.assertEqual(checked["blockers"],[])
        self.assertEqual(checked["rows"][1]["marketQuote"]["status"],"regularCloseOutsideBoundedQueue")
        self.assertEqual(checked["rows"][0]["aggregateMarketQuote"]["priceWon"],250500)

    def test_repeat_dates_or_tampered_mark_are_not_accepted(self):
        getter = providers()
        def repeated(url,*args):
            data = getter(url,*args)
            data["data"].append(data["data"][0])
            return data
        self.assertEqual(close.inspect(ROW,OBSERVED,repeated)["status"],"daumRegularDayNotUnique")
        payload = {"observedAt":OBSERVED.isoformat(),"blockers":[],"rows":[ROW]}
        fake = close.inspect(ROW,OBSERVED,providers()) | {"priceWon":250500}
        self.assertEqual(close.verify_queue(payload,[CODE],lambda *a:fake)["blockers"],["noCrossCheckedRegularClose"])
