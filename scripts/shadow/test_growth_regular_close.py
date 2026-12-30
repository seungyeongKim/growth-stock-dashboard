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
    def test_source_outage_identifies_http_without_logging_private_response(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        def down(url,*args):
            raise HTTPError(url,503,"sensitive-error-body",{},None)
        with patch("builtins.print") as emit:
            missing=close.inspect(ROW,OBSERVED,down)
        self.assertEqual(missing["status"],"daumDailySourceUnavailable")
        self.assertEqual(missing["sourceError"]["httpStatus"],503)
        self.assertNotIn("sensitive-error-body",str(emit.call_args))
        self.assertNotIn("https:",str(emit.call_args))
        proof=close.diagnostic(missing,missing,True,False)
        self.assertFalse(proof["verified"])
        self.assertEqual(proof["initial"]["sourceError"]["httpStatus"],503)

    def test_larger_daum_window_requires_the_same_full_pair(self):
        from unittest.mock import patch
        for yahoo, expected in [(252000,"closeObserved"),(250500,"regularDailyPricesDisagree")]:
            fetch=providers(y=yahoo)
            with patch.object(close,"get_json",side_effect=fetch) as reader:
                mark=close.inspect(ROW,OBSERVED,close.expanded_primary_window)
                self.assertIn("&perPage=14",reader.call_args_list[0].args[0])
                self.assertIn("query",reader.call_args_list[1].args[0])
                self.assertEqual(mark["status"],expected)
                self.assertEqual(close.valid(mark,CODE,ROW["market"],OBSERVED),yahoo==252000)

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

    def test_partial_chart_uses_other_host_and_logs_only_selected_field_types(self):
        from unittest.mock import patch
        import json
        urls=[]
        def read(url,*args):
            urls.append(url)
            data=providers()(url,*args)
            if url.startswith(close.YAHOO[0]):
                result=data["chart"]["result"][0]
                bar=result["indicators"]["quote"][0]
                for k, val in zip(("open","high","low","close","volume"),(None,0,-1,"token-not-for-logs",0.5)):
                    bar[k]=[val]
            return data
        with patch("builtins.print") as logged:
            actual=close.inspect_historical(ROW,OBSERVED,read)
        self.assertTrue(close.valid_historical(actual,CODE,"KOSDAQ",OBSERVED))
        self.assertEqual(len(urls),4)
        self.assertTrue(urls[3].startswith(close.YAHOO[1]))
        docs=[json.loads(x.args[0]) for x in logged.call_args_list]
        self.assertEqual(docs[0]["invalidValues"],dict(open="null",high="zero",low="negative",close="wrongType",volume="fractional"))
        self.assertNotIn("token-not-for-logs",str(docs))
        self.assertEqual(docs[0]["selectedAtKST"][:10],OBSERVED.date().isoformat())
        self.assertEqual(docs[1]["rangeDays"],7)
        self.assertTrue(docs[1]["pairVerified"])

    def test_unauthorized_response_has_no_error_body_in_log(self):
        from unittest.mock import patch
        import json
        def read(url,*args):
            if any(url.startswith(host) for host in close.YAHOO):
                raise close.HTTPError(url,403,"private-error",{},None)
            return providers()(url,*args)
        with patch("builtins.print") as logged:
            actual=close.inspect_historical(ROW,OBSERVED,read)
        self.assertEqual(actual["status"],"yahooDailySourceUnavailable")
        self.assertEqual([json.loads(c.args[0])["httpStatus"]for c in logged.call_args_list],[403,403])
        self.assertNotIn("private-error",str(logged.call_args_list))

    def test_dated_recovery_requires_a_unique_complete_matching_bar(self):
        def replay(mode):
            calls = []
            def read(url, *args):
                calls.append(url)
                data = providers()(url, *args)
                if "finance.daum.net" in url:
                    return data
                result = data["chart"]["result"][0]
                bar = result["indicators"]["quote"][0]
                if len(calls) == 2 or mode == "empty":
                    bar["volume"] = [0]
                else:
                    if mode == "disputed":
                        bar["close"] = [250500]
                    result["timestamp"].insert(0, result["timestamp"][0] - (0 if mode == "duplicate" else 86400))
                    for field in bar:
                        bar[field].insert(0, 1)
                    if mode == "misaligned":
                        bar["volume"].pop()
                return data
            mark = close.inspect_historical(ROW, OBSERVED, read)
            self.assertEqual(len(calls), 4)
            self.assertNotEqual(calls[1], calls[3])
            self.assertEqual(mark["datedBarRetry"], {"source":"yahoo", "invalidFields":["volume"]})
            return mark
        recovered = replay("good")
        self.assertTrue(close.valid_historical(recovered, CODE, "KOSDAQ", OBSERVED))
        self.assertFalse(close.valid(recovered, CODE, "KOSDAQ", OBSERVED))
        for mode, expected in (("duplicate","yahooRegularDayNotUnique"), ("disputed","regularDailyPricesDisagree"),
                               ("misaligned","yahooRegularDayShapeInvalid"), ("empty","dailyBarNotExecutable")):
            mark = replay(mode)
            self.assertEqual(mark["status"], expected)
            self.assertFalse(close.valid_historical(mark, CODE, "KOSDAQ", OBSERVED))

    def test_zero_primary_volume_is_not_a_close_and_live_path_does_not_use_range(self):
        calls = []
        def read(url, *args):
            calls.append(url)
            data = providers()(url, *args)
            data["data"][0]["accTradeVolume"] = 0
            return data
        live = close.inspect(ROW, OBSERVED, read)
        self.assertEqual(len(calls), 1)
        self.assertEqual(live["status"], "dailyBarNotExecutable")
        mark = close.inspect_historical(ROW, OBSERVED, read)
        self.assertEqual(len(calls), 3)
        self.assertNotEqual(calls[1], calls[2])
        self.assertEqual(mark["source"], "daum")
        self.assertEqual(mark["status"], "dailyBarNotExecutable")
        self.assertIn("datedBarRetry", close.diagnostic(mark, mark, False, False)["initial"])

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
