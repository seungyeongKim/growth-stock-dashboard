"""Observe fixed-ceiling and next-opening entry paths. No prices here are fills."""

from collections import Counter
from datetime import date, datetime, time, timedelta

import growth_first_entry as entry
import growth_first_entry_ledger as ledger
import growth_krx_calendar as krx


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
                    set(event) not in ({"status", "listedSharesAtClose"}, {"status", "listedSharesAtClose", "quote"})):
                raise ValueError("Unknown corporate change cannot be treated as a price")
            if "quote" in event:
                observed = datetime.combine(day, time(23, 59), entry.regular.KST)
                if (not entry.valid_at(event["quote"], row["code"], row["market"], observed) or
                        event["quote"]["listedSharesAtClose"] != event["listedSharesAtClose"]):
                    raise ValueError("Changed share basis lacks its dated quote witness")
        elif event != {"status": "openUnverified"}:
            raise ValueError("An unverified session cannot have a comparison price")


def load(saved, through, archived):
    if saved is None:
        return {}
    observed = date.fromisoformat(saved["asOf"])
    if (saved.get("schema") != SCHEMA or saved.get("mode") != MODE or through is None or observed > through or
            saved.get("executionEnabled") is not False or saved.get("performanceMeasured") is not False or
            not isinstance(saved.get("pairs"), dict)):
        raise ValueError("Invalid entry timing ledger")
    krx.validate(saved.get("marketCalendar", {}))
    known = earliest(archived.values())
    for key, row in saved["pairs"].items():
        if key not in known or anchor(known[key]) != {k: v for k, v in row.items() if k != "openings"}:
            raise ValueError("Timing comparison is not bound to the original valuation basis")
        check_row(row, observed)
    return saved["pairs"]


def earliest(cases):
    first = {}
    for row in sorted(cases, key=lambda r: (r["capturedAt"], r["signalDate"], r["phase"])):
        first.setdefault(row["caseId"], row)
    return first


def observed_session(row, day, calendar):
    market = krx.state(day, calendar)
    if market != "unknown":
        return market
    # A preserved two-source regular-session quote can establish this particular
    # trading day even when its annual calendar is unavailable. Never infer gaps.
    event = row.get("openings", {}).get(day.isoformat()) or {}
    if event.get("status") == "verifiedOpen":
        quote = event.get("quote") or {}
        observed = datetime.combine(day, time(23, 59), entry.regular.KST)
        if (entry.valid_at(quote, row["code"], row["market"], observed) and quote["listedSharesAtClose"] == row["issuedShares"] and
                event.get("openWon") == quote["witnesses"]["daum"]["ohlc"][0]):
            return "scheduled"
    elif event.get("status") == "shareBasisChanged" and "quote" in event:
        quote = event["quote"]
        observed = datetime.combine(day, time(23, 59), entry.regular.KST)
        if (entry.valid_at(quote, row["code"], row["market"], observed) and
                quote["listedSharesAtClose"] == event.get("listedSharesAtClose") != row["issuedShares"]):
            return "scheduled"
    return "unknown"


def first_session(row, calendar):
    start, stop = (date.fromisoformat(row[k]) for k in ("firstCandidateSession", "waitThrough"))
    while start <= stop:
        status = observed_session(row, start, calendar)
        if status != "closed":
            return start.isoformat(), status
        start += timedelta(days=1)
    return None, "closed"


