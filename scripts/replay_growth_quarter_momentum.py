"""Compare already captured quarters with the matching dated cumulative market scan."""

import argparse
from datetime import datetime, date
import json
from pathlib import Path

from growth_selection_audit import digest
from shadow import growth_momentum


ROOT = Path(__file__).resolve().parents[1]


def replay(snapshots, scan, audit, review):
    if (audit.get("executionEnabled") is not False or review.get("executionEnabled") is not False or
            review.get("mode") != "dailyCollection" or audit.get("scanAt") != scan.get("updatedAt") or
            audit.get("scanSha256") != digest(scan) or audit.get("auditSha256") != digest({k: v for k, v in audit.items() if k != "auditSha256"})):
        raise ValueError("The original matching scan and review evidence are required")
    snapshot_as_of = datetime.fromisoformat(snapshots["updatedAt"]).date().isoformat()
    scan_as_of = datetime.fromisoformat(scan["updatedAt"]).date().isoformat()
    if not date.fromisoformat(snapshot_as_of) <= date.fromisoformat(scan_as_of) <= date.fromisoformat(review["asOf"]):
        raise ValueError("The evidence must not postdate the review")
    items = {item["code"]: item for track in scan["tracks"].values() for item in track["items"]}
    results = {}
    for code, row in snapshots["companies"].items():
        item, trace = items.get(code), audit["rows"].get(code, {})
        if item is None:
            continue
        baseline = trace.get("rankBaseline") or {}
        if (trace.get("scope") != item.get("scope") or trace.get("recentReceipt") != item.get("recentReceipt") or
                baseline.get("scope") != item.get("scope") or baseline.get("receipt") != item.get("recentReceipt")):
            continue
        observed = growth_momentum.snapshot_quarter(row, item, snapshot_as_of, scan_as_of)
        if observed and observed["periodEnd"] == baseline.get("periodEnd"):
            results[code] = {"name": row["name"], "inDailyReview": code in review["companies"], "observation": observed}
    return {"schema": 1, "mode": "archivedQuarterMomentumOnly", "executionEnabled": False, "changesSelectionRules": False,
            "changesValuation": False, "reviewAsOf": review["asOf"], "snapshotAsOf": snapshot_as_of, "scanAsOf": scan_as_of,
            "matchingQuarterCount": len(results), "dailyReviewMatches": sum(v["inDailyReview"] for v in results.values()),
            "companies": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=ROOT / "data/financial-snapshots.json")
    parser.add_argument("--scan", type=Path, default=ROOT / "data/market-growth-scan.json")
    parser.add_argument("--audit", type=Path, default=ROOT / "research/growth-selection-latest.json")
    parser.add_argument("--review", type=Path, default=ROOT / "data/daily-valuation-review.json")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps(replay(*(json.loads(p.read_bytes()) for p in (args.snapshot, args.scan, args.audit, args.review))), ensure_ascii=True, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
