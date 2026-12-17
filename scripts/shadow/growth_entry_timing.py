"""Observe fixed-ceiling and next-opening entry paths. No prices here are fills."""

from collections import Counter
from datetime import date, datetime, time, timedelta

import growth_first_entry as entry


SCHEMA = 1
MODE = "sameSignalOpenOnly"
WAIT_DAYS = 60
RETRY_DAYS = 6
MAX_CHECKS = 4
TERMINAL = {"verifiedOpen", "shareBasisChanged"}


def dates(start, end):
    while start <= end:
        if start.weekday() < 5:
            yield start.isoformat()
        start += timedelta(days=1)


def anniversary(day):
    try:
        return day.replace(year=day.year + 3)
    except ValueError:
        return day.replace(year=day.year + 3, month=3, day=1)


def anchor(row):
    signal = date.fromisoformat(row["signalDate"])
    return {key: row[key] for key in ("caseId", "code", "market", "name", "signalDate", "capturedAt", "issuedShares")} | {
        "firstCandidateSession": row["nextWeekday"], "ceilingWon": row["reviewBasis"]["reviewCeilingWon"],
        "waitThrough": (signal + timedelta(days=WAIT_DAYS)).isoformat(),
        "commonReviewOnOrAfter": anniversary(signal).isoformat()}


def check_row(row, as_of):
    start = date.fromisoformat(row["signalDate"])
    captured = datetime.fromisoformat(row["capturedAt"])
    first = entry.next_weekday(start)
    if (not entry.SHA.fullmatch(row["caseId"]) or not entry.CODE.fullmatch(row["code"]) or row["market"] not in entry.ETFS or
            not isinstance(row["name"], str) or not entry.positive(row["ceilingWon"]) or not entry.positive(row["issuedShares"]) or
            start > as_of or captured.date() != start or captured.utcoffset() != timedelta(hours=9) or
            row["firstCandidateSession"] != first.isoformat() or row["waitThrough"] != (start+timedelta(days=WAIT_DAYS)).isoformat() or
            row["commonReviewOnOrAfter"] != anniversary(start).isoformat()):
        raise ValueError("Invalid comparison anchor")
    for session, event in row["openings"].items():
        day = date.fromisoformat(session)
        if day.weekday() >= 5 or not first <= day <= min(as_of, date.fromisoformat(row["waitThrough"])):
            raise ValueError("Opening falls outside the original comparison window")
        if event["status"] == "verifiedOpen":
            quote = event["quote"]
            observed = datetime.combine(day, time(23, 59), entry.regular.KST)
            if (not entry.valid_at(quote, row["code"], row["market"], observed) or
                    quote["listedSharesAtClose"] != row["issuedShares"] or
                    event["openWon"] != quote["witnesses"]["daum"]["ohlc"][0]):
                raise ValueError("Opening does not match its two source observations")
        elif event["status"] == "shareBasisChanged":
            if (not entry.positive(event["listedSharesAtClose"]) or event["listedSharesAtClose"] == row["issuedShares"] or
                    set(event) != {"status", "listedSharesAtClose"}):
                raise ValueError("Unknown corporate change cannot be treated as a price")
        elif event != {"status": "openUnverified"}:
            raise ValueError("An unverified session cannot have a comparison price")


def load(saved, through, archived):
    if saved is None:
        return {}
    if (saved.get("schema") != SCHEMA or saved.get("mode") != MODE or saved.get("asOf") != through.isoformat() or
            saved.get("executionEnabled") is not False or saved.get("performanceMeasured") is not False or
            not isinstance(saved.get("pairs"), dict)):
        raise ValueError("Invalid entry timing ledger")
    known = earliest(archived.values())
    for key, row in saved["pairs"].items():
        if key not in known or anchor(known[key]) != {k: v for k, v in row.items() if k != "openings"}:
            raise ValueError("Timing comparison is not bound to the original valuation basis")
        check_row(row, through)
    return saved["pairs"]


def earliest(cases):
    first = {}
    for row in sorted(cases, key=lambda r: (r["capturedAt"], r["signalDate"], r["phase"])):
        first.setdefault(row["caseId"], row)
    return first


