"""Compare observed growth-quality preferences at equal historical discovery capacity."""

import argparse
from collections import Counter
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from compare_growth_selection_matched import (
    cohort_rows, earlier_issuer_rows, industry_groups, key, number, outcome, partition,
)


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "research/growth-selection-matched-2026-12-17.json"
METHODS = ("salesGrowthOnly", "operatingMarginOnly", "profitConversionPreferred", "consistentProfitConversionPreferred")


def profit_conversion(s):
    return (s["recentGrowth"] > 0 and number(s.get("recentOpGrowth")) and s["recentOpGrowth"] > 0 and
            s["recentOpGrowth"] >= s["recentGrowth"] and s["marginDelta"] >= 0)


def consistent_conversion(s):
    return profit_conversion(s) and s["annualGrowth"] > 0 and s["precedingGrowth"] > 0


def picks(rows):
    def rank(r, preference=None, field="recentGrowth"):
        return (-(int(preference(r["signals"])) if preference else 0), -r["signals"][field], r["code"], r["corp"])
    return {"salesGrowthOnly": min(rows, key=rank),
            "operatingMarginOnly": min(rows, key=lambda r: rank(r, field="recentOpMargin")),
            "profitConversionPreferred": min(rows, key=lambda r: rank(r, profit_conversion)),
            "consistentProfitConversionPreferred": min(rows, key=lambda r: rank(r, consistent_conversion))}


def percent(n, d):
    return round(100*n/d, 2) if d else None


def summarize(slots, outcomes):
    report = {}
    for method in METHODS:
        results, pairs = Counter(), Counter()
        for _, choices in slots:
            row, baseline = choices[method], choices["salesGrowthOnly"]
            a, b = outcomes[key(row)], outcomes[key(baseline)]
            results["unknown" if a is None else "hit" if a else "failure"] += 1
            if key(row) == key(baseline):
                pairs["sameIssuer"] += 1
            elif a is None or b is None:
                pairs["differentIssuerUnknownPair"] += 1
            elif a == b:
                pairs["differentIssuerSameOutcome"] += 1
            else:
                pairs["differentIssuerImproved" if a else "differentIssuerWorsened"] += 1
        n = len(slots)
        report[method] = {"picked": n, "hits": results["hit"], "knownFailures": results["failure"], "unknown": results["unknown"],
                          "observedHitPct": percent(results["hit"], n-results["unknown"]),
                          "hitBoundsPct": [percent(results["hit"], n), percent(results["hit"]+results["unknown"], n)],
                          "pairedAgainstSales": dict(pairs)}
    return report


def compare(rows, ratio=Fraction(2)):
    groups, unmatched = industry_groups(rows)
    slots, covered = [], set()
    available = Counter(unmatched.values())
    for group, cell in partition(groups, ratio):
        if len(cell) < 2:
            available["noSameGroupSizePeer"] += len(cell)
            continue
        slots.append((group, picks(cell)))
        covered.update(map(key, cell))
    outcomes = {key(r): y["hit"] if (y := outcome(r)) else None for r in rows}
    return {"maxRevenueRatio": float(ratio), "matchedSlots": len(slots), "matchedCandidates": len(covered),
            "outsideComparison": dict(available), "knownGrowthOutsideComparison": sum(v is True and k not in covered for k, v in outcomes.items()),
            "methods": summarize(slots, outcomes),
            "cohorts": {str(y): summarize([(g, p) for g, p in slots if g[0] == y], outcomes) for y in sorted({r["cohort"] for r in rows})}}


def load_previous_cohorts(paths, reference=REFERENCE):
    previous = json.loads(reference.read_bytes())
    expected = {v["cohort"]: v["sha256"] for v in previous["inputs"]}
    rows, sources = [], []
    for path in paths:
        raw_bytes = path.read_bytes()
        raw = json.loads(raw_bytes)
        digest = sha256(raw_bytes).hexdigest()
        if expected.get(raw["year"]) != digest or any(r["year"] == raw["year"] for r in sources):
            raise ValueError("Not the previously archived comparison cohort")
        accepted, rejected = cohort_rows(raw)
        rows.extend(accepted)
        sources.append({"year": raw["year"], "sha256": digest, "file": path.name, "accepted": len(accepted), "rejected": rejected})
    if {v["year"] for v in sources} != set(expected):
        raise ValueError("All previous cohorts must be included")
    return rows, sources


def research(paths, reference=REFERENCE):
    rows, sources = load_previous_cohorts(paths, reference)
    return {"schema": 1, "mode": "matchedGrowthQualityPreferenceResearch", "executionEnabled": False,
            "changesSelectionRules": False, "outcome": "both revenue and operating profit grow at least 10 percent CAGR over 3 years",
            "design": "one candidate per same cohort, market, archived industry, accounting scope and revenue-size cell; preference only, no abstention",
            "preferences": {"profitConversionPreferred": "positive sales and operating profit growth; profit growth at least sales growth; no margin deterioration",
                            "consistentProfitConversionPreferred": "profit conversion plus positive growth in both earlier annual periods"},
            "limitations": ["Previously studied cohorts, not independent out-of-sample validation", "Archived industry labels, not independently dated to every historical cutoff",
                            "Positive starting operating profit sample; no return or price evidence", "Unknown outcomes remain unknown"],
            "inputs": sources, "primary": compare(rows), "sizeSensitivity": [compare(rows, r) for r in (Fraction(3, 2), Fraction(3))],
            "firstIssuerSensitivity": compare(earlier_issuer_rows(rows))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohorts", nargs=3, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(research(args.cohorts), ensure_ascii=True, indent=2)
    if args.output is not None:
        args.output.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)


if __name__ == "__main__":
    main()
