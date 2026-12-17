"""Verify reserved note continuation with yesterday's published state and a real original."""

import argparse
from datetime import date
import importlib
import json
import os
from pathlib import Path

import growth_note_progress as notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--session", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    publisher = importlib.import_module("publish-growth-review")
    scan, filings = publisher.scan, publisher.filings
    day = args.session.isoformat()
    previous = json.loads(args.baseline.read_text(encoding="utf-8"))
    if previous["asOf"] >= day:
        parser.error("a prior-session published checkpoint is required")
    key = os.environ.get("DART_API_KEY") or os.environ.get("OPENDART_API_KEY")
    if not key:
        parser.error("OpenDART credential unavailable")
    code, corp = "000660", "00164779"
    annual_year, interim = scan.period_plan(args.session)
    annual = scan.fetch_financials(key, [corp], annual_year, "11011")
    recent = scan.fetch_financials(key, [corp], *interim[:2]) if interim else {}
    metrics = publisher.paper.shadow.metrics(annual.get(code, {}), recent.get(code, {}), interim, args.session)[0]["metrics"]
    ledger, updates = notes.load(previous), {}
    fetcher = filings.fetch_original_native if os.environ.get("GITHUB_ACTIONS") == "true" else None
    checked = notes.resume_reserved(previous, {code: {"dartCorpCode": corp, "metrics": metrics}}, updates, ledger, day,
        lambda receipt: filings.fetch_original(receipt, args.session.strftime("%Y%m%d"), scan, key, fetcher=fetcher))
    sealed = notes.seal(ledger, day)
    continuity = notes.continuity(previous, updates, sealed, set(), day)
    print(json.dumps({"stage": "reservedContinuationVerification", "baseline": previous["asOf"],
                      "diagnosticOnly": True, "executionEnabled": False, "result": checked, "states": continuity["states"]}))
    if checked.get("state") != "resumed" or continuity["states"].get("resumed") != 1:
        raise SystemExit("No real prior checkpoint was successfully advanced")


if __name__ == "__main__":
    main()