def summarize(row, as_of, calendar=None):
    calendar = calendar or {}
    start, limit = row["firstCandidateSession"], row["ceilingWon"]
    first, schedule = first_session(row, calendar)
    events = row["openings"]
    immediate = events.get(first, {})
    immediate_state = ("calendarUnverified" if schedule == "unknown" else "noTradingSession" if first is None else
                       "observedOpen" if immediate.get("status") == "verifiedOpen" else
                       "shareBasisChanged" if immediate.get("status") == "shareBasisChanged" else
                       "notYetObserved" if first > as_of else "firstOpenUnverified")
    direct = {"state": immediate_state, "session": first}
    if immediate_state == "observedOpen":
        direct["openWon"] = immediate["openWon"]
    confirmed = {day: mark for day, mark in events.items() if observed_session(row, date.fromisoformat(day), calendar) == "scheduled"}
    change = next((day for day, mark in sorted(confirmed.items()) if mark["status"] == "shareBasisChanged"), None)
    hit = next((day for day, mark in sorted(confirmed.items()) if mark["status"] == "verifiedOpen" and
                mark["openWon"] <= limit and (change is None or day < change)), None)
    through = min(as_of, row["waitThrough"], hit or change or as_of)
    gaps = Counter()
    for day in dates(date.fromisoformat(start), date.fromisoformat(through)):
        market = observed_session(row, date.fromisoformat(day), calendar)
        if market != "scheduled":
            gaps[market] += 1
        elif day not in confirmed or confirmed[day]["status"] == "openUnverified":
            gaps["missingQuote"] += 1
    missing = gaps["unknown"] + gaps["missingQuote"]
    waiting = {"state": "observedOpenAtOrBelowCeiling" if hit else "shareBasisChanged" if change else
               ("windowUnverified" if missing else "noQualifyingObservedOpen") if as_of >= row["waitThrough"] else "waiting",
               "unverifiedWeekdays": missing, "unverifiedCalendarDays": gaps["unknown"],
               "missingTradingDayQuotes": gaps["missingQuote"], "confirmedClosedWeekdays": gaps["closed"]}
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
        return {"status": "shareBasisChanged", "listedSharesAtClose": shares, "quote": quote}
    return {"status": "verifiedOpen", "openWon": quote["witnesses"]["daum"]["ohlc"][0], "quote": quote}


def update(saved, cases, roster, quotes, observed, *, calendar=None, activity=None, get_stock=entry.regular.inspect_historical):
    calendar = calendar or {}
    activity = activity if activity is not None else Counter()
    day = observed.date()
    session = day.isoformat()
    pairs = {key: row | {"openings": row["openings"].copy()} for key, row in saved.items()}
    for key, case in earliest(cases).items():
        if key not in pairs:
            new = anchor(case) | {"openings": {}}
            first, schedule = first_session(new, calendar)
            if case["signalDate"] <= session <= (first if schedule == "scheduled" else case["nextWeekday"]):
                pairs[key] = new
                activity["newPairs"] += 1
    usable = 0
    cache = {}

    def capture(row, stamp):
        nonlocal usable
        when = observed if stamp == session else datetime.combine(date.fromisoformat(stamp), time(23, 59), entry.regular.KST)
        market = krx.state(when.date(), calendar)
        if market == "closed":
            activity["marketClosed"] += 1
            return None
        code = row["code"]
        market_row = roster.get(code) or {}
        if market_row.get("market") != row["market"]:
            activity["issuerUnavailable"] += 1
            return None
        key = code, stamp
        if key not in cache:
            if stamp == session and code in quotes:
                cache[key] = quotes[code]
            else:
                if usable >= MAX_CHECKS:
                    activity["quoteDeferred"] += 1
                    return None
                usable += 1
                try:
                    cache[key] = get_stock(market_row, when)
                except entry.SOURCE_ERRORS:
                    cache[key] = {}
        item = observe(row, cache[key], when)
        if market == "unknown":
            if item["status"] == "openUnverified":
                activity["calendarUnverified"] += 1
                return None
            # An exact, independently verified regular bar proves only its own session.
            activity["calendarRecoveredFromQuote"] += 1
        activity[item["status"]] += 1
        return item

    ordered = sorted(pairs.values(), key=lambda r: (max(r["openings"], default=r["signalDate"]), r["signalDate"], r["code"]))
    for row in ordered:
        state = summarize(row, session, calendar)["waitForCeiling"]["state"]
        if (row["firstCandidateSession"] <= session <= row["waitThrough"] and day.weekday() < 5 and
                state in {"waiting", "windowUnverified", "noQualifyingObservedOpen"} and
                row["openings"].get(session, {}).get("status") not in TERMINAL):
            item = capture(row, session)
            if item:
                row["openings"][session] = item

    # Revisit a recent missing first or waiting session, without treating a weekday as a verified trading day.
    retry_start = day - timedelta(days=RETRY_DAYS)
    for row in ordered:
        state = summarize(row, session, calendar)["waitForCeiling"]
        start = max(retry_start, date.fromisoformat(row["firstCandidateSession"]))
        stop = min(day - timedelta(days=1), date.fromisoformat(row["waitThrough"]),
                   date.fromisoformat(state["session"]) if state.get("session") else day)
        if state["state"] == "shareBasisChanged":
            continue
        for stamp in dates(start, stop):
            if krx.state(date.fromisoformat(stamp), calendar) == "closed":
                continue
            if row["openings"].get(stamp, {}).get("status") in TERMINAL:
                continue
            if item := capture(row, stamp):
                row["openings"][stamp] = item
                break
            if krx.state(date.fromisoformat(stamp), calendar) != "unknown":
                break
    return pairs


