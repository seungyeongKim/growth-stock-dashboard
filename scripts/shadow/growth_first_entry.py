"""Freeze review opportunities and independently observe next-session openings, never orders."""

from collections import Counter
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
import re
from urllib.parse import urlencode

import growth_regular_close as regular


SCHEMA = 1
MAX_PENDING_CHECKS = 4
MAX_RECORDS = 70
RETENTION = timedelta(days=180)
CODE = re.compile(r"[0-9A-Z]{6}")
SHA = re.compile(r"[0-9a-f]{64}")
ETFS = {"KOSPI": "069500", "KOSDAQ": "229200"}
MATCHED = {"openAtOrBelowCeiling", "openAboveCeiling"}
SOURCE_ERRORS = (KeyError, OSError, TypeError, ValueError)
BASIS_FIELDS = ("reviewCeilingWon", "rawReviewCeilingWon", "valuationBaseWon", "dilutedShares", "assumptions", "sources")


def positive(value):
    return type(value) is int and value > 0


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def next_weekday(day):
    day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def etf_open(board, observed, reader=regular.get_json):
    code = ETFS[board]
    day = observed.date().isoformat()
    page = f"https://m.stock.naver.com/domestic/stock/{code}/price"
    request = f"https://m.stock.naver.com/api/stock/{code}/price?pageSize=12&page=1"
    matches = [r for r in reader(request, page) if r.get("localTradedAt") == day]
    if len(matches) != 1:
        raise ValueError("ETF Npay day missing")

    def amount(value):
        if isinstance(value, str) and re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", value):
            return int(value.replace(",", ""))
        return value

    fields = ("openPrice", "highPrice", "lowPrice", "closePrice", "accumulatedTradingVolume")
    first = regular.ohlcv([amount(matches[0].get(k)) for k in fields])
    midnight = datetime.combine(observed.date(), time(), regular.KST)
    params = urlencode({"period1": int(midnight.timestamp()), "period2": int((midnight + timedelta(days=1)).timestamp()),
                        "interval": "1d", "includePrePost": "false"})
    for host in regular.YAHOO:
        try:
            second, stamp = regular.yahoo_bar(reader(f"{host}/v8/finance/chart/{code}.KS?{params}"), code, "KOSPI",
                                              observed, historical=True, instrument="ETF")
        except SOURCE_ERRORS:
            continue
        if first != second:
            raise ValueError("ETF unadjusted prices or volume differ")
        return {"code": code, "session": day, "at": stamp.isoformat(), "openWon": first[0], "ohlcv": list(first),
                "sources": [page, f"https://finance.yahoo.com/quote/{code}.KS/history/"]}
    raise ValueError("ETF Yahoo bar unavailable")


def valid_at(mark, code, board, observed):
    return regular.valid(mark, code, board, observed) or regular.valid_historical(mark, code, board, observed)


def freeze(code, row, board, mark, evaluation, captured):
    if (evaluation.utcoffset() != timedelta(hours=9) or captured.utcoffset() != evaluation.utcoffset() or
            captured.date() != evaluation.date() or captured < evaluation or evaluation.weekday() >= 5 or
            board not in ETFS or not CODE.fullmatch(code) or row.get("status") != "calculated"):
        return None
    if not valid_at(mark, code, board, evaluation):
        return None
    close, limit = (row.get(k) for k in ("closeWon", "reviewCeilingWon"))
    if not positive(close) or not positive(limit) or close != mark.get("priceWon"):
        return None
    within = close <= limit
    if ("regularPriceWithinCeiling" if within else "regularPriceAboveCeiling") not in row.get("reasonCodes", []):
        return None
    basis = {k: row[k] for k in BASIS_FIELDS}
    basis["sources"] = sorted(set(basis["sources"]))
    sig = fingerprint({"code": code, "market": board, "issuedShares": mark["listedSharesAtClose"], "basis": basis})
    return {"caseId": sig, "code": code, "market": board, "name": row["name"],
            "phase": "firstWithinCeiling" if within else "firstPricedAboveCeiling",
            "signalDate": evaluation.date().isoformat(), "observedAt": evaluation.isoformat(timespec="seconds"),
            "capturedAt": captured.isoformat(timespec="seconds"),
            "closeWon": close, "issuedShares": mark["listedSharesAtClose"], "reviewBasis": basis,
            "closeWitnesses": mark["witnesses"], "nextWeekday": next_weekday(evaluation.date()).isoformat(),
            "status": "waitingForRegularOpen"}


