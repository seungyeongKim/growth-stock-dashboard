"""Audit previously excluded selection groups and dated first-entry evidence without orders."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean, median
import subprocess

from compare_growth_selection_matched import (
    ACTIVE, METHODS, RATIOS, SOURCE, cohort_rows, earlier_issuer_rows, industry_groups, key, number, outcome, partition,
)


REVIEW_PATH = "data/daily-valuation-review.json"
TRACK_ORDER = {name: i for i, name in enumerate(("verified", "profitLed", "salesImproving"))}
ETF = {"Y": "069500", "K": "229200"}


def one_slot(cell):
    def rank(signal):
        return min(cell, key=lambda r: (-r["signals"][signal], r["code"], r["corp"]))

    composite = min((r for r in cell if r["currentTrack"] in ACTIVE), default=None,
                    key=lambda r: (TRACK_ORDER[r["currentTrack"]], -r["signals"]["recentGrowth"], r["code"], r["corp"]))
    return dict(zip(METHODS, (rank("recentGrowth"), rank("recentOpMargin"), composite), strict=True))


def tally(slots, measured):
    report = {}
    for method in METHODS:
        cases = [picks[method] for _, picks in slots if picks[method] is not None]
        outcomes = [measured[key(r)] for r in cases]
        report[method] = {"availableSlots": len(slots), "selected": len(cases), "abstained": len(slots) - len(cases),
                          "hits": sum(r is True for r in outcomes), "missesAmongPicked": sum(r is False for r in outcomes),
                          "outcomeUnknown": sum(r is None for r in outcomes)}
    return report


def expanded_selection(rows, ratio=Fraction(2), *, details=False):
    groups, unpaired = industry_groups(rows)
    measured = {}
    for row in rows:
        item = outcome(row)
        measured[key(row)] = item["hit"] if item else None
    slots, skipped = [], Counter(unpaired.values())
    selected, covered = {m: set() for m in METHODS}, set()
    absent_hits, examples = Counter(), []
    for group, cell in partition(groups, ratio):
        if len(cell) < 2:
            skipped["noSameGroupSizePeer"] += len(cell)
            continue
        covered.update(map(key, cell))
        choices = one_slot(cell)
        slots.append((group, choices))
        for method, row in choices.items():
            if row is None:
                continue
            selected[method].add(key(row))
            if choices[METHODS[-1]] is None and measured[key(row)] is True:
                absent_hits[method] += 1
                if details:
                    examples.append({"method": method, "cohort": row["cohort"], "code": row["code"], "name": row["name"],
                                     "baselineReceipt": row["base"]["receipt"], "outcome": outcome(row)})
    hits = {key for key, val in measured.items() if val is True}
    return {"maxRevenueRatio": float(ratio), "eligibleForGroupComparison": len(covered), "outsideComparison": dict(skipped),
            "knownGrowthOutsideComparison": len(hits - covered), "knownGrowthWithinComparison": len(hits & covered),
            "groupsWithNoCompositePass": sum(picks[METHODS[-1]] is None for _, picks in slots),
            "methods": {name: figures | {"missedKnownGrowthWithinComparison": len((hits & covered) - selected[name])}
                        for name, figures in tally(slots, measured).items()},
            "growthHitsWhereCompositeAbstained": dict(absent_hits),
            "cohorts": {year: tally([(g, p) for g, p in slots if g[0] == year], measured)
                        for year in sorted({r["cohort"] for r in rows})},
            **({"growthExamplesWhereCompositeAbstained": examples} if details else {})}


def review_history(archives):
    results, totals, unique, latest = [], Counter(), set(), None
    for source, feed in archives:
        session = date.fromisoformat(feed["asOf"])
        observed = datetime.fromisoformat(feed["observedAt"])
        collected = datetime.fromisoformat(feed.get("collectedAt") or feed["observedAt"])
        if (feed.get("executionEnabled") is not False or session != observed.date() or collected < observed or
                observed.utcoffset() != timedelta(hours=9) or collected.utcoffset() != observed.utcoffset()):
            raise ValueError("not a dated, non-executable review feed")
        first = feed.get("mode") == "dailyCollection" and (latest is None or session > latest)
        if not first:
            results.append({"session": session.isoformat(), "source": source, "timing": "notFirstDailyPublication"})
            continue
        latest = session
        checked, prices = Counter(), []
        for code, row in sorted(feed["companies"].items()):
            if row["status"] == "held" and "reviewCeilingWon" not in row:
                checked["held"] += 1
                continue
            value, close = row.get("reviewCeilingWon"), row.get("closeWon")
            if row["status"] != "calculated" or type(value) is not int or value <= 0 or type(close) is not int or close <= 0:
                raise ValueError("priced review without supported amounts")
            state = "withinCeiling" if close <= value else "aboveCeiling"
            expected = "regularPriceWithinCeiling" if close <= value else "regularPriceAboveCeiling"
            if expected not in row.get("reasonCodes", []):
                raise ValueError("archived reason, close and review ceiling disagree")
            checked[state] += 1
            unique.add(code)
            prices.append({"code": code, "name": row["name"], "closeWon": close, "reviewCeilingWon": value, "state": state})
        timing = "sameDate" if collected.date() == session else "backfill"
        totals.update(checked)
        results.append({"session": session.isoformat(), "source": source, "timing": timing,
                        "collectedAt": collected.isoformat(), "counts": dict(checked), "priced": prices})
    return {"companyDayCounts": dict(totals), "uniquePricedIssuers": len(unique),
            "sameDateCloseSignals": sum(r.get("counts", {}).get("withinCeiling", 0) for r in results if r["timing"] == "sameDate"),
            "nextSessionsVerified": 0, "executedOrders": 0, "comparableReturns": None,
            "returnStatus": "exactPolicyExecutionNotMeasured" if totals["withinCeiling"] else "noObservedCloseSignal",
            "publications": results}


def report_summary(rows, name):
    vals = [r[name] for r in rows if r.get(name) is not None]
    return {"n": len(vals), "meanPct": round(mean(vals), 2) if vals else None, "medianPct": round(median(vals), 2) if vals else None}


def verified_etf(pack, market, start, end):
    code = ETF[market]
    row = pack.get(code, {})
    if (row.get("naverSource") != f"https://m.stock.naver.com/domestic/stock/{code}/price" or
            row.get("yahooSource") != f"https://finance.yahoo.com/quote/{code}.KS/history/"):
        return None
    endpoints = (row.get(start), row.get(end))
    if any(not mark or not all(number(mark.get(k)) and mark[k] > 0 for k in ("naverOpen", "yahooOpen")) or
           mark["naverOpen"] != mark["yahooOpen"] for mark in endpoints):
        return None
    entry, exit = (mark["yahooOpen"] for mark in endpoints)
    return round((exit * (1 - 0.0025) / (entry * (1 + 0.0025)) - 1) * 100, 5)


def compatible_proxy_wait(wait, held, ceiling, dates):
    if wait.get("status") == "noFill":
        return held["returnPct"] == 0 and held.get("unusedCashPct") == 100
    signal, fill, price = (wait.get(k) for k in ("signal", "fill", "price"))
    try:
        if any(date.fromisoformat(value).isoformat() != value for value in (signal, fill)):
            return False
    except (TypeError, ValueError):
        return False
    return (wait.get("status") == "filled" and number(price) and number(ceiling) and 0 < price <= ceiling and
            dates["information"] <= signal < fill <= dates["entryDeadline"])


def proxy_comparison(proxy, market_cohort, etf):
    plan = proxy["plan"]
    dates = plan["dates"]
    if (plan["priceProxy"]["primaryMultiple"] != 15 or market_cohort["cohortYear"] != 2023 or
            dates["information"] != "2023-11-20" or dates["exitOpen"] != "2026-11-20"):
        raise ValueError("unexpected archive definition")
    markets = {r["code"]: r for r in market_cohort["rows"]}
    rows = []
    for source in proxy["rows"]:
        res = next((s for s in source["results"] if s["multiple"] == 15), {})
        runs = res.get("runs") or {}
        wait = res.get("priceOnly") or {}
        buy, held = runs.get("buyFirst"), runs.get("waitPrice")
        row = {"code": source["code"], "name": source["name"], "filing": source["officialReceipt"]}
        if (not buy or not held or not number(buy.get("returnPct")) or not number(held.get("returnPct")) or
                not compatible_proxy_wait(wait, held, (res.get("value") or {}).get("ceiling"), dates)):
            rows.append(row | {"status": "notComparable"})
            continue
        match = markets.get(row["code"]) or {}
        market = (match.get("market") if row["filing"] == "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" +
                  match.get("baseline", {}).get("receipt", "") else None)
        benchmark = verified_etf(etf, market, "2023-11-21", dates["exitOpen"]) if market in ETF else None
        rows.append(row | {"status": "proxyOnly", "market": market, "buyFirst": buy["returnPct"], "waitForPrice": held["returnPct"],
                           "benchmarkETF": benchmark, "waitFill": wait.get("fill"),
                           "buyDrawdownPct": buy.get("maxDrawdownPct"), "waitDrawdownPct": held.get("maxDrawdownPct")})
    common = [r for r in rows if r["status"] == "proxyOnly"]
    paired = [r for r in common if r["benchmarkETF"] is not None]
    deltas = [r["waitForPrice"] - r["buyFirst"] for r in common]
    omit = [round(mean(deltas[:i] + deltas[i+1:]), 2) for i in range(len(deltas))] if len(deltas) > 1 else []
    return {"proxyOnly": True, "caseCount": len(rows), "common": len(common), "priceWaitFills": sum(bool(r["waitFill"]) for r in common),
            "buyFirst": report_summary(common, "buyFirst"), "waitForPrice": report_summary(common, "waitForPrice"),
            "waitMinusBuyWithoutOneCasePp": [min(omit), max(omit)] if omit else None,
            "sameDatesWithVerifiedETF": {name: report_summary(paired, name) for name in ("buyFirst", "waitForPrice", "benchmarkETF")},
            "limitations": "Fixed basic EPS proxy, no distributions/taxes, does not establish current policy fills or performance.",
            "rows": rows}


def load_bytes(path):
    payload = path.read_bytes()
    return json.loads(payload), sha256(payload).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=Path(__file__).resolve().parents[1])


def generate(cohorts, proxy_path, market_path, etf_path, ref):
    inputs, rows = {}, []
    for path in cohorts:
        source, digest = load_bytes(path)
        if str(source["year"]) in inputs:
            raise ValueError("duplicate cohort year")
        candidates, _ = cohort_rows(source)
        rows.extend(candidates)
        inputs[str(source["year"])] = digest
    proxy, proxy_sha = load_bytes(proxy_path)
    market, market_sha = load_bytes(market_path)
    etf, etf_sha = load_bytes(etf_path)
    revisions = git("log", "--first-parent", "--reverse", "--format=%H", ref, "--", REVIEW_PATH).decode().splitlines()
    return {"mode": "growthStrategyValidationResearchOnly", "executionEnabled": False,
            "selection": {"sourceRun": SOURCE, "archivedIndustryLabelsOnly": True, "inputs": inputs,
                          "rule": "One seat per shared cohort, board, scope, archived industry and revenue cell of two or more. No eligible composite means abstain.",
                          "primary": expanded_selection(rows, details=True),
                          "sizeSensitivity": [expanded_selection(rows, r) for r in RATIOS if r != 2],
                          "deduplicatedIssuers": expanded_selection(earlier_issuer_rows(rows))},
            "exactEntryEvidence": review_history((rev, json.loads(git("show", f"{rev}:{REVIEW_PATH}"))) for rev in revisions),
            "firstEntryProxy": proxy_comparison(proxy, market, etf) | {"inputSha256": {"proxy": proxy_sha, "market": market_sha, "etf": etf_sha}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohorts", type=Path, nargs="+")
    parser.add_argument("--price-proxy", required=True, type=Path)
    parser.add_argument("--market-cohort", required=True, type=Path)
    parser.add_argument("--etf", required=True, type=Path)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = generate(args.cohorts, args.price_proxy, args.market_cohort, args.etf, args.ref)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")


if __name__ == "__main__":
    main()
