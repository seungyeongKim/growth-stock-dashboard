"""Replay existing conditional growth/multiple assumptions and first-year warning evidence."""

import argparse
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from compare_growth_selection_matched import ACTIVE
from review_growth_assumption_basis import research as eps_research, EPS_FACTOR, YEARS, model_entry, price_target_met, achieved_eps
from review_growth_durability import endpoint, attained
from review_growth_quality_preference import load_previous_cohorts


ROOT = Path(__file__).resolve().parents[1]
# Existing review assumptions plus the two already-disclosed downside stresses.
CASES = ((0, 12), (5, 15), (-10, 12), (-20, 12))


def ratio(a, b):
    return Decimal(str(a))/Decimal(str(b))


def error_for(row, growth, multiple):
    forecast = Decimal(str(row["entryEps9m"]))/EPS_FACTOR*(1+Decimal(growth)/100)**YEARS*multiple
    actual = Decimal(str(row["exitCloseWon"]))
    earnings_ratio = ratio(row["exitEps9m"], row["entryEps9m"])/(1+Decimal(growth)/100)**YEARS
    multiple_ratio = actual*EPS_FACTOR/Decimal(str(row["exitEps9m"]))/multiple if row["exitEps9m"] > 0 else None
    return {"year": row["year"], "code": row["code"], "forecastTerminalPriceProxyWon": float(round(forecast, 2)),
            "actualExitPriceWon": row["exitCloseWon"], "actualToForecastRatio": float(round(actual/forecast, 6)),
            "absolutePercentErrorRelativeToActual": float(round(abs(forecast/actual-1)*100, 6)),
            "realizedToAssumedEarningsRatio": float(round(earnings_ratio, 6)),
            "observedToAssumedMultipleRatio": float(round(multiple_ratio, 6)) if multiple_ratio is not None else None,
            "nonPositiveExitEps": row["exitEps9m"] <= 0, "actualAtOrAboveForecast": actual >= forecast,
            "entryGatePassed": row["entryOpenWon"] <= model_entry(row, growth, multiple),
            "priceOnlyReturnTargetMet": price_target_met(row)}


def scenario(rows, growth, multiple):
    cases = [error_for(r, growth, multiple) for r in rows]
    n = len(cases)
    selected = [c for c in cases if c["entryGatePassed"]]
    return {"growthPct": growth, "multiple": multiple, "measured": n,
            "actualAtOrAboveForecast": sum(c["actualAtOrAboveForecast"] for c in cases),
            "medianActualToForecastRatio": median(c["actualToForecastRatio"] for c in cases) if n else None,
            "medianAbsolutePercentErrorRelativeToActual": median(c["absolutePercentErrorRelativeToActual"] for c in cases) if n else None,
            "nonPositiveExitEps": sum(c["nonPositiveExitEps"] for c in cases),
            "entryGatePicked": len(selected), "pickedPriceTargetMet": sum(c["priceOnlyReturnTargetMet"] for c in selected), "rows": cases}


def warning(row):
    first = endpoint(row, 1)
    if first is None:
        return "firstYearUnverified"
    if first["op"] <= 0:
        return "nonPositiveOperatingProfit"
    if first["op"] < row["base"]["op"]:
        return "operatingProfitDeclined"
    if first["sales"] > row["base"]["sales"] and first["op"] > row["base"]["op"]:
        return "bothIncreased"
    return "otherNoBothIncrease"


def warnings(rows, paired):
    groups = defaultdict(list)
    for row in rows:
        groups[warning(row)].append(row)
    answer = {}
    for name, members in sorted(groups.items()):
        growth = [attained(r["base"], endpoint(r, 3), 3, 10) for r in members]
        known = [r for r in growth if r is not None]
        eps = [paired[(r["cohort"], r["corp"], r["scope"])] for r in members if (r["cohort"], r["corp"], r["scope"]) in paired]
        answer[name] = {"n": len(members), "knownYearThreeGrowth": len(known), "yearThreeJoint10PctGrowth": sum(known),
                        "pairedEpsAndPrice": len(eps), "yearThreeEps5PctGrowth": sum(achieved_eps(r, 5) for r in eps),
                        "priceOnlyReturnTargetMet": sum(price_target_met(r) for r in eps)}
    return answer


def research(archive):
    frozen = ROOT/"research/growth-assumption-basis-2026-12-17.json"
    bound = json.loads(frozen.read_bytes())
    if eps_research(archive) != bound:
        raise ValueError("Original EPS and price replay changed")
    rows, sources = load_previous_cohorts([archive/f"long-growth-45557103694/{y}/cohort-{y}.json" for y in (2016,2019,2021)])
    eps = bound["rows"]
    paired = {(r["year"], r["corp"], r["scope"]): r for r in eps}
    active = [r for r in rows if r["currentTrack"] in ACTIVE]
    return {"schema": 1, "mode": "archivedConditionalPriceErrorAndFirstYearWarning", "asOf": "2026-12-20",
            "executionEnabled": False, "changesValuation": False, "changesSelectionRules": False,
            "epsReferenceSha256": sha256(frozen.read_bytes()).hexdigest(), "sources": sources,
            "plannedEpsPriceCases": 64, "measuredEpsPriceCases": len(eps),
            "scenarios": [scenario(eps, g, m) for g,m in CASES],
            "firstYearWarning": {"allPositiveStartingProfit": warnings(rows, paired), "activeScreen": warnings(active, paired),
                                 "cohorts": {str(y): warnings([r for r in rows if r["cohort"] == y], paired) for y in (2016,2019,2021)}},
            "limitations": ["Nine-month basic EPS annualized proxy, not normalized/diluted earnings", "Predicted gross terminal price compared with observed raw close, not intrinsic fair value",
                            "Same previously studied cohorts, not independent validation", "First-year warning is diagnostic, not a simulated sale or automatic valuation revision",
                            "Unpaired endpoints remain unknown and negative EPS do not have a meaningful multiple"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(research(args.archive), ensure_ascii=True, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
