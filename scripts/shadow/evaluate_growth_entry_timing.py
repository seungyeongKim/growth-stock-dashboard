"""Research-only comparison at a common date; never read a brokerage account or create fills."""

import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta
from fractions import Fraction
import json
from pathlib import Path
from urllib.parse import urlsplit

import growth_entry_timing as timing
import growth_first_entry as entry
import growth_first_entry_ledger as ledger
import growth_krx_calendar as krx


ROOT = Path(__file__).resolve().parents[2]
MODE = "equalCapitalEntryTimingResearchV1"
START_WON = 1_000_000
COST_BPS = 25
BPS = 10_000
SOURCE_HOSTS = {"dart.fss.or.kr", "kind.krx.co.kr", "data.krx.co.kr", "open.krx.co.kr"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source(value):
    parsed = urlsplit(value)
    return (parsed.scheme == "https" and parsed.netloc in SOURCE_HOSTS and
            bool(parsed.path.strip("/")) and not parsed.username)


def event_list(proof, row, through):
    if (proof.get("code") != row["code"] or proof.get("status") != "verifiedComplete" or
            date.fromisoformat(proof["from"]) > date.fromisoformat(row["firstCandidateSession"]) or
            date.fromisoformat(proof["through"]) < through or not proof["sources"] or
            not all(source(url) for url in proof["sources"]) or not isinstance(proof["events"], list)):
        raise ValueError("Corporate-action coverage is incomplete")
    events = []
    for item in proof["events"]:
        day = date.fromisoformat(item["session"])
        if not date.fromisoformat(proof["from"]) <= day <= date.fromisoformat(proof["through"]) or not source(item["source"]):
            raise ValueError("Corporate-action source or date is unverified")
        if day <= date.fromisoformat(row["signalDate"]) or day > through:
            continue
        kind = item["type"]
        if kind == "cashDividend":
            if not entry.positive(item["grossWonPerShare"]) or date.fromisoformat(item["paidOn"]) < day:
                raise ValueError("Dividend amount or date is unverified")
        elif kind == "split":
            if not all(entry.positive(item[k]) for k in ("oldShares", "newShares")) or item["oldShares"] == item["newShares"]:
                raise ValueError("Split ratio is unverified")
        else:
            raise NotImplementedError("Event requires a verified economic settlement")
        events.append(item)
    if len({(item["type"], item["session"]) for item in events}) != len(events):
        raise ValueError("Duplicated corporate action")
    if len({item["session"] for item in events}) != len(events):
        raise ValueError("Same-day split and dividend share basis is ambiguous")
    return sorted(events, key=lambda item: item["session"])


def split_ratio(event):
    return Fraction(event["newShares"], event["oldShares"])


def position(observation, close, events, evaluation_session):
    if observation is None:
        return Fraction(START_WON), Fraction()
    shares = Fraction(START_WON * BPS, observation["openWon"] * (BPS + COST_BPS))
    cash = Fraction()
    for event in events:
        # A purchase at the opening on an ex-date is already on the ex-rights basis.
        if event["session"] <= observation["session"]:
            continue
        if event["type"] == "split":
            shares *= split_ratio(event)
        elif event["paidOn"] <= evaluation_session:
            cash += shares * event["grossWonPerShare"]
    return cash + shares * close * Fraction(BPS - COST_BPS, BPS), cash


def evidence_book(evidence, as_of):
    if evidence is None:
        return {}, {}, None
    stamp = date.fromisoformat(evidence["asOf"])
    if (evidence.get("schema") != 1 or evidence.get("mode") != MODE or evidence.get("executionEnabled") is not False or
            stamp > as_of or not isinstance(evidence.get("cases"), dict)):
        raise ValueError("Invalid or future comparison proof")
    calendar = evidence.get("marketCalendar", {})
    krx.validate(calendar)
    if any(datetime.fromisoformat(r["checkedAt"]).date() > stamp for r in calendar.values()):
        raise ValueError("Calendar comes from after the proof's date")
    return calendar, evidence["cases"], stamp


def compute(row, snapshot_date, as_of, calendar, proof, proof_as_of):
    summary = timing.summarize(row, snapshot_date.isoformat(), calendar)
    a, b = summary["immediate"], summary["waitForCeiling"]
    common = date.fromisoformat(row["commonReviewOnOrAfter"])
    base = {k: summary[k] for k in ("caseId", "code", "name", "signalDate", "ceilingWon", "commonReviewOnOrAfter")} | {
        "immediate": a, "waitForCeiling": b, "horizonReached": common <= as_of}
    if common > as_of:
        return base | {"status": "awaitingCommonHorizon"}
    session, status = krx.next_session(common, as_of, calendar)
    if status == "unknown":
        return base | {"status": "commonSessionUnverified"}
    if session is None:
        return base | {"status": "awaitingFirstSessionAtHorizon"}
    base["commonSession"] = session
    if a["state"] != "observedOpen":
        return base | {"status": "immediateOpeningUnverified"}
    if b["state"] not in {"observedOpenAtOrBelowCeiling", "noQualifyingObservedOpen"} or b["unverifiedWeekdays"]:
        return base | {"status": "waitingPathUnverified"}
    waited = b if b["state"] == "observedOpenAtOrBelowCeiling" else None
    base["waitingEndPosition"] = "stock" if waited else "cash"
    on = date.fromisoformat(session)
    proof = proof if isinstance(proof, dict) else {}
    close = proof.get("closingQuote")
    close = close if isinstance(close, dict) else {}
    verified = datetime.combine(on, time(23, 59), entry.regular.KST)
    close_verified = entry.valid_at(close, row["code"], row["market"], verified)
    try:
        actions = proof["corporateActions"]
        if date.fromisoformat(actions["through"]) > proof_as_of:
            raise ValueError("Corporate-action coverage is dated after its verification")
        events = event_list(actions, row, on)
    except NotImplementedError:
        return base | {"status": "unsupportedCorporateAction"}
    except (KeyError, AttributeError, TypeError, ValueError):
        return base | {"status": "corporateActionsUnverified" if close_verified else "commonCloseUnverified"}
    if not close_verified:
        return base | {"status": "commonCloseUnverified"}
    shares = Fraction(row["issuedShares"])
    for item in events:
        if item["type"] == "split":
            shares *= split_ratio(item)
    if shares != close["listedSharesAtClose"]:
        return base | {"status": "shareBasisUnreconciled"}
    x, paid_a = position(a, close["priceWon"], events, session)
    y, paid_b = position(waited, close["priceWon"], events, session)
    return base | {"status": "measuredResearchOnly", "commonCloseWon": close["priceWon"],
                   "immediateEndWon": round(x), "waitingEndWon": round(y),
                   "immediateDividendsWonBeforeTax": round(paid_a), "waitingDividendsWonBeforeTax": round(paid_b),
                   "immediateReturnBps": round((x / START_WON - 1) * BPS),
                   "waitingReturnBps": round((y / START_WON - 1) * BPS),
                   "waitingMinusImmediateBps": round((y - x) * BPS / START_WON)}


def report(book, as_of, evidence=None):
    through, initial = ledger.read(book)
    if through and through > as_of:
        raise ValueError("A future ledger cannot be used for this report")
    state = book.get("entryTimingComparison")
    pairs = timing.load(state, through, initial)
    proper, proof, proof_as_of = evidence_book(evidence, as_of)
    calendar = (state or {}).get("marketCalendar", {}) | proper
    snapshot_day = date.fromisoformat(state["asOf"]) if state else None
    if any(datetime.fromisoformat(r["checkedAt"]).date() > as_of for r in calendar.values()):
        raise ValueError("Calendar comes from after the report's date")
    rows = [compute(row, snapshot_day, as_of, calendar, proof.get(key), proof_as_of) for key, row in sorted(pairs.items())]
    measured = [r for r in rows if r["status"] == "measuredResearchOnly"]
    return {"schema": 1, "mode": MODE, "executionEnabled": False, "asOf": as_of.isoformat(),
            "initialCapitalWon": START_WON, "feeBpsPerSideAssumption": COST_BPS,
            "excludesTaxes": True, "cashInterestBps": 0, "reinvestsDividends": False,
            "caseCoverage": {"legacySignalBases": len(timing.earliest(initial.values())), "pairedCases": len(rows),
                             "matured": sum(r["horizonReached"] for r in rows), "measured": len(measured),
                             "measuredWithoutWaitingEntry": sum(r["waitingEndPosition"] == "cash" for r in measured),
                             "statusCounts": dict(Counter(r["status"] for r in rows))},
            "cases": rows}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ledger", type=Path, default=ROOT / "research/growth-first-entry-ledger.json")
    p.add_argument("--proof", type=Path)
    p.add_argument("--as-of", type=date.fromisoformat, required=True)
    args = p.parse_args()
    result = report(read(args.ledger), args.as_of, read(args.proof) if args.proof else None)
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