def health(as_of, state, activity=None, reason=None):
    counts = dict(activity or {})
    status = ("carriedForward" if reason and state else "notAvailable" if reason else
              "incomplete" if any(counts.get(k) for k in (
                  "openUnverified", "quoteDeferred", "issuerUnavailable", "calendarUnverified", "calendarFetchFailed")) else
              "updated" if any(counts.get(k) for k in ("verifiedOpen", "newPairs", "shareBasisChanged"))
              else "checkedNoNewObservations")
    latest_open = max((day for row in (state or {}).get("pairs", {}).values()
                       for day, item in row["openings"].items() if item["status"] == "verifiedOpen"), default=None)
    return {"asOf": as_of, "status": status, "observationsAsOf": state.get("asOf") if state else None,
            "latestVerifiedOpenSession": latest_open,
            "counts": counts, "reason": reason}


def refresh_calendar(saved, cases, session, captured, *, fetch=krx.fetch, activity=None):
    years = set()
    anchors = [*saved.values(), *(anchor(case) for case in earliest(cases).values())]
    earliest_date = session - timedelta(days=RETRY_DAYS)
    for row in anchors:
        expires = date.fromisoformat(row["waitThrough"])
        if expires < earliest_date:
            continue
        start = date.fromisoformat(row["firstCandidateSession"])
        end = min(expires, session + timedelta(days=7))
        begin = max(earliest_date, start)
        if begin <= end:
            years.update(day.year for day in (begin, end))
    results, missed = {}, 0
    for year in sorted(years):
        for attempt in range(2):
            try:
                row = fetch(year, captured)
                krx.validate({str(year): row})
                results[str(year)] = row
            except (OSError, ValueError, TypeError, KeyError) as exc:
                if attempt:
                    missed += 1
                    if activity is not None:
                        activity["calendarFailure" + type(exc).__name__] += 1
            else:
                if attempt and activity is not None:
                    activity["calendarFetchRecovered"] += 1
                break
    return results, missed


def refresh_comparison(prior, saved, archived, journal, roster, quotes, observed, captured, *,
                       fetch_calendar=krx.fetch, get_stock=entry.regular.inspect_historical):
    session = observed.date().isoformat()
    failure = "firstEntryJournalUnavailable"
    activity = Counter()
    if journal is not None and journal.get("asOf") == session:
        failure = "comparisonProcessingFailed"
        try:
            cases = ledger.merge(archived, journal)
            fresh, missed = refresh_calendar(saved, cases.values(), observed.date(), captured, fetch=fetch_calendar,
                                             activity=activity)
            if missed:
                activity["calendarFetchFailed"] = missed
            calendar = ((prior or {}).get("marketCalendar") or {}) | fresh
            pairs = update(saved, cases.values(), roster, quotes, observed, calendar=calendar, activity=activity,
                           get_stock=get_stock)
            state = serialize(pairs, session, calendar)
            load(state, observed.date(), cases)
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
            pass
        else:
            return {"entryTimingComparison": state, "entryTimingHealth": health(session, state, activity)}
    return {"entryTimingHealth": health(session, prior, reason=failure)}


def serialize(pairs, as_of, calendar=None):
    return {"schema": SCHEMA, "mode": MODE, "asOf": as_of, "executionEnabled": False,
            "performanceMeasured": False, "pairs": pairs, "marketCalendar": calendar or {}}


def preview(state):
    rows = [summarize(r, state["asOf"], state.get("marketCalendar")) for r in state["pairs"].values()]
    rows.sort(key=lambda r: (r["signalDate"], r["code"]), reverse=True)
    return {k: v for k, v in state.items() if k not in {"pairs", "marketCalendar"}} | {
        "waitCalendarDays": WAIT_DAYS, "commonHorizonYears": 3, "total": len(rows),
        "waitStates": dict(Counter(r["waitForCeiling"]["state"] for r in rows)), "recent": rows[:5]}
