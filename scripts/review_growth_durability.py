"""Historical reference for reported growth over 3, 5 and 10 years; not a valuation forecast."""

import argparse
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from compare_growth_selection_matched import ACTIVE, earlier_issuer_rows, number, receipt_on_time
from growth_selection_audit import digest
from review_growth_quality_preference import load_previous_cohorts


HORIZONS = (3, 5, 10)
RATES = (0, 5, 10, 20, 30)
END_YEAR = 2026


def endpoint(row, years):
    year = row["cohort"] + years
    point = row.get(f"y{years}")
    if (not isinstance(point, dict) or not receipt_on_time(point.get("receipt"), date(year, 9, 30), date(year, 11, 20)) or
            not all(number(point.get(k)) for k in ("sales", "op")) or point["sales"] < 0):
        return None
    return point


def attained(base, end, years, rate):
    if not end or not all(number(base.get(k)) and base[k] > 0 for k in ("sales", "op")):
        return None
    multiple = (1+Decimal(rate)/100)**years
    return all(Decimal(str(end[k])) >= Decimal(str(base[k]))*multiple for k in ("sales", "op"))


def percent(n, d):
    return round(100*n/d, 2) if d else None


def distribution(rows, years):
    due = [r for r in rows if r["cohort"] + years <= END_YEAR]
    endpoints = [(r, endpoint(r, years)) for r in due]
    known = [(r, end) for r, end in endpoints if end is not None]
    missing = len(due)-len(known)
    success = {}
    for rate in RATES:
        hits = sum(attained(r["base"], end, years, rate) is True for r, end in known)
        success[str(rate)] = {"hits": hits, "observedPct": percent(hits, len(known)),
                              "boundsPct": [percent(hits, len(due)), percent(hits+missing, len(due))]}
    return {"eligible": len(due), "known": len(known), "unknown": missing, "jointAnnualGrowthThresholdsPct": success}


def continued_after_three(rows, years):
    due = [r for r in rows if r["cohort"]+years <= END_YEAR]
    initial = [(r, endpoint(r, 3)) for r in due]
    winners = [(r, end) for r, end in initial if attained(r["base"], end, 3, 10) is True]
    later = [(start, endpoint(r, years)) for r, start in winners]
    known = [(start, end) for start, end in later if end is not None]
    result = {"eligibleInitialCohort": len(due), "initialThreeYearUnknown": sum(end is None for _, end in initial),
              "initialThreeYearGrowthWinners": len(winners), "laterKnown": len(known), "laterUnknown": len(winners)-len(known)}
    measured = {}
    for rate in (0, 5, 10):
        hits = sum(attained(start, end, years-3, rate) is True for start, end in known)
        measured[str(rate)] = {"hits": hits, "observedPct": percent(hits, len(known)),
                               "boundsPct": [percent(hits, len(winners)), percent(hits+len(winners)-len(known), len(winners))]}
    result["growthDuringRemainingYears"] = measured
    return result


def describe(rows):
    groups = {"allPositiveStartingProfit": rows, "activeScreen": [r for r in rows if r["currentTrack"] in ACTIVE]}
    groups |= {track: [r for r in rows if r["currentTrack"] == track] for track in sorted(ACTIVE)}
    return {name: {"cohortObservations": len(group), "horizons": {str(y): distribution(group, y) for y in HORIZONS},
                   "continuedAfterThreeYearSuccess": {str(y): continued_after_three(group, y) for y in (5, 10)}}
            for name, group in groups.items()}


def peer_coverage(rows, scan, audit, review):
    """Only assess availability of comparable reported growth, never infer a terminal PER."""
    if (review.get("asOf") != "2026-12-17" or review.get("mode") != "dailyCollection" or review.get("executionEnabled") is not False or
            audit.get("executionEnabled") is not False or audit.get("scanAt") != scan.get("updatedAt") or
            audit.get("scanSha256") != digest(scan) or audit.get("auditSha256") != digest({k: v for k, v in audit.items() if k != "auditSha256"})):
        raise ValueError("Expected the original dated scan and review")
    results = {}
    for code, r in review["companies"].items():
        if r.get("status") != "calculated":
            continue
        trace = audit["rows"].get(code) or {}
        base = trace.get("rankBaseline") or {}
        ledger = r.get("filingEvidenceLedger") or {}
        receipt = ((ledger.get("topics") or {}).get("dilution") or {}).get("cbBaseline", {}).get("receipt")
        market = {"KOSPI": "Y", "KOSDAQ": "K"}.get(trace.get("market"))
        sales = base.get("salesWon")
        if (not market or trace.get("scope") != ledger.get("scope") or base.get("scope") != ledger.get("scope") or
                base.get("receipt") != receipt or not receipt or base.get("periodEnd") != ledger.get("periodEnd") or
                not isinstance(trace.get("industry"), str) or not trace["industry"] or not number(sales) or sales <= 0):
            continue
        peers = [p for p in rows if p.get("industry") == trace["industry"] and p.get("market") == market and
                 p.get("scope") == trace["scope"] and p.get("industrySource") in {"KIND", "DART"} and sales/2 <= p["base"]["sales"] <= sales*2]
        results[code] = {"name": r["name"], "receipt": receipt, "scope": trace["scope"], "industryLabel": trace["industry"],
                         "market": trace["market"], "currentYtdSalesWon": sales, "matchedHistoricalObservations": len(peers),
                         "reportedGrowthReference": distribution(peers, 3), "supportsSpecificTerminalMultiple": False}
    return {"sameArchivedIndustryMarketScopeRevenueWithinFactorTwo": results,
            "scanAt": scan["updatedAt"], "scanAuditSha256": audit["auditSha256"], "labelsNotIndependentlyHistorical": True}


def research(paths, *, peer_inputs=None):
    rows, sources = load_previous_cohorts(paths)
    report = {"schema": 1, "mode": "historicalReportedGrowthDurabilityReference", "asOf": "2026-12-17",
            "executionEnabled": False, "changesValuation": False, "changesSelectionRules": False,
            "metric": "Both reported revenue and operating profit annualized growth; not normalized owner earnings or cash",
            "selectionBasis": "Original comparable positive-starting-profit cohorts and current discovery routes reconstructed as previously validated",
            "limitations": ["Same previously studied cohorts; no independent out-of-sample validation",
                            "10-year endpoint exists only for the 2016 cohort", "Unknown endpoints are not counted as failures or successes",
                            "No normalized earnings, cash, split-adjusted prices or comparable terminal valuation multiples in this study"],
            "inputs": sources, "primary": describe(rows), "firstIssuerSensitivity": describe(earlier_issuer_rows(rows)),
            "cohorts": {str(y): describe([r for r in rows if r["cohort"] == y]) for y in sorted({r["cohort"] for r in rows})}}
    if peer_inputs is not None:
        report["pricedIssuerPeerCoverage"] = peer_coverage(rows, *peer_inputs)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohorts", nargs=3, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--peer-inputs", nargs=3, type=Path, metavar=("SCAN", "AUDIT", "REVIEW"))
    args = parser.parse_args()
    peer = [json.loads(p.read_bytes()) for p in args.peer_inputs] if args.peer_inputs else None
    result = json.dumps(research(args.cohorts, peer_inputs=peer), ensure_ascii=True, indent=2)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)


if __name__ == "__main__":
    main()
