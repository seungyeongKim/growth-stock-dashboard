"""Read-only backcheck of conditional growth paths against retained same-period results."""

import argparse
from collections import defaultdict
from datetime import date
from fractions import Fraction
import json
from pathlib import Path
from statistics import median
import subprocess

import growth_business_drivers as drivers
import growth_issuer_sector_reference as reference
import growth_auto_review as auto
import growth_joint_requirements as joint
from growth_momentum import receipt_day
from replay_growth_driver_quality import point, archived_valuation

ROOT = Path(__file__).resolve().parents[2]


def outcome(before, current, after):
    # Same-period year-on-year growth is known at the decision date; never fit
    # the starting sales path or margin to the future endpoint.
    scale = Fraction(current["salesWon"], before["salesWon"])**3
    sales = current["salesWon"] * scale
    flat_margin_op = current["operatingWon"] * scale
    repeated_profit_op = current["operatingWon"] * Fraction(current["operatingWon"], before["operatingWon"])**3
    actual_sales, actual_op = after["salesWon"], after["operatingWon"]
    margin_held = actual_op * current["salesWon"] >= current["operatingWon"] * actual_sales
    sales_met = actual_sales >= sales
    return {
        "repeatedSalesGrowthMet": sales_met, "startingMarginHeld": margin_held,
        "bothConditionsMet": sales_met and margin_held, "flatMarginOperatingTargetMet": actual_op >= flat_margin_op,
        "repeatedOperatingGrowthTargetMet": actual_op >= repeated_profit_op, "nonPositiveOperating": actual_op <= 0,
        "flatMarginAbsoluteErrorPct": float(abs(flat_margin_op / actual_op - 1)*100) if actual_op > 0 else None,
        "repeatedOperatingAbsoluteErrorPct": float(abs(repeated_profit_op / actual_op - 1)*100) if actual_op > 0 else None,
    }


def summarize(cases):
    measured = [r for r in cases if r["outcome"] is not None]
    vals = [r["outcome"] for r in measured]
    out = {"eligibleMatureStarts": len(cases), "verifiedEndpoints": len(vals), "missingEndpoints": len(cases)-len(vals)}
    for key in ("repeatedSalesGrowthMet", "startingMarginHeld", "bothConditionsMet", "flatMarginOperatingTargetMet",
                "repeatedOperatingGrowthTargetMet", "nonPositiveOperating"):
        out[key] = sum(v[key] for v in vals)
    for key in ("flatMarginAbsoluteErrorPct", "repeatedOperatingAbsoluteErrorPct"):
        errors = [v[key] for v in vals if v[key] is not None]
        out["median" + key[0].upper() + key[1:]] = round(median(errors), 2) if errors else None
    return out


def historical(report):
    if not reference.valid(report, report.get("asOf")):
        raise ValueError("Unverified retained report")
    groups = defaultdict(list)
    for issuer, row in sorted(report["issuerHistories"].items()):
        if reference.summarize_history(row, row["corp"], row["scope"]) is None:
            continue
        ys = {}
        for v in row["points"]:
            filed = receipt_day(v.get("receipt"))
            if (filed and date(v["year"], 9, 30) <= filed < date.fromisoformat(report["asOf"]) and
                    (amounts := point(v)) is not None):
                ys[v["year"]] = amounts
        for year, current in sorted(ys.items()):
            # The retained archive ends in 2026; exclude unmatured horizons.
            if year + 3 > 2026 or year-1 not in ys:
                continue
            previous = ys[year-1]
            split = drivers.operating_split(current, previous)
            if not split or split["classification"] not in {"salesLed", "marginLed"}:
                continue
            future = ys.get(year+3)
            result = outcome(previous, current, future) if future and future["salesWon"] > 0 else None
            groups[row["corp"]].append({"issuer": issuer, "year": year, "driver": split["classification"], "outcome": result})
    rows = [v for group in groups.values() for v in group]
    # Use the first mature start, including missing outcomes. Do not choose the
    # first successful or observable case after looking at the endpoint.
    first = [min(group, key=lambda r: (r["year"], r["issuer"])) for group in groups.values()]
    return {"basis": "reportedSameNineMonthOperatingPaths", "forecastVerified": False,
            "all": summarize(rows), "firstPerCorporation": summarize(first),
            "byDriver": {k: summarize([r for r in rows if r["driver"] == k]) for k in ("salesLed", "marginLed")},
            "byEntryYear": {str(y): summarize([r for r in rows if r["year"] == y]) for y in sorted({r["year"] for r in rows})}}


def observed(feed):
    if feed.get("executionEnabled") is not False or feed.get("mode") != "dailyCollection":
        raise ValueError("Expected dated published observations")
    rows = {}
    for code, row in feed["companies"].items():
        audit = (row.get("discovery") or {}).get("automaticReview") or {}
        cash = auto.cash_trend(audit)
        q = (row.get("thesisReview") or {}).get("quarterMomentum") or {}
        if (not cash or q.get("basis") != "reconciledReportedQuarterAndCumulativeApi" or
                q.get("usedForValuation") is not False):
            continue
        ytd = q["yearToDate"]
        bridge = drivers.operating_split(ytd["current"], ytd["prior"])
        reported = {k: q[k] for k in ("scope", "periodEnd", "recentReceipt", "priorReceipt")}
        reported.update(basis="reportedYtdOperatingBridge", usedForValuation=False, organicGrowthVerified=False, operating=bridge)
        if value := joint.observed_cash_alignment(reported, cash):
            rows[code] = {"name": row["name"], "publishedStatus": row["status"], "alignment": value,
                          "reportedCash": {k: v["cashAfterInvestmentAndFinancingLeaseWon"] for k, v in cash["periods"].items()}}
    return {"asOf": feed["asOf"], "companies": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--valuation-archive", type=Path)
    parser.add_argument("--feed-revision", default="4bd2c7f")
    args = parser.parse_args()
    output = {"executionEnabled": False, "changesValuation": False, "changesSelection": False,
              "historical": historical(reference.load()),
              "observed": observed(json.loads(subprocess.check_output(
                  ["git", "show", f"{args.feed_revision}:data/daily-valuation-review.json"], cwd=ROOT)))}
    if args.valuation_archive:
        a = archived_valuation(args.valuation_archive)
        j = a["pamcell"]["conditional"]["jointEarningsCashRequirement"]
        output["archivedPamcell"] = {"asOf": a["asOf"], "reviewCeilingWon": a["reviewCeilingWon"],
                                     "sourceStateSha256": a["sourceStateSha256"], "jointRequirement": j}
    print(json.dumps(output, ensure_ascii=True))


if __name__ == "__main__":
    main()
