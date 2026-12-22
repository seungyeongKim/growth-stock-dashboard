"""Recheck the sales/margin bridge on retained reports; no live data or price approvals."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import importlib
import json
from math import isfinite
from pathlib import Path

import growth_business_drivers as drivers
import growth_issuer_sector_reference as reference


ROOT = Path(__file__).resolve().parents[2]


def point(row):
    amounts = (row.get("salesWon"), row.get("operatingWon"))
    if not all(type(n) in (float, int) and isfinite(n) and abs(n) < 2**53 and int(n) == n for n in amounts):
        return None
    return {"salesWon": int(amounts[0]), "operatingWon": int(amounts[1])}


def historical(report):
    if not isinstance(report, dict) or not reference.valid(report, report.get("asOf")):
        raise ValueError("Unverified archival basis")
    groups = defaultdict(Counter)
    issuers = set()
    for key, row in report["issuerHistories"].items():
        if reference.summarize_history(row, row.get("corp"), row.get("scope")) is None:
            continue
        points = {v["year"]: point(v) for v in row["points"] if point(v) is not None}
        for year, current in points.items():
            before, after = points.get(year - 1), points.get(year + 3)
            if not before or not after:
                continue
            split = drivers.operating_split(current, before)
            if not split or split["classification"] not in {"salesLed", "marginLed"}:
                continue
            stats = groups[(year, split["classification"])]
            stats["observations"] += 1
            stats["bothGrewAfterThreeYears"] += (after["salesWon"] > current["salesWon"] and
                                                after["operatingWon"] > current["operatingWon"])
            stats["completeThreeYearPath"] += all(y in points for y in range(year + 1, year + 4))
            issuers.add(key)
    return {"issuerScopeCount": len(issuers), "groups": [
        {"year": y, "classification": label, **stats} for (y, label), stats in sorted(groups.items())]}


def current(feed):
    rows = []
    for code, company in feed.get("companies", {}).items():
        t = company.get("thesisReview", {}).get("quarterMomentum") or {}
        amounts = (t.get("yearToDate") or {})
        if t.get("basis") != "reconciledReportedQuarterAndCumulativeApi" or t.get("usedForValuation") is not False:
            continue
        if bridge := drivers.operating_split(amounts.get("current"), amounts.get("prior")):
            rows.append({"code": code, "name": company["name"], "receipt": t["recentReceipt"],
                         "priorReceipt": t["priorReceipt"], **bridge})
    return {"asOf": feed["asOf"], "count": len(rows), "rows": rows}


def archived_valuation(path):
    paper = importlib.import_module("run-growth-paper")
    state = paper.read(path)
    when = datetime.fromisoformat("2026-12-10T21:30:00+09:00")
    out = paper.replay_valuation(state, paper.read(ROOT / "scripts/shadow/growth-paper-evidence.json"),
                                 paper.read(ROOT / "scripts/shadow/growth-paper-policy.json"), when)
    facts = state["report"]["filingAudit"]["issuerFacts"]
    result = out["results"]["005690"]
    if out["counts"] != {"held": 11, "calculated": 1} or result["reviewCeilingWon"] != 2400:
        raise ValueError("Unexpected retained review basis")
    requirement = drivers.requirements(result, facts["005690"], when, paper.engine)
    if not requirement or any(drivers.requirements(r, facts[code], when, paper.engine)
                              for code, r in out["results"].items() if r["status"] == "held"):
        raise ValueError("Cannot reproduce conditional business requirement")
    bridges = [b for v in facts.values() if (b := drivers.reported(v, when))]
    return {"asOf": out["asOf"], "sourceStateSha256": out["sourceStateSha256"], "counts": out["counts"],
            "reviewCeilingWon": result["reviewCeilingWon"], "reportedBridgeCount": len(bridges),
            "ownerBridgeCount": sum("ownerBridge" in b for b in bridges),
            "pamcell": {"reported": drivers.reported(facts["005690"], when), "conditional": requirement}}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--valuation-archive", type=Path)
    opts = args.parse_args()
    report = reference.load()
    feed = json.loads((ROOT / "data/daily-valuation-review.json").read_bytes())
    result = {"mode": "archivedGrowthDrivers", "executionEnabled": False, "changesSelection": False,
              "changesValuation": False, "historical": historical(report), "current": current(feed)}
    if opts.valuation_archive:
        result["archivedValuation"] = archived_valuation(opts.valuation_archive)
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
