"""Fetch two independent regular daily equity bars for a bounded paper decision queue."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
import math
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


KST = dt.timezone(dt.timedelta(hours=9))
BASIS = "krxRegularDailyDaumYahooV1"
HISTORICAL_BASIS = "krxDatedRegularDailyDaumYahooV1"
MARKETS = {"KOSPI": (".KS", "KSC"), "KOSDAQ": (".KQ", "KOE")}
DAUM = "https://finance.daum.net"
YAHOO = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")
RECHECK_LIMIT = 4
RECHECKABLE = {"regularDailyPricesDisagree", "daumDailySourceUnavailable", "yahooDailySourceUnavailable",
               "yahooRegularMarketPriceConflict", "yahooRegularCloseTimeUnverified"}


class QuoteGap(ValueError):
    pass


def whole(n):
    return type(n) in (float, int) and math.isfinite(n) and n > 0 and int(n) == n


def stamp(n):
    if not whole(n):
        raise QuoteGap("regularQuoteTimestampMissing")
    try:
        return dt.datetime.fromtimestamp(n, KST)
    except (ValueError, OSError, OverflowError):
        raise QuoteGap("regularQuoteTimestampInvalid") from None


def ohlcv(value):
    a,b,c,d,volume = value
    if not all(whole(n) for n in (a,b,c,d,volume)) or not c <= min(a,d) <= max(a,d) <= b:
        error = QuoteGap("dailyBarNotExecutable")
        error.invalidFields = [key for key, n in zip(("open", "high", "low", "close", "volume"), value)
                               if not whole(n)] or ["priceRange"]
        raise error
    return tuple(map(int, value))


def daum_bar(data, code, day):
    rows = [r for r in data["data"] if isinstance(r, dict) and r.get("symbolCode") == "A"+code
            and r.get("date") == day+" 00:00:00" and r.get("exchangeCountry") == "KOREA"]
    if len(rows) != 1:
        raise QuoteGap("daumRegularDayNotUnique")
    fields = ("openingPrice", "highPrice", "lowPrice", "tradePrice", "accTradeVolume")
    shares = rows[0].get("listedSharesCount")
    if not whole(shares):
        raise QuoteGap("daumShareBasisMissing")
    return ohlcv([rows[0].get(k) for k in fields]), int(shares)


def yahoo_bar(data, code, board, observed, *, historical=False, instrument="EQUITY", window=False, trace=None):
    suffix, exchange = MARKETS[board]
    trace = {} if trace is None else trace
    chart = data["chart"]
    if not isinstance(chart,dict):
        raise QuoteGap("yahooDailyBarUnavailable")
    if isinstance(chart.get("error"),dict):
        label = chart["error"].get("code")
        trace["apiError"] = label if label in ("Not Found","Unauthorized","Too Many Requests","Bad Request","Forbidden") else "other"
    if chart["error"] is not None or len(chart["result"]) != 1:
        raise QuoteGap("yahooDailyBarUnavailable")
    result = chart["result"][0]
    m = result["meta"]
    # Live metadata may be stale or malformed; it is not a dated bar.
    if whole(m.get("regularMarketTime")):
        try:
            trace["regularAtKST"] = stamp(m["regularMarketTime"]).isoformat()
        except QuoteGap:
            trace["regularAtKST"] = "invalid"
    if (m["symbol"],m["currency"],m["instrumentType"],m["exchangeName"],m["exchangeTimezoneName"],m["dataGranularity"]) != (
        code+suffix,"KRW",instrument,exchange,"Asia/Seoul","1d"):
        raise QuoteGap("yahooRegularSeriesIdentityMismatch")
    day = observed.date()
    if not historical:
        regular = stamp(m["regularMarketTime"])
        if regular.date() != day or not dt.time(15,30) <= regular.time() <= dt.time(16) or regular > observed:
            raise QuoteGap("yahooRegularCloseTimeUnverified")
    visits = [stamp(x) for x in result["timestamp"]]
    trace["returnedDaysKST"] = [t.date().isoformat() for t in visits[:7]]
    trace["count"] = len(visits)
    bars = result["indicators"]["quote"]
    if historical and window:
        # The range query can return other sessions. Never take the last bar by position.
        if (len(visits) > 7 or any(v.date() > day or v.date() < day-dt.timedelta(days=6) for v in visits)
                or len({v.date() for v in visits}) != len(visits)):
            raise QuoteGap("yahooRegularDayNotUnique")
        indexes = [i for i, v in enumerate(visits) if v.date() == day]
    else:
        indexes = [0] if len(visits) == 1 and visits[0].date() == day else []
    if len(bars) != 1 or len(indexes) != 1 or not dt.time(9) <= visits[indexes[0]].time() <= dt.time(16):
        raise QuoteGap("yahooRegularDayNotUnique")
    index = indexes[0]
    trace["selectedAtKST"] = visits[index].isoformat()
    fields = ("open", "high", "low", "close", "volume")
    if not isinstance(bars[0],dict):
        raise QuoteGap("yahooRegularDayShapeInvalid")
    lengths={k:len(bars[0][k]) if isinstance(bars[0].get(k),list) else None for k in fields}
    if any(v!=len(visits) for v in lengths.values()):
        trace["fieldLengths"]=lengths
        raise QuoteGap("yahooRegularDayShapeInvalid")
    values=[bars[0][k][index] for k in fields]
    def category(n):
        if n is None:
            return "null"
        if type(n) not in (int,float):
            return "wrongType"
        if not math.isfinite(n):
            return "notFinite"
        if n==0:
            return "zero"
        return "negative" if n<0 else "fractional"
    bad={k:category(n) for k,n in zip(fields,values) if not whole(n)}
    if bad:
        trace["invalidValues"]=bad
    bar = ohlcv(values)
    if historical:
        return bar, visits[index]
    if m["regularMarketPrice"] != bar[3]:
        raise QuoteGap("yahooRegularMarketPriceConflict")
    return bar, regular


def get_json(url, referer=None):
    headers = {"User-Agent":"Mozilla/5.0","Accept":"application/json"}
    if referer:
        headers["Referer"] = referer
    with urlopen(Request(url, headers=headers), timeout=10) as response:
        size = response.read(250_001)
        if len(size) > 250_000:
            raise QuoteGap("quoteResponseTooLarge")
        return json.loads(size)


def expanded_primary_window(url, referer=None):
    # Only for the existing bounded second pass. Both witnesses must still agree
    # on the very same KST date, exchange and four regular prices.
    if url.startswith(DAUM+"/api/quote/") and url.endswith("&perPage=7"):
        url=url.removesuffix("&perPage=7")+"&perPage=14"
    return get_json(url,referer)


def inspect(row, observed, reader=get_json):
    return _inspect(row, observed, reader, historical=False)


def inspect_historical(row, observed, reader=get_json):
    """Check the exact dated regular bar without claiming current tradability."""
    return _inspect(row, observed, reader, historical=True)


def _inspect(row, observed, reader, *, historical, retry_source=None):
    code, board = row["code"], row["market"]
    legacy = row.get("marketQuote", {})
    if board not in MARKETS or not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isalnum():
        return {"status":"regularVenueIdentityUnsupported"}
    if not historical and legacy.get("tradability") != "tradable":
        return {"status":"currentTradabilityUnverified"}
    if observed.utcoffset() != dt.timedelta(hours=9) or observed.time() < dt.time(16):
        return {"status":"regularCloseEvaluationTooEarly"}
    day = observed.date()
    if not historical:
        try:
            aggregate_time = dt.datetime.fromisoformat(legacy["at"])
            if aggregate_time.date() != day or aggregate_time > observed:
                return {"status":"currentTradabilityUnverified"}
        except (ValueError, TypeError, KeyError):
            return {"status":"currentTradabilityUnverified"}
    midnight = dt.datetime.combine(day,dt.time(),KST)
    page = f"{DAUM}/quotes/A{code}"
    market = code+MARKETS[board][0]
    window = retry_source == "yahoo"
    begin = midnight - dt.timedelta(days=6) if window else midnight
    queries = urlencode({"period1":int(begin.timestamp()), "period2":int((midnight+dt.timedelta(days=1)).timestamp()),
                         "interval":"1d","includePrePost":"false"})
    def gap(error, source):
        if str(error) != "dailyBarNotExecutable":
            return {"status": str(error)}
        detail = {"source": source, "invalidFields": error.invalidFields}
        if not historical or retry_source:
            return {"status": str(error), **detail}
        # One fresh dated pair only. A disputed but valid pair never enters this path.
        checked = _inspect(row, observed, reader, historical=True, retry_source=source)
        return checked | {"datedBarRetry": detail}

    try:
        size = 14 if retry_source == "daum" else 7
        primary, shares = daum_bar(reader(f"{DAUM}/api/quote/A{code}/days?symbolCode=A{code}&page=1&perPage={size}", page),
                                   code, day.isoformat())
    except QuoteGap as error:
        return gap(error, "daum")
    except (KeyError, TypeError, ValueError, OSError, URLError, HTTPError) as error:
        # No response text, exception messages, query strings or credentials.
        cause=type(error.reason).__name__ if isinstance(error,URLError) else type(error).__name__
        detail={"cause":cause}
        if isinstance(error,HTTPError):
            detail["httpStatus"]=error.code
        elif isinstance(error,json.JSONDecodeError):
            detail["jsonOffset"]=error.pos
        print(json.dumps({"stage":"dailyBarSource","source":"daum","code":code,
                          "session":day.isoformat(),"pageSize":size,"status":"unavailable",**detail}),flush=True)
        return {"status":"daumDailySourceUnavailable", "source":"daum","sourceError":detail}
    latest = None
    # A short dated response can contain a close without the rest of the bar.
    # Retry a fresh pair on the other host, retaining the exact KST session.
    hosts = YAHOO[::-1] if window else YAHOO
    for host in hosts:
        trace={"stage":"regularBar","source":"yahoo","code":code,"market":board,
               "session":day.isoformat(),"historical":historical,"rangeDays":7 if window else 1,
               "host":host.split("//")[-1]}
        try:
            response=reader(f"{host}/v8/finance/chart/{market}?{queries}")
            latest = yahoo_bar(response,code,board,observed,historical=historical,window=window,trace=trace)
            if retry_source:
                print(json.dumps(trace|{"status":"recovered","pairVerified":primary[:4]==latest[0][:4]}),flush=True)
            break
        except QuoteGap as error:
            print(json.dumps(trace|{"status":str(error),"invalidFields":getattr(error,"invalidFields",[])}),flush=True)
            return gap(error, "yahoo")
        except (KeyError, TypeError, ValueError, OSError, URLError, HTTPError) as error:
            cause=type(error).__name__
            if isinstance(error,json.JSONDecodeError):
                trace["jsonOffset"]=error.pos
            if isinstance(error,HTTPError):
                trace["httpStatus"]=error.code
            elif isinstance(error,URLError):
                cause=type(error.reason).__name__
            elif isinstance(error,KeyError) and error.args and error.args[0] in (
                    "chart","meta","result","timestamp","quote","indicators","error"):
                trace["missingKey"]=error.args[0]
            print(json.dumps(trace|{"status":"sourceUnavailable","cause":cause}),flush=True)
            continue
    if latest is None:
        return {"status":"yahooDailySourceUnavailable"}
    other, mark = latest
    if primary[:4] != other[:4]:
        print(json.dumps(trace|{"status":"pairMismatch","daumOHLC":primary[:4],"yahooOHLC":other[:4]}),flush=True)
        return {"status":"regularDailyPricesDisagree", "daumOHLC":list(primary[:4]),"yahooOHLC":list(other[:4])}
    return {"status":"closeObserved","basis":HISTORICAL_BASIS if historical else BASIS,
            "at":mark.isoformat(),"session":"CLOSE","priceWon":primary[3],
            "volume":primary[4],"tradability":"historicalOnly" if historical else "tradable","listedSharesAtClose":shares,
            "witnesses":{"daum":{"url":page,"ohlc":list(primary[:4]),"volume":primary[4]},
                         "yahoo":{"url":f"https://finance.yahoo.com/quote/{market}/history/","ohlc":list(other[:4]),"volume":other[4]}}}


def valid(quote, code, board, observed):
    return _valid(quote, code, board, observed, historical=False)


def valid_historical(quote, code, board, observed):
    return _valid(quote, code, board, observed, historical=True)


def recheck_marks(marks, fetch, parallel):
    """Retry a bounded set with both sources; never choose a single disputed witness."""
    candidates = sorted(code for code, mark in marks.items() if mark.get("status") in RECHECKABLE)
    second = dict(parallel(fetch, candidates[:RECHECK_LIMIT], workers=4)) if candidates else {}
    return marks | second, second.keys()


def diagnostic(first, last, retried, verified):
    def evidence(mark):
        # Keep the actual disputed OHLC values, not an inferred executable price.
        return {k: mark[k] for k in ("status", "daumOHLC", "yahooOHLC", "source","sourceError", "invalidFields", "datedBarRetry") if k in mark}
    return {"initial": evidence(first), "final": evidence(last), "retried": retried,
            "verified": verified, "usedForValuation": False}


def _valid(quote, code, board, observed, *, historical):
    basis = HISTORICAL_BASIS if historical else BASIS
    if quote.get("basis") != basis or quote.get("status") != "closeObserved" or not whole(quote.get("listedSharesAtClose")):
        return False
    try:
        w = quote["witnesses"]
        bar = w["daum"]["ohlc"]
        if set(w) != {"daum","yahoo"} or bar != w["yahoo"]["ohlc"] or len(bar) != 4 or bar[3] != quote["priceWon"]:
            return False
        if (w["daum"]["url"] != f"{DAUM}/quotes/A{code}" or
            w["yahoo"]["url"] != f"https://finance.yahoo.com/quote/{code+MARKETS[board][0]}/history/"):
            return False
        for k in w:
            ohlcv([*bar,w[k]["volume"]])
        marked = dt.datetime.fromisoformat(quote["at"])
        earliest = dt.time(9) if historical else dt.time(15,30)
        return (marked.utcoffset() == dt.timedelta(hours=9) and marked.date() == observed.date()
                and earliest <= marked.time() <= dt.time(16) and marked<=observed)
    except (KeyError, TypeError, ValueError, IndexError):
        return False


def verify_queue(payload, codes, reader=inspect):
    observed = dt.datetime.fromisoformat(payload["observedAt"])
    original = {r["code"]:r for r in payload["rows"]}
    if len(original) != len(payload["rows"]) or len(set(codes)) != len(codes) or not set(codes) <= set(original):
        raise ValueError("regular close queue identity mismatch")
    with ThreadPoolExecutor(5) as pool:
        marks = dict(zip(codes, pool.map(lambda code: reader(original[code],observed),codes), strict=True))
    marks = {c: (m if m["status"] != "closeObserved" or valid(m,c,original[c]["market"],observed)
                 else {"status":"regularWitnessesUnverified"}) for c,m in marks.items()}
    rows = [r | {"aggregateMarketQuote": r["marketQuote"],
                "marketQuote": marks.get(r["code"], {"status":"regularCloseOutsideBoundedQueue"})} for r in payload["rows"]]
    counts = Counter(m["status"] for m in marks.values())
    coverage = {"basis":BASIS,"requested":list(codes),"results":dict(counts),"verified":counts["closeObserved"]}
    blockers = [x for x in payload["blockers"] if x != "noVerifiedSameDayClose"]
    if not coverage["verified"]:
        blockers.append("noCrossCheckedRegularClose")
    return payload | {"rows":rows, "paperRegularClose":coverage, "blockers":blockers,
                      "status":"captureIncomplete" if blockers else "baselineInputsRecorded",
                      "coverage":payload.get("coverage",{})|{"paperRegularCloseCounts":dict(counts)},
                      "selection":None}
