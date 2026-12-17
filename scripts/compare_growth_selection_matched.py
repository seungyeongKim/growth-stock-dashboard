"""Compare three growth screens on archived Korean filing cohorts, without orders or prices."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
import math
from pathlib import Path
import re

from scan_market_growth import financial_track, passes_annual_screen
import growth_industry_archive as industry_archive


ACTIVE = {"verified", "profitLed", "salesImproving"}
METHODS = ("salesGrowthOnly", "operatingMarginOnly", "compositeFinancialGate")
SIGNALS = ("annualGrowth", "precedingGrowth", "annualOpMargin", "annualNetMargin", "recentGrowth",
           "recentOpMargin", "recentNetMargin", "marginDelta")
RATIOS = (Fraction(3, 2), Fraction(2), Fraction(3))
THRESHOLD = Decimal("1.10") ** 3
SOURCE = "https://github.com/seungyeongKim/growth-stock-dashboard/actions/runs/45557103694"


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def receipt_on_time(receipt, end, cutoff):
    if not isinstance(receipt, str) or not re.fullmatch(r"[0-9]{14}", receipt):
        return False
    try:
        return end <= date(int(receipt[:4]), int(receipt[4:6]), int(receipt[6:8])) <= cutoff
    except ValueError:
        return False


def current_track(signals):
    sales, preceding, op, net, recent_sales, recent_op, recent_net, margin_delta = (signals[k] for k in SIGNALS)
    if not passes_annual_screen(sales, preceding, op, net):
        return None
    return financial_track(sales, op, net, recent_sales, recent_op, recent_net, margin_delta, signals.get("recentOpGrowth"))


def outcome(row):
    """Only baseline and year-three results decide success; year one is not a filter."""
    base, end = row["base"], row.get("y3")
    year = row["cohort"] + 3
    if (not isinstance(end, dict) or not receipt_on_time(end.get("receipt"), date(year, 9, 30), date(year, 11, 20)) or
            not all(number(end.get(k)) for k in ("sales", "op")) or end["sales"] < 0):
        return None
    ratios = [Decimal(str(end[key])) / Decimal(str(base[key])) for key in ("sales", "op")]
    return {"hit": min(ratios) >= THRESHOLD, "receipt": end["receipt"],
            "salesCagrPct": round((float(ratios[0]) ** (1 / 3) - 1) * 100, 2),
            "operatingCagrPct": round((float(ratios[1]) ** (1 / 3) - 1) * 100, 2) if ratios[1] >= 0 else None}


def cohort_rows(raw):
    year = raw["year"]
    end, cutoff = date(year, 9, 30), date(year, 11, 20)
    if raw["cutoff"] != cutoff.isoformat():
        raise ValueError("unexpected historical Q3 decision date")
    seen, rows, rejected = set(), [], Counter()
    for row in raw["rows"]:
        corp, code, base, signals = (row[k] for k in ("corp", "code", "base", "signals"))
        if not re.fullmatch(r"[0-9]{8}", corp) or not re.fullmatch(r"[A-Z0-9]{6}", code) or corp in seen:
            raise ValueError(f"invalid or duplicate historical issuer: {year}")
        seen.add(corp)
        if not all(number(base.get(k)) and base[k] > 0 for k in ("sales", "op")):
            rejected["nonPositiveStartingRevenueOrProfit"] += 1
            continue
        if (not receipt_on_time(base.get("receipt"), end, cutoff) or
                not receipt_on_time(row.get("annualReceipt"), date(year - 1, 12, 31), cutoff)):
            rejected["pointInTimeBaselineReceiptUnbound"] += 1
            continue
        if not all(number(signals.get(k)) for k in SIGNALS) or (signals.get("recentOpGrowth") is not None and
                                                              not number(signals["recentOpGrowth"])):
            rejected["baselineSignalUnavailable"] += 1
            continue
        rows.append(row | {"cohort": year, "currentTrack": current_track(signals)})
    return rows, dict(rejected)


def key(row):
    return row["cohort"], row["corp"]


def industry_groups(rows):
    groups = defaultdict(list)
    unmatched = {}
    for row in rows:
        industry, source = row.get("industry"), row.get("industrySource")
        if (row.get("market") not in {"Y", "K"} or row.get("scope") not in {"CFS", "OFS"} or
                not isinstance(industry, str) or not industry.strip() or source not in {"KIND", "DART", "KIND_DATED", "WICS_DATED"}):
            unmatched[key(row)] = row.get("industryEvidenceStatus", "unconfirmedGroup") if not industry else "unconfirmedGroup"
        else:
            groups[row["cohort"], row["market"], source, industry.strip(), row["scope"]].append(row)
    return groups, unmatched


def partition(groups, ratio):
    for group, members in sorted(groups.items()):
        cell, minimum = [], None
        for row in sorted(members, key=lambda r: (r["base"]["sales"], r["code"], r["corp"])):
            size = Decimal(str(row["base"]["sales"]))
            if cell and size * ratio.denominator > minimum * ratio.numerator:
                yield group, cell
                cell = []
            if not cell:
                minimum = size
            cell.append(row)
        if cell:
            yield group, cell


def select(rows):
    composite = [r for r in rows if r["currentTrack"] in ACTIVE]
    slots = len(composite)
    if not 0 < slots < len(rows):
        return None

    def top(signal):
        return sorted(rows, key=lambda r: (-r["signals"][signal], r["code"], r["corp"]))[:slots]

    return dict(zip(METHODS, (top("recentGrowth"), top("recentOpMargin"), composite), strict=True))


def rate(n, d):
    return round(n * 100 / d, 2) if d else None


def results(selected, in_cells, known):
    hit_keys = {k for k, val in known.items() if val is True}
    local_hits = hit_keys & in_cells
    report = {}
    for name, keys in selected.items():
        found = len(keys & hit_keys)
        unknown = sum(known[k] is None for k in keys)
        n = len(keys)
        report[name] = {"selected": n, "hits": found, "knownFailures": n - unknown - found, "unknown": unknown,
                        "precisionObservedPct": rate(found, n - unknown),
                        "precisionBoundsPct": [rate(found, n), rate(found + unknown, n)],
                        "missedKnownInMatchedPool": len(local_hits - keys), "recallMatchedPct": rate(found, len(local_hits)),
                        "missedKnownInAnalysedCohorts": len(hit_keys - keys)}
    return report


def compare(rows, ratio=Fraction(2), *, details=False):
    selected = {m: set() for m in METHODS}
    in_cells, cells = set(), []
    groups, unpaired = industry_groups(rows)
    for group, cell in partition(groups, ratio):
        picks = select(cell)
        if picks is None:
            reason = "noCompositePass" if not any(r["currentTrack"] in ACTIVE for r in cell) else "noEligibleSizePeerOutsideComposite"
            unpaired.update({key(r): reason for r in cell})
            continue
        size = [r["base"]["sales"] for r in cell]
        in_cells.update(map(key, cell))
        for method, picks_for_method in picks.items():
            selected[method].update(map(key, picks_for_method))
        if details:
            cells.append({"cohort": group[0], "market": group[1], "industrySource": group[2], "industry": group[3],
                          "scope": group[4], "candidateCount": len(cell), "maxRevenueRatio": round(max(size) / min(size), 4),
                          "picks": {m: [r["code"] for r in items] for m, items in picks.items()}})
    measured = {key(r): outcome(r) for r in rows}
    known = {k: item["hit"] if item is not None else None for k, item in measured.items()}
    found_by = Counter()
    missed_reasons = Counter()
    material = []
    for row in sorted(rows, key=lambda r: (r["cohort"], r["code"])):
        identity = key(row)
        if known[identity] is not True:
            continue
        methods = [method for method in METHODS if identity in selected[method]]
        if identity in in_cells:
            found_by["+".join(methods) or "none"] += 1
        else:
            missed_reasons[unpaired[identity]] += 1
        if details:
            material.append({k: row[k] for k in ("cohort", "code", "name", "industry", "currentTrack")} |
                            {"matched": identity in in_cells, "notMatchedReason": unpaired.get(identity),
                             "selectedBy": methods, "baselineReceipt": row["base"]["receipt"],
                             "baselineSalesGrowthPct": row["signals"]["recentGrowth"],
                             "baselineOperatingMarginPct": row["signals"]["recentOpMargin"],
                             "year3": measured[identity]})
    report = {"maxRevenueRatio": float(ratio), "matchedCandidates": len(in_cells),
              "matchedKnownWinners": sum(known[k] is True for k in in_cells), "matchedUnknownOutcomes": sum(known[k] is None for k in in_cells),
              "knownWinnersOutsideComparison": dict(missed_reasons), "matchedWinnerOverlap": dict(found_by),
              "methods": results(selected, in_cells, known), "cohorts": []}
    for year in sorted({r["cohort"] for r in rows}):
        comparable = {k for k in in_cells if k[0] == year}
        observed = {k: v for k, v in known.items() if k[0] == year}
        report["cohorts"].append({"year": year, "analysed": len(observed), "matchedCandidates": len(comparable),
                                  "methods": results({m: ks & comparable for m, ks in selected.items()}, comparable, observed)})
    return report | ({"cells": cells, "knownWinners": material} if details else {})


def earlier_issuer_rows(rows):
    kept = {}
    for row in sorted(rows, key=key):
        kept.setdefault(row["corp"], row)
    return list(kept.values())


def dated_industries(rows, cutoff, directory):
    day = date.fromisoformat(cutoff)
    path = directory / f"{day}.json"
    snapshot = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    classified = industry_archive.validate(snapshot, day) if snapshot is not None else None
    status, updated = Counter(), []
    for row in rows:
        label, reason = industry_archive.attribution(classified, row)
        status[reason] += 1
        updated.append(row | {"industry": label, "industrySource": "KIND_DATED" if label else None,
                              "industryEvidenceStatus": reason})
    return updated, {"status": "available" if snapshot is not None else "cutoffSnapshotMissing",
                     "snapshotSha256": snapshot["snapshotSha256"] if snapshot is not None else None,
                     "issuerCounts": dict(status)}


def evaluate(paths, *, industry_archives=None):
    rows, inputs, years = [], [], set()
    for path in paths:
        data = path.read_bytes()
        raw = json.loads(data)
        accepted, rejected = cohort_rows(raw)
        if raw["year"] in years:
            raise ValueError("duplicate cohort year")
        years.add(raw["year"])
        evidence = None
        if industry_archives is not None:
            accepted, evidence = dated_industries(accepted, raw["cutoff"], industry_archives)
        rows.extend(accepted)
        inputs.append({"cohort": raw["year"], "file": path.name, "sha256": sha256(data).hexdigest(),
                       "cutoff": raw["cutoff"], "originalSampled": raw["sampled"], "archivedRows": len(raw["rows"]),
                       "archivedExclusions": raw["counts"], "rejectedHere": rejected} |
                      ({"industryEvidence": evidence} if evidence is not None else {}))
    if not rows:
        raise ValueError("no audited historical filing inputs")
    measured = [outcome(row) for row in rows]
    industry_mode = "datedKindRequired" if industry_archives is not None else "collectionTimeIndustryExploratory"
    industry_limit = ("Only an exact-cutoff KIND observation with matching issuer and market can assign industry. Missing cohorts are not compared."
                      if industry_archives is not None else
                      "Archived industry is attributed at collection, not independently verified as of the historical date.")
    return {"mode": "historicalMatchedFinancialScreensResearchOnly", "executionEnabled": False, "sourceRun": SOURCE,
            "industryMode": industry_mode,
            "outcomeRule": "Both baseline-to-year-three revenue and operating profit CAGR at least 10%; no year-one filter.",
            "design": "Exact cohort, board, archived industry/source and CFS/OFS; ascending baseline Q3 revenue partition; equal slots equal to composite passes in each cell with an outside candidate; overlapping picks allowed.",
            "limits": [industry_limit,
                       "Tests the current financial gate only, not PER, volume ranking, price caps, or returns.",
                       "Archive excludes initially loss-making issuers and the cohorts were previously inspected; not confirmatory."],
            "inputs": sorted(inputs, key=lambda x: x["cohort"]), "analysed": len(rows),
            "uniqueIssuers": len({r["corp"] for r in rows}), "unknownOutcomes": measured.count(None),
            "knownWinners": sum(bool(o and o["hit"]) for o in measured),
            "archivedTrackDisagreements": sum((r["currentTrack"] or "comparison") != r["track"] for r in rows),
            "primary": compare(rows, details=True),
            "sizeSensitivity": [compare(rows, ratio) for ratio in RATIOS if ratio != 2],
            "issuerSensitivity": compare(earlier_issuer_rows(rows))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohorts", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--industry-archives", type=Path,
                        help="Strict mode: require KIND evidence from the exact cutoff date; never substitute a later label")
    args = parser.parse_args()
    if args.industry_archives is not None and not args.industry_archives.is_dir():
        parser.error("--industry-archives must be an existing directory")
    report = evaluate(args.cohorts, industry_archives=args.industry_archives)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(json.dumps({"matched": report["primary"]["matchedCandidates"], "results": report["primary"]["methods"],
                      "executionEnabled": False}))


if __name__ == "__main__":
    main()
