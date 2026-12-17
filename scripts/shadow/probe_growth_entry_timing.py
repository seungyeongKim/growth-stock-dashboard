"""Replay one dated price comparison without editing the ledger or publishing."""

from datetime import datetime, timedelta
import importlib
import json
import subprocess

import growth_entry_timing as timing
import growth_first_entry as entry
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
    roster, pairs = {code: row}, {}
    for offset in range(3):
        session = observed + timedelta(days=offset)
        quotes = {code: regular.inspect_historical(row, session)} if offset else {code: mark}
        pairs = timing.update(pairs, [case], roster, quotes, session)
    report = timing.serialize(pairs, session.date().isoformat())
    timing.load(report, session.date(), {case["caseId"]: case})
    [comparison] = timing.preview(report)["recent"]
    if (comparison["immediate"]["state"] != "observedOpen" or
            comparison["waitForCeiling"] != {"state": "waiting", "unverifiedWeekdays": 0}):
        raise ValueError("Expected two verified sessions above the frozen ceiling")
    print(json.dumps({"stage": "realHistoricalEntryTiming", "comparison": comparison,
                      "executionEnabled": False, "publishesData": False, "performanceMeasured": False}), flush=True)


if __name__ == "__main__":
    main()
