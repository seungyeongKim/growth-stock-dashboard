"""Publish a bounded review-only feed. No paper book or order interface is used."""

import argparse
from collections import Counter
from datetime import datetime, time
import importlib
import json
import os
from pathlib import Path


paper = importlib.import_module("run-growth-paper")
review, scan, market, filings = paper.review_prices, paper.shadow.scan, paper.regular, paper.filings
ROOT = Path(__file__).resolve().parents[2]
FEED = ROOT / "data/daily-valuation-review.json"


def compact(as_of, observed, mode, names, results, closes):
    companies = {}
    for code, r in results.items():
        close = closes.get(code)
        if not paper.integer(close, 1):
            close = None
        if r["status"] not in {"held", "calculated"} or r["executionEligible"] is not False:
            raise ValueError("valuation feed requires review-only results")
        inside = "regularPriceWithinCeiling" in r["reasonCodes"]
        row = {"name": names.get(code) or code, "status": r["status"], "closeWon": close,
               "label": ("근거 보완" if r["status"] == "held" else "가격 기준 충족" if inside else "가격 대기"),
               "reasonCodes": r["reasonCodes"], "finding": r.get("finding"),
               "nextChecks": r["nextChecks"], "sources": r.get("sources", [])}
        if r["status"] == "calculated":
            entry, raw, high = (r[k] for k in ("reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon"))
            if not paper.integer(entry, 1) or not entry <= raw <= high or close != r["closeWon"]:
                raise ValueError("calculated valuation is not supported by a quote and ordered prices")
            row.update(reviewCeilingWon=entry, rawReviewCeilingWon=raw, improvementScenarioWon=high,
                       valuationBaseWon=r["valuationBaseWon"], dilutedShares=r["dilutedShares"],
                       assumptions=r["assumptions"])
        companies[code] = row
    return {"schema": 1, "asOf": as_of, "observedAt": observed, "mode": mode, "executionEnabled": False,
            "counts": dict(Counter(v["status"] for v in companies.values())), "companies": companies}


def replay(path, when, registry, policy):
    old = paper.read(path)
    out = paper.replay_valuation(old, registry, policy, when)
    names = {c: r["name"] for c, r in registry["valuationReviews"].items()}
    close = {c: row.get("closeWon") for c, row in old["report"]["assessments"].items()}
    return compact(out["asOf"], out["reviewedAsOf"], "archivedVerification", names, out["results"], close)


def collect(registry, policy):
    start = datetime.now(scan.KST)
    if start.weekday() >= 5 or start.time() < time(16):
        raise ValueError("A completed weekday KRX session is required; no data was changed.")
    docket = registry["valuationReviews"]
    if not 1 <= len(docket) <= 20 or not all(paper.CODE.fullmatch(code) for code in docket):
        raise ValueError("review coverage must contain 1-20 listed codes")
    key = os.getenv("DART_API_KEY") or os.getenv("OPENDART_API_KEY")
    if not key:
        raise ValueError("OpenDART credential is unavailable")
    listings = scan.try_kind()
    if not listings:
        raise ValueError("KIND listing identity unavailable")
    rows = {code: row for group in listings.values() for code, row in group.items() if code in docket}
    if not rows:
        raise ValueError("No review issuer in the official current roster")
    groups = dict(zip(scan.MARKETS, scan.parallel(
        lambda m: scan.market_prices(m, set(rows) & set(listings[m])), scan.MARKETS, workers=2)))
    map_time = datetime.now(scan.KST)
    verified = {code: mark for code, mark in scan.parallel(
        lambda code: (code, market.inspect(rows[code] | {
            "marketQuote": paper.shadow.mark(groups[rows[code]["market"]].get(code), map_time)}, map_time)),
        sorted(rows), workers=5)
        if market.valid(mark, code, rows[code]["market"], map_time)}
    print(json.dumps({"stage": "regularCloses", "requested": len(rows), "verified": len(verified)}), flush=True)
    if not verified:
        raise ValueError("No cross-checked current KRX closes; retaining the last published result.")
    annual_year, interim = scan.period_plan(start.date())
    try:
        mapping = scan.dart_codes(key)
    except RuntimeError:
        mapping = scan.filing_codes(key, annual_year, interim, start.date())
    mapped = [mapping[c] for c in sorted(rows) if c in mapping]
    if not mapped:
        raise ValueError("No current OpenDART issuer mapping")
    annual = scan.fetch_financials(key, mapped, annual_year, "11011")
    recent = scan.fetch_financials(key, mapped, *interim[:2]) if interim else {}
    when = datetime.now(scan.KST)
    if start.date() != when.date() or not annual:
        raise ValueError("No current comparable OpenDART annual capture")
    period = {"annual": annual_year, "interim": interim}
    period_end = filings.end_for(interim[0], interim[1]) if interim else filings.end_for(annual_year, "11011")
    for c, row in rows.items():
        row["dartCorpCode"] = mapping.get(c)
        row.update(paper.shadow.metrics(annual.get(c, {}), recent.get(c, {}), interim, when.date())[0])
    ready = [c for c in sorted(rows) if docket[c]["status"] == "reviewed" and rows[c]["metrics"]]
    raw = filings.collect_raw(rows, ready, period, when, scan, key, source_documents=False)
    print(json.dumps({"stage": "financialReview", "datedMetrics": sum(bool(r["metrics"]) for r in rows.values()),
                      "fullStatementChecks": len(ready)}), flush=True)
    results, names, closes = {}, {}, {}
    for c, d in docket.items():
        row = rows.get(c, {})
        names[c] = row.get("name") or d["name"]
        quote = verified.get(c, {})
        closes[c] = quote.get("priceWon")
        metrics = row.get("metrics")
        if c in raw and "issue" not in raw[c]:
            try:
                facts = filings.reconcile(row, raw[c], period, when)
            except filings.Gap as exc:
                facts = {"status": str(exc)}
        elif c in raw:
            facts = {"status": raw[c]["issue"]}
        else:
            # Unpriced holds can carry the previous rationale, never an approved prior-period amount.
            facts = ((metrics or {}) | {"periodEnd": period_end, "priorPeriodReceipt": d.get("priorPeriodReceipt")})
        results[c] = review.evaluate(facts, d, {"closeWon": closes[c], "listedShares": quote.get("listedSharesAtClose")},
                                     when, policy, paper)
    return compact(start.date().isoformat(), when.isoformat(timespec="seconds"), "dailyCollection", names, results, closes)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_mutually_exclusive_group(required=True)
    commands.add_argument("--collect", action="store_true")
    commands.add_argument("--replay", type=Path)
    p.add_argument("--as-of", help="Same-day KST archive review timestamp.")
    p.add_argument("--output", type=Path, default=FEED)
    args = p.parse_args()
    if bool(args.as_of) != bool(args.replay):
        p.error("--as-of is required only for an archive replay")
    policy = paper.read(paper.ROOT / "growth-paper-policy.json")
    registry = paper.read(paper.ROOT / "growth-paper-evidence.json")
    paper.policy_check(policy)
    result = collect(registry, policy) if args.collect else replay(args.replay, paper.local(args.as_of), registry, policy)
    if args.output.is_file():
        old = paper.read(args.output)
        if old["asOf"] > result["asOf"] or paper.local(old["observedAt"]) > paper.local(result["observedAt"]):
            p.error("Refusing to replace a newer published valuation")
    paper.write(args.output, result)
    print(json.dumps({k: result[k] for k in ("asOf", "mode", "counts", "executionEnabled")}), flush=True)


if __name__ == "__main__":
    main()
