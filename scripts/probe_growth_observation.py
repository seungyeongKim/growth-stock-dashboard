"""Read a small real-market observation sample without publishing any data."""

import argparse
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path

import growth_observation_lanes as observation
import scan_market_growth as scan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(scan.ROOT.resolve()):
        parser.error("write the diagnostic outside the publishing checkout")
    key = os.getenv("DART_API_KEY") or os.getenv("OPENDART_API_KEY")
    if not key:
        raise SystemExit("OpenDART credential unavailable")
    now = datetime.now(scan.KST)
    annual_year, interim = scan.period_plan(now.date())
    mapping = scan.filing_codes(key, annual_year, interim, now.date())
    markets = scan.try_kind()
    if not markets:
        raise ValueError("authenticated industry labels unavailable from KIND")
    groups = defaultdict(list)
    for board, names in markets.items():
        for code, row in names.items():
            if code in mapping and not row.get("excluded") and row.get("industry"):
                groups[board, row["industry"]].append(code)
    chosen = [c for _, codes in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))[:6]
              for c in sorted(codes, key=lambda code: sha256(code.encode()).digest())[:18]]
    roster = {c: row for group in markets.values() for c, row in group.items() if c in chosen}
    annual = scan.fetch_financials(key, [mapping[c] for c in chosen], annual_year, "11011")
    report = observation.collect(roster, mapping, annual, {}, annual_year, interim, now, {},
                                 lambda codes, year, form: scan.fetch_financials(key, codes, year, form), scan.financial_screen)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(json.dumps({"slotsPerRoute": report["slotsPerRoute"], "executionEnabled": False, "coverage": report["coverage"],
                      "selectedOutsideComposite": {route: sum(report["companies"][r["code"]]["compositeStatus"] in {"annualFail", "recentFail"}
                                                              for r in rows) for route, rows in report["routes"].items()}}))
    if not report["slotsPerRoute"]:
        raise ValueError("no comparable live observation cell")


if __name__ == "__main__":
    main()
