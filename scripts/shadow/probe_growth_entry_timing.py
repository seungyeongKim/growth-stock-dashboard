"""Replay one dated price comparison without editing the ledger or publishing."""

from datetime import datetime, timedelta
import importlib
import json
import subprocess

import growth_entry_timing as timing
import growth_first_entry as entry
import growth_krx_calendar as krx
import growth_regular_close as regular


def main():
    publisher = importlib.import_module("publish-growth-review")
    revision = "1933aa4c23268d94ac27d7cf4ddf2455de9acabe"
    feed = json.loads(subprocess.check_output(
        ["git", "show", f"{revision}:data/daily-valuation-review.json"], cwd=publisher.ROOT))
    code, board = "005690", "KOSPI"
    row = {"code": code, "market": board}
    observed = datetime.fromisoformat(feed["observedAt"])
    captured = datetime.fromisoformat(feed.get("collectedAt") or feed["observedAt"])
    if feed["executionEnabled"] is not False or observed.date().isoformat() != "2026-12-15":
        raise ValueError("Unexpected replay source")
    mark = regular.inspect_historical(row, observed)
    case = entry.freeze(code, feed["companies"][code], board, mark, observed, captured)
    if case is None:
        raise ValueError("Historical close did not verify the archived comparison anchor")
    roster, pairs, quote_status = {code: row}, {}, {}
    calendar = {str(observed.year): krx.fetch(observed.year, datetime.now(regular.KST))}
    for offset in range(3):
        session = observed + timedelta(days=offset)
        quotes = {code: regular.inspect_historical(row, session)} if offset else {code: mark}
        quote_status[session.date().isoformat()] = quotes[code].get("status")
        pairs = timing.update(pairs, [case], roster, quotes, session, calendar=calendar)
    report = timing.serialize(pairs, session.date().isoformat(), calendar)
    timing.load(report, session.date(), {case["caseId"]: case})
    [comparison] = timing.preview(report)["recent"]
    if (comparison["immediate"]["state"] != "observedOpen" or comparison["waitForCeiling"]["state"] != "waiting" or
            comparison["waitForCeiling"]["unverifiedCalendarDays"] or
            comparison["waitForCeiling"]["missingTradingDayQuotes"] != int(quote_status[session.date().isoformat()] != "closeObserved")):
        raise ValueError("Expected a verified first opening and separately classified second-day quote coverage")
    print(json.dumps({"stage": "realHistoricalEntryTiming", "comparison": comparison,
                      "quoteStatus": quote_status,
                      "executionEnabled": False, "publishesData": False, "performanceMeasured": False}), flush=True)


if __name__ == "__main__":
    main()