def observe_open(record, quote, observed):
    code, board = record["code"], record["market"]
    if observed.date().isoformat() != record["nextWeekday"]:
        return {"status": "sessionGapNotVerified"}
    if not valid_at(quote or {}, code, board, observed):
        return {"status": "nextRegularOpenUnverified"}
    if record["issuedShares"] != quote["listedSharesAtClose"]:
        return {"status": "shareBasisChanged"}
    price = quote["witnesses"]["daum"]["ohlc"][0]
    state = "openAtOrBelowCeiling" if price <= record["reviewBasis"]["reviewCeilingWon"] else "openAboveCeiling"
    return {"status": state, "openingPriceWon": price, "openingSession": observed.date().isoformat(),
            "openingWitnesses": quote["witnesses"], "openingIsNotAFill": True}


def previous_cases(previous, day):
    journal = (previous or {}).get("firstEntryEvidence") or {}
    if journal.get("schema") != SCHEMA or journal.get("executionEnabled") is not False:
        return []
    cleaned = []
    for r in journal.get("cases", [])[:MAX_RECORDS]:
        try:
            signal = date.fromisoformat(r["signalDate"])
            if (0 <= (day - signal).days <= RETENTION.days and CODE.fullmatch(r["code"]) and SHA.fullmatch(r["caseId"]) and
                    r["market"] in ETFS and r["nextWeekday"] == next_weekday(signal).isoformat() and
                    r["phase"] in {"firstPricedAboveCeiling", "firstWithinCeiling"}):
                cleaned.append(r.copy())
        except SOURCE_ERRORS:
            continue
    return cleaned


def update(previous, companies, listings, quotes, observed, captured, *, archived=None,
           get_stock=regular.inspect_historical, get_etf=etf_open):
    day = observed.date()
    session = day.isoformat()
    cases = previous_cases(previous, day) if archived is None else [r.copy() for r in archived.values()
                                                                    if r["status"] == "waitingForRegularOpen"]
    etfs, inspected = {}, {}
    counts = Counter()
    for r in cases:
        if r["status"] != "waitingForRegularOpen":
            continue
        if r["nextWeekday"] < session:
            r["status"] = "sessionGapNotVerified"
            counts[r["status"]] += 1
        elif r["nextWeekday"] == session:
            code, board = r["code"], r["market"]
            if code not in inspected and len(inspected) < MAX_PENDING_CHECKS:
                row = listings.get(code) or {"code": code, "market": None}
                try:
                    inspected[code] = (quotes.get(code) or get_stock(row, observed)) if row.get("market") == board else {}
                except SOURCE_ERRORS:
                    inspected[code] = {}
            if code not in inspected:
                counts["quoteCheckDeferred"] += 1
                continue
            r.update(observe_open(r, inspected[code], observed))
            if r["status"] in MATCHED:
                if board not in etfs:
                    try:
                        etfs[board] = get_etf(board, observed)
                    except SOURCE_ERRORS:
                        etfs[board] = None
                r["etfOpen"] = etfs[board]
                r["benchmarkStatus"] = "openingRecorded" if r["etfOpen"] else "openingUnverified"
            counts[r["status"]] += 1

    seen = {(r["caseId"], r["phase"]) for r in cases} if archived is None else set(archived)
    for code, row in sorted(companies.items()):
        board = (listings.get(code) or {}).get("market")
        try:
            case = freeze(code, row, board, quotes.get(code) or {}, observed, captured)
        except SOURCE_ERRORS:
            case = None
        if case and (case["caseId"], case["phase"]) not in seen:
            cases.append(case)
            seen.add((case["caseId"], case["phase"]))
            counts[case["phase"]] += 1
    cases.sort(key=lambda r: (r["signalDate"], r["code"], r["phase"]), reverse=True)
    return {"schema": SCHEMA, "asOf": session, "executionEnabled": False, "newObservations": dict(counts),
            "cases": cases[:MAX_RECORDS] if archived is None else cases, "performanceMeasured": False}
