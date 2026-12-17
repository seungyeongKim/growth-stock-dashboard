"""Durably preserve first-entry evidence separately from the bounded public preview."""

from datetime import date, datetime, timedelta

import growth_first_entry as entry


SCHEMA = 1
MODE = "firstEntryEvidenceOnly"
WAIT = "waitingForRegularOpen"
STATES = entry.MATCHED | {WAIT, "sessionGapNotVerified", "nextRegularOpenUnverified", "shareBasisChanged"}
PHASES = {"firstPricedAboveCeiling", "firstWithinCeiling"}
RESOLUTION = {"status", "openingPriceWon", "openingSession", "openingWitnesses", "openingIsNotAFill",
              "etfOpen", "benchmarkStatus"}


def case_key(row, through):
    signal = date.fromisoformat(row["signalDate"])
    board, status, phase = row["market"], row["status"], row["phase"]
    code, close, shares, basis = (row[k] for k in ("code", "closeWon", "issuedShares", "reviewBasis"))
    observed, captured = (datetime.fromisoformat(row[k]) for k in ("observedAt", "capturedAt"))
    if (not entry.CODE.fullmatch(code) or board not in entry.ETFS or status not in STATES or phase not in PHASES or
            signal > through or signal.weekday() >= 5 or row["nextWeekday"] != entry.next_weekday(signal).isoformat() or
            observed.utcoffset() != timedelta(hours=9) or captured.utcoffset() != timedelta(hours=9) or
            observed.date() != signal or captured.date() != signal or observed > captured or
            not all(entry.positive(v) for v in (close, shares, basis["reviewCeilingWon"])) or
            not isinstance(row["closeWitnesses"], dict) or not {"daum", "yahoo"} <= row["closeWitnesses"].keys() or
            (phase == "firstWithinCeiling") != (close <= basis["reviewCeilingWon"])):
        raise ValueError("Invalid frozen first-entry case")
    if row["caseId"] != entry.fingerprint({"code": code, "market": board, "issuedShares": shares, "basis": basis}):
        raise ValueError("Frozen valuation basis changed")
    if status in entry.MATCHED:
        if (row["openingSession"] != row["nextWeekday"] or date.fromisoformat(row["openingSession"]) > through or
                row["openingIsNotAFill"] is not True or not entry.positive(row["openingPriceWon"]) or
                not {"daum", "yahoo"} <= row["openingWitnesses"].keys() or
                (status == "openAtOrBelowCeiling") != (row["openingPriceWon"] <= basis["reviewCeilingWon"])):
            raise ValueError("Invalid observed opening")
        etf = row["etfOpen"]
        if (row["benchmarkStatus"] != ("openingRecorded" if etf is not None else "openingUnverified") or
                (etf is not None and (etf["code"] != entry.ETFS[board] or etf["session"] != row["openingSession"] or
                                      not entry.positive(etf["openWon"])))):
            raise ValueError("ETF evidence does not match the opening session")
    elif RESOLUTION.intersection(row) != {"status"}:
        raise ValueError("Unverified openings cannot contain a price")
    return row["caseId"], phase


def read(ledger):
    if (ledger.get("schema") != SCHEMA or ledger.get("mode") != MODE or ledger.get("executionEnabled") is not False or
            ledger.get("performanceMeasured") is not False or not isinstance(ledger.get("cases"), list)):
        raise ValueError("Invalid first-entry ledger header")
    through = ledger["through"]
    rows = ledger["cases"]
    if through is None and rows:
        raise ValueError("First-entry cases have no ledger date")
    day = date.fromisoformat(through) if through is not None else None
    indexed = {case_key(row, day): row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("Duplicate durable first-entry observation")
    return day, indexed


def merge(index, journal):
    if (journal.get("schema") != entry.SCHEMA or journal.get("executionEnabled") is not False or
            journal.get("performanceMeasured") is not False or not isinstance(journal.get("cases"), list)):
        raise ValueError("Ledger only accepts read-only first-entry journals")
    day = date.fromisoformat(journal["asOf"])
    result = index.copy()
    for row in journal["cases"]:
        key = case_key(row, day)
        old = result.get(key)
        if old is not None and old != row:
            if (old["status"] != WAIT or row["status"] == WAIT or
                    any(old.get(k) != row.get(k) for k in (old.keys() | row.keys()) - RESOLUTION)):
                raise ValueError("Cannot replace a frozen first-entry observation")
        result[key] = row
    return result


def serialize(index, day):
    return {"schema": SCHEMA, "mode": MODE, "executionEnabled": False, "performanceMeasured": False,
            "through": day.isoformat(), "cases": [index[k] for k in sorted(index)]}


def anniversary(day, years):
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, month=3, day=1)


def preview(journal, index):
    day = date.fromisoformat(journal["asOf"])
    rows = sorted(index.values(), key=lambda r: (r["signalDate"], r["code"], r["phase"], r["caseId"]), reverse=True)
    visible = [r for r in rows if date.fromisoformat(r["signalDate"]) >= day - entry.RETENTION][:entry.MAX_RECORDS]
    pairs = [r for r in rows if r["phase"] == "firstWithinCeiling" and r["status"] == "openAtOrBelowCeiling" and
             r["benchmarkStatus"] == "openingRecorded"]
    return journal | {"cases": visible, "longTerm": {"archivedCases": len(rows), "verifiedOpeningPairs": len(pairs),
        "dueForThreeYearReview": sum(anniversary(date.fromisoformat(r["openingSession"]), 3) <= day for r in pairs),
        "oldestSignalDate": rows[-1]["signalDate"] if rows else None}}