def summarize(row, as_of):
    first, limit = row["firstCandidateSession"], row["ceilingWon"]
    events = row["openings"]
    immediate = events.get(first, {})
    immediate_state = ("observedOpen" if immediate.get("status") == "verifiedOpen" else
                       "shareBasisChanged" if immediate.get("status") == "shareBasisChanged" else
                       "notYetObserved" if first > as_of else "firstOpenUnverified")
    direct = {"state": immediate_state, "session": first}
    if immediate_state == "observedOpen":
        direct["openWon"] = immediate["openWon"]
    change = next((day for day, mark in sorted(events.items()) if mark["status"] == "shareBasisChanged"), None)
    hit = next((day for day, mark in sorted(events.items()) if mark["status"] == "verifiedOpen" and
                mark["openWon"] <= limit and (change is None or day < change)), None)
    through = min(as_of, row["waitThrough"], hit or change or as_of)
    missing = sum(events.get(day, {}).get("status") != "verifiedOpen"
                  for day in dates(date.fromisoformat(first), date.fromisoformat(through)) if day != change)
    waiting = {"state": "observedOpenAtOrBelowCeiling" if hit else "shareBasisChanged" if change else
               ("windowUnverified" if missing else "noQualifyingObservedOpen") if as_of >= row["waitThrough"] else "waiting",
               "unverifiedWeekdays": missing}
    if hit:
        waiting.update(session=hit, openWon=events[hit]["openWon"])
    return {"caseId": row["caseId"], "code": row["code"], "name": row["name"], "signalDate": row["signalDate"],
            "ceilingWon": limit, "waitThrough": row["waitThrough"], "commonReviewOnOrAfter": row["commonReviewOnOrAfter"],
            "immediate": direct, "waitForCeiling": waiting}


def observe(row, quote, observed):
    if not entry.valid_at(quote, row["code"], row["market"], observed):
        return {"status": "openUnverified"}
    shares = quote["listedSharesAtClose"]
    if row["issuedShares"] != shares:
        return {"status": "shareBasisChanged", "listedSharesAtClose": shares}
    return {"status": "verifiedOpen", "openWon": quote["witnesses"]["daum"]["ohlc"][0], "quote": quote}


def update(saved, cases, roster, quotes, observed, *, get_stock=entry.regular.inspect_historical):
    day = observed.date()
    session = day.isoformat()
    pairs = {key: row | {"openings": row["openings"].copy()} for key, row in saved.items()}
    for key, case in earliest(cases).items():
        if key not in pairs and case["signalDate"] <= session <= case["nextWeekday"]:
            pairs[key] = anchor(case) | {"openings": {}}
    usable = 0
    cache = {}

    def capture(row, stamp):
        nonlocal usable
        when = observed if stamp == session else datetime.combine(date.fromisoformat(stamp), time(23, 59), entry.regular.KST)
        code = row["code"]
        market_row = roster.get(code) or {}
        if market_row.get("market") != row["market"]:
            return None
        key = code, stamp
        if key not in cache:
            if stamp == session and code in quotes:
                cache[key] = quotes[code]
            else:
                if usable >= MAX_CHECKS:
                    return None
                usable += 1
                try:
                    cache[key] = get_stock(market_row, when)
                except entry.SOURCE_ERRORS:
                    cache[key] = {}
        return observe(row, cache[key], when)

    ordered = sorted(pairs.values(), key=lambda r: (max(r["openings"], default=r["signalDate"]), r["signalDate"], r["code"]))
    for row in ordered:
        state = summarize(row, session)["waitForCeiling"]["state"]
        if (row["firstCandidateSession"] <= session <= row["waitThrough"] and day.weekday() < 5 and
                state in {"waiting", "windowUnverified", "noQualifyingObservedOpen"} and
                row["openings"].get(session, {}).get("status") not in TERMINAL):
            item = capture(row, session)
            if item:
                row["openings"][session] = item

    # Revisit a recent missing first or waiting session, without treating a weekday as a verified trading day.
    retry_start = day - timedelta(days=RETRY_DAYS)
    for row in ordered:
        state = summarize(row, session)["waitForCeiling"]
        start = max(retry_start, date.fromisoformat(row["firstCandidateSession"]))
        stop = min(day - timedelta(days=1), date.fromisoformat(row["waitThrough"]),
                   date.fromisoformat(state["session"]) if state.get("session") else day)
        if state["state"] == "shareBasisChanged":
            continue
        for stamp in dates(start, stop):
            if row["openings"].get(stamp, {}).get("status") in TERMINAL:
                continue
            if item := capture(row, stamp):
                row["openings"][stamp] = item
            break
    return pairs


def serialize(pairs, as_of):
    return {"schema": SCHEMA, "mode": MODE, "asOf": as_of, "executionEnabled": False,
            "performanceMeasured": False, "pairs": pairs}


def preview(state):
    rows = [summarize(r, state["asOf"]) for r in state["pairs"].values()]
    rows.sort(key=lambda r: (r["signalDate"], r["code"]), reverse=True)
    return {k: v for k, v in state.items() if k != "pairs"} | {
        "waitCalendarDays": WAIT_DAYS, "commonHorizonYears": 3, "total": len(rows),
        "waitStates": dict(Counter(r["waitForCeiling"]["state"] for r in rows)), "recent": rows[:5]}
