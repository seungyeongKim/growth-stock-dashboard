"""Compare the same dated filing evidence on both sides of a frozen rank cutoff."""

import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta
import importlib
import json
import os
from pathlib import Path
import re

import growth_auto_review as auto
import growth_note_progress as notes

publisher = importlib.import_module("publish-growth-review")
from growth_rank_validation import GROUP_FIELDS, known_basis, period_end, sales_ratio
from growth_selection_audit import digest


ROLES = {"shortlisted": "shortlistedBaseline", "rankCutoff": "rankCutoffBaseline"}
FORMS = {(3, 31): "11013", (6, 30): "11012", (9, 30): "11014"}
MAX_PAIRS = 2


def valid_stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Expected a timezone-aware scan time")
    return stamp


def read_cohort(plan, audit):
    if (plan.get("mode") != "researchOnlyFrozenRankComparison" or audit.get("schema") != 1 or
            plan.get("executionEnabled") is not False or audit.get("executionEnabled") is not False or
            plan["planSha256"] != digest({k: v for k, v in plan.items() if k != "planSha256"}) or
            plan["auditSha256"] != audit["auditSha256"] or
            audit["auditSha256"] != digest({k: v for k, v in audit.items() if k != "auditSha256"}) or
            plan["scanAt"] != audit["scanAt"]):
        raise ValueError("Rank plan is not bound to the same frozen audit")
    observed = valid_stamp(plan["scanAt"]).astimezone(publisher.scan.KST)
    end = period_end(audit["recentPeriod"])
    seen = set()
    for pair in plan["pairs"]:
        for stage, baseline_key in ROLES.items():
            code = pair[stage]
            row, baseline = audit["rows"][code], pair[baseline_key]
            if (not re.fullmatch(r"[0-9A-Z]{6}", code) or code in seen or row["stage"] != stage or
                    any(not row[k] or row[k] != pair["comparisonGroup"][k] for k in GROUP_FIELDS) or
                    not known_basis(row, baseline, end, observed.date())):
                raise ValueError("Invalid role, source or reused issuer in the frozen pairs")
            seen.add(code)
        if sales_ratio(*(pair[key] for key in ROLES.values())) > 3:
            raise ValueError("Starting revenue is too far apart")
    return observed, end


