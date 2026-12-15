"""Record the scanner's actual funnel and join it to dated, review-only results."""

import argparse
from collections import Counter
from datetime import date, datetime
import hashlib
import json
from pathlib import Path


ACTIVE = ("verified", "profitLed", "salesImproving")
QUALIFIED = "qualified"
STAGES = {
    "outOfScope": "scopeExcluded",
    "issuerUnmapped": "inputMissing",
    "issuerUnverified": "inputMissing",
    "annualMissing": "inputMissing",
    "recentMissing": "inputMissing",
    "annualFail": "screenRejected",
    "recentFail": "screenRejected",
    "quoteMissing": "rankingQuoteUnverified",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode("utf-8")).hexdigest()


def freeze(scan, observations, scanner_sha256):
    """Use the published shortlist itself, so the audit cannot select a different top list."""
    tracks = scan["tracks"]
    top = {r["code"]: (track, r["rank"]) for track, data in tracks.items() for r in data["items"]}
    rows = {}
    for code, row in sorted(observations.items()):
        if row["decision"] == QUALIFIED:
            listed = top.get(code)
            if listed and listed[0] != row["track"]:
                raise ValueError("audit route differs from published route")
            stage = ("observationOnly" if row["track"] not in ACTIVE else
                     "shortlisted" if listed else "rankCutoff")
            rows[code] = row | {"stage": stage, "publishedRank": listed[1] if listed else None}
        else:
            rows[code] = row | {"stage": STAGES[row["decision"]]}
    ranked = {c for c, r in rows.items() if r.get("publishedRank") is not None}
    if (ranked != set(top) or len(rows) != sum(scan["markets"].values()) or
            Counter(r["track"] for r in rows.values() if r["decision"] == QUALIFIED) !=
            Counter({t: d["qualified"] for t, d in tracks.items() if d["qualified"]})):
        raise ValueError("audit counts differ from market scan")
    body = {"schema": 1, "scanAt": scan["updatedAt"], "scanSha256": digest(scan),
            "scannerSha256": scanner_sha256, "universeSource": scan["universeSource"],
            "annualPeriod": scan["annualPeriod"], "recentPeriod": scan["recentPeriod"],
            "executionEnabled": False, "rows": rows}
    return body | {"auditSha256": digest(body)}


def review_stage(row):
    info = row["discovery"]
    if row["status"] == "calculated":
        why = set(row["reasonCodes"])
        if "regularPriceAboveCeiling" in why:
            return "priceAboveReviewCeiling"
        if "regularPriceWithinCeiling" in why:
            return "withinReviewCeiling"
        return "calculatedNoPriceComparison"
    if (row.get("holdDiagnostics") or {}).get("collectionFailure"):
        return "reviewCollectionFailed"
    if info.get("stage") == "screenUnconfirmed":
        return "currentScreenUnconfirmed"
    return "reviewEvidencePending"


def review_feeds(scan_at, feeds):
    scan_time = datetime.fromisoformat(scan_at)
    matched = {}
    for data in feeds:
        if data.get("discovery", {}).get("screenedAt") != scan_at:
            continue
        day = date.fromisoformat(data["asOf"])
        seen = datetime.fromisoformat(data["observedAt"])
        if (data.get("mode") != "dailyCollection" or data.get("executionEnabled") is not False or
                seen.date() != day or seen < scan_time):
            raise ValueError("invalid daily review evidence for the quoted scan")
        if day in matched and matched[day] != data:
            raise ValueError("conflicting daily review feeds for the same date")
        matched[day] = data
    return sorted(matched.items())


def summarize(scan, feeds, frozen=None):
    tracks = scan["tracks"]
    offered = {r["code"]: {"name": r["name"], "track": track, "rank": r["rank"]}
               for track in ACTIVE for r in tracks[track]["items"]}
    if frozen is not None:
        frozen_body = {k: v for k, v in frozen.items() if k != "auditSha256"}
        if (frozen.get("schema") != 1 or frozen.get("scanSha256") != digest(scan) or
                frozen.get("auditSha256") != digest(frozen_body)):
            raise ValueError("audit does not match this market scan")
        if {code for code, row in frozen["rows"].items() if row["stage"] == "shortlisted"} != set(offered):
            raise ValueError("frozen shortlist does not match this market scan")
    matched = review_feeds(scan["updatedAt"], feeds)
    outcomes, outside_list, already_pinned = {}, set(), set()
    for day, data in matched:
        for code, row in data["companies"].items():
            if code in offered and not row.get("discovery"):
                already_pinned.add(code)
            elif row.get("discovery"):
                if code not in offered:
                    outside_list.add(code)
                    continue
                history = outcomes.setdefault(code, [])
                history.append({"asOf": day.isoformat(), "stage": review_stage(row),
                                "reasonCodes": row["reasonCodes"]})
    rows = {}
    for code, row in sorted(offered.items()):
        history = outcomes.get(code, [])
        rows[code] = row | {"handoff": history[-1]["stage"] if history else
                            "alreadyInReviewRegistry" if code in already_pinned else "handoffNotObserved",
                            "history": history}
    total = sum(tracks[t]["qualified"] for t in ACTIVE)
    return {
        "mode": "enumeratedScanRoster" if frozen else "archivedPublishedSubsetOnly",
        "scanAt": scan["updatedAt"], "scanSha256": digest(scan), "matchedReviewDates": [d.isoformat() for d, _ in matched],
        "executionEnabled": False, "universeSource": scan.get("universeSource"),
        "universeCount": sum(scan["markets"].values()), "eligibleCount": scan["eligibleCount"],
        "activeQualified": total, "activeShortlisted": len(offered), "activeOutsideRankCut": total - len(offered),
        "marketStageCounts": dict(Counter(r["stage"] for r in frozen["rows"].values())) if frozen else None,
        "handoffCounts": dict(Counter(r["handoff"] for r in rows.values())),
        "reviewedOutsideThisShortlist": sorted(outside_list),
        "longTermFindingAbilityMeasured": False,
        "shortlisted": rows,
    }


def handoff_status(scan, feeds, expected_day, frozen=None):
    target = [feed for feed in feeds if feed.get("asOf") == expected_day]
    if not target:
        return {"expectedAsOf": expected_day, "status": "dailyReviewNotPublished"}
    expected_scan = scan["updatedAt"]
    used = sorted({feed.get("discovery", {}).get("screenedAt") or "" for feed in target})
    if used != [expected_scan]:
        return {"expectedAsOf": expected_day, "status": "marketScanMismatch",
                "expectedScanAt": expected_scan, "reportedScanTimes": used}
    result = summarize(scan, target, frozen)
    return {"expectedAsOf": expected_day, "status": "sameScanLinked", "scanAt": expected_scan,
            "handoffCounts": result["handoffCounts"], "reviewedOutsideThisShortlist": result["reviewedOutsideThisShortlist"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scan", type=Path, required=True)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--review", type=Path, action="append", default=[])
    parser.add_argument("--expected-review-date", type=date.fromisoformat)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() in {p.resolve() for p in [args.scan, *args.review] + ([args.audit] if args.audit else [])}:
        parser.error("--output must not replace a source snapshot")

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    scan, feeds, ledger = read(args.scan), [read(p) for p in args.review], read(args.audit) if args.audit else None
    report = summarize(scan, feeds, ledger)
    if args.expected_review_date:
        report["expectedHandoff"] = handoff_status(scan, feeds, args.expected_review_date.isoformat(), ledger)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "shortlisted"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