def select_batch(plan, as_of):
    pairs = sorted(plan["pairs"], key=lambda p: (p["shortlisted"], p["rankCutoff"]))
    batches = [pairs[i:i+MAX_PAIRS] for i in range(0, len(pairs), MAX_PAIRS)]
    if not batches:
        return [], 0
    # The first observation checks the earliest batch; repeat visits rotate without using outcomes.
    scan_day = valid_stamp(plan["scanAt"]).astimezone(publisher.scan.KST).date()
    batch = ((as_of - scan_day).days // 7) % len(batches)
    return batches[batch], batch + 1


def filing_period(end):
    form = FORMS.get((end.month, end.day))
    return {"annual": end.year-1 if form else end.year,
            "interim": (end.year, form, end.month) if form else None}


def observe_issuer(row, raw, period, cutoff, *, engine=publisher):
    result = {"name": row["name"], "annualReceipt": row["metrics"]["annualReceipt"],
              "recentReceipt": row["metrics"]["recentReceipt"]}
    if raw.get("issue"):
        return result | {"stage": "collectionUnavailable", "issue": raw["issue"]}
    try:
        facts = engine.filings.reconcile(row, raw, period, cutoff)
    except engine.filings.Gap as error:
        return result | {"stage": "statementsUnreconciled", "issue": str(error)}
    except (AttributeError, KeyError, TypeError, ValueError):
        return result | {"stage": "statementsUnreconciled", "issue": "statementShapeUnverified"}
    # Supply no market quote. The scope is evidence, not entry price or a dilution approval.
    _, audit = auto.build(facts, raw, {}, cutoff, engine.paper, engine.filings)
    _, progress = notes.update(raw, facts, None, cutoff.date().isoformat())
    work = notes.review_work(progress, audit)
    checks = {k: v for k, v in audit.get("checks", {}).items() if k != "dilution"}
    basis = audit.get("receiptBasis") or {}
    present = {p: info["receipt"] for p, info in basis.items() if info.get("documentSha256")}
    return result | {"stage": "statementsReconciled", "checks": checks,
                     "readableOriginals": present, "filingNoteWork": work,
                     "shareBasisStatus": "notComparedToListedShares", "priceStatus": "notEvaluated"}


def published_handoff(feed, scan_at, as_of, code):
    if (not feed or feed.get("mode") != "dailyCollection" or feed.get("executionEnabled") is not False or
            feed.get("discovery", {}).get("screenedAt") != scan_at or
            date.fromisoformat(feed["asOf"]) > as_of or valid_stamp(feed["observedAt"]).date() > as_of):
        return "noMatchingReviewFeed"
    row = feed.get("companies", {}).get(code)
    if not row:
        return "notObservedInPublishedFeed"
    return "discoveryReviewObserved" if row.get("discovery") else "registryReviewObserved"


def observation_cutoff(as_of, scanned, now, audit, scan):
    close = datetime.combine(as_of, time(16), tzinfo=publisher.scan.KST)
    if close <= now:
        return close, as_of
    # A delayed automatic scan may finish after midnight. Date the filing check
    # at the actual scan, never at a future close or before the plan existed.
    if (scan and scanned.date() == as_of and scanned <= now and now.time() < time(9)
            and audit["scanSha256"] == digest(scan) and scan["updatedAt"] == audit["scanAt"]):
        prices = [publisher.paper.local(row["priceTime"]) for track in scan["tracks"].values()
                  for row in track["items"]]
        if prices:
            day = prices[0].date()
            if (day.weekday() < 5 and day < as_of and publisher.scan_followup.before_next_open(now, day)
                    and all(p.date() == day and time(15, 30) <= p.time() and p <= scanned for p in prices)):
                return scanned, day
    raise ValueError("Observation needs a closed session and a recent comparison plan")


def report(plan, audit, as_of, key, *, since=None, engine=publisher, now=None, review_feed=None, automatic_scan=None):
    scanned, end = read_cohort(plan, audit)
    now = now or datetime.now(engine.scan.KST)
    if not 0 <= (now.date() - as_of).days <= 90 or as_of < scanned.date():
        raise ValueError("Observation date falls outside the available scan window")
    if since and scanned < valid_stamp(since):
        raise ValueError("No new frozen comparison plan was published by this market scan")
    cutoff, session = observation_cutoff(as_of, scanned, now, audit, automatic_scan if since else None)
    if as_of - scanned.date() > timedelta(days=14):
        raise ValueError("Observation needs a closed session and a recent comparison plan")
    cohort, batch = select_batch(plan, as_of)
    rows = {}
    for pair in cohort:
        for role, baseline_key in ROLES.items():
            code = pair[role]
            row, base = audit["rows"][code], pair[baseline_key]
            rows[code] = {"name": row["name"], "metrics": {k: row[k] for k in ("scope", "annualReceipt", "recentReceipt")} |
                          {"sales": base["salesWon"], "op": base["operatingWon"]}}
    if rows:
        if not key:
            raise ValueError("OpenDART key unavailable for matched evidence observation")
        period = filing_period(end)
        try:
            mapping = engine.scan.dart_codes(key)
        except RuntimeError:
            # The published scan can use the filing index when both ZIPs are unavailable.
            # Use the same dated fallback here, but never substitute an unbound identity.
            try:
                mapping = engine.scan.filing_codes(key, period["annual"], period["interim"], cutoff.date())
            except (RuntimeError, ValueError, TypeError, OSError, AttributeError):
                mapping = {}
            print(json.dumps({"stage": "rankIssuerLookup", "source": "filingIndex",
                              "requested": len(rows), "mapped": sum(bool(mapping.get(c)) for c in rows),
                              "executionEnabled": False}), flush=True)
        for code, row in rows.items():
            row["dartCorpCode"] = mapping.get(code)
        identified = [code for code in rows if rows[code]["dartCorpCode"]]
        sources = engine.filings.collect_raw(rows, identified, period, cutoff, engine.scan, key) if identified else {}
        for code in rows.keys() - set(identified):
            sources[code] = {"issue": "dartIssuerMappingUnavailable"}
    else:
        sources = {}
    results, coverage = [], Counter()
    for pair in cohort:
        result = {role: observe_issuer(rows[pair[role]], sources.get(pair[role], {"issue": "captureUnavailable"}),
                                      filing_period(end), cutoff, engine=engine) | {"code": pair[role],
                  "publishedHandoff": published_handoff(review_feed, plan["scanAt"], as_of, pair[role])}
                  for role in ROLES}
        observed = sum(item["stage"] == "statementsReconciled" for item in result.values())
        coverage[("neitherReconciled", "oneReconciled", "bothReconciled")[observed]] += 1
        results.append({"comparisonGroup": pair["comparisonGroup"], **result})
    return {"schema": 1, "mode": "rankMatchedEvidenceOnly", "asOf": as_of.isoformat(),
            "collectedAt": now.isoformat(timespec="seconds"), "scanAt": plan["scanAt"],
            "closedSession": session.isoformat(), "filingCutoffAt": cutoff.isoformat(timespec="seconds"),
            "planSha256": plan["planSha256"], "executionEnabled": False, "changesSelection": False,
            "usesMarketQuotes": False, "growthOutcomeMeasured": False, "batch": batch, "totalPairs": len(plan["pairs"]),
            "pairedCoverage": dict(coverage), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--scan-since")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(publisher.ROOT.resolve()):
        parser.error("observation output must be outside the publishing checkout")
    research = publisher.ROOT / "research"
    plan = json.loads((research / "growth-rank-comparison-latest.json").read_text(encoding="utf-8"))
    audit = json.loads((research / "growth-selection-latest.json").read_text(encoding="utf-8"))
    now = datetime.now(publisher.scan.KST)
    observed = args.as_of or now.date()
    automatic_scan = publisher.paper.read(publisher.MARKET_SCAN) if args.scan_since and not args.as_of else None
    publisher.scan_followup.check_trigger(automatic_scan, audit)
    feed = json.loads(publisher.FEED.read_text(encoding="utf-8")) if publisher.FEED.is_file() else None
    result = report(plan, audit, observed, os.environ.get("DART_API_KEY"), since=args.scan_since,
                    review_feed=feed, automatic_scan=automatic_scan, now=now)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checked = len(result["results"])
    matched = result["pairedCoverage"].get("bothReconciled", 0)
    if matched < checked:
        print(f"::warning::Only {matched}/{checked} pairs have both statements reconciled. "
              "Missing evidence is not a negative growth outcome.", flush=True)
    elif not checked:
        print("::notice::No eligible matched pairs in this frozen scan.", flush=True)
    print(json.dumps({k: v for k, v in result.items() if k != "results"}), flush=True)
    for pair in result["results"]:
        print(json.dumps({role: {k: pair[role].get(k) for k in
                         ("code", "stage", "issue", "publishedHandoff", "readableOriginals", "checks")}
                          for role in ROLES}), flush=True)


if __name__ == "__main__":
    main()
