"""Replay frozen EPS/price evidence to assess growth and exit-multiple assumptions, not to fit them."""

import argparse
from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_FLOOR
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlsplit


GROWTH = (-20, -10, 0, 5, 10, 15, 20, 30)
MULTIPLES = (8, 12, 15, 20)
YEARS = 3
RETURN = Decimal("0.12")
FEE = Decimal("0.0025")
FACTOR = (1-FEE)/(1+FEE)
HURDLE = (1+RETURN)**YEARS
EPS_FACTOR = Decimal("0.75")  # Historical nine-month annualization proxy, not TTM or normalized cash.


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def positive(v):
    return number(v) and v > 0


def dec(v):
    return Decimal(str(v))


def pct(n, d):
    return round(100*n/d, 2) if d else None


def path_under(root, relative):
    p = (root / relative).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ValueError("Archive file is outside the named evidence directory")
    return p


def read_json(root, relative):
    return json.loads(path_under(root, relative).read_bytes())


def verify_hashes(root, artifact):
    hashes = artifact.get("hashes")
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError("Missing original evidence hashes")
    for filename, expected in hashes.items():
        actual = sha256(path_under(root, filename).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"Archived input changed: {filename}")
    return hashes


def filing_date(receipt):
    if not isinstance(receipt, str) or len(receipt) != 14 or not receipt.isascii() or not receipt.isdecimal():
        return None
    try:
        return date(int(receipt[:4]), int(receipt[4:6]), int(receipt[6:8]))
    except ValueError:
        return None


def official_ref(url, receipt, path):
    if not isinstance(url, str):
        return False
    uri = urlsplit(url)
    return uri.scheme == "https" and uri.netloc == "dart.fss.or.kr" and uri.path == path and parse_qs(uri.query).get("rcpNo") == [receipt]


def valid_filing(leg, cohort_point, scope, fiscal, endpoint_day, original_evidence):
    if not isinstance(leg, dict) or not isinstance(cohort_point, dict) or leg.get("status") != "verified":
        return False
    receipt = leg.get("receipt")
    filed = filing_date(receipt)
    key = (receipt, fiscal, scope, leg.get("expectedSalesWon"))
    return (filed is not None and date(fiscal, 9, 30) <= filed < date.fromisoformat(endpoint_day) and
            leg.get("year") == fiscal and leg.get("scope") == scope and receipt == cohort_point.get("receipt") and
            positive(cohort_point.get("sales")) and leg.get("expectedSalesWon") == leg.get("salesWon") == cohort_point["sales"] and
            official_ref(leg.get("source"), receipt, "/dsaf001/main.do") and official_ref(leg.get("viewer"), receipt, "/report/viewer.do") and
            number(leg.get("currentEps9m")) and original_evidence.get(key) == leg)


def endpoint_evidence(row, historical, quote):
    if (row.get("status") != "paired" or row.get("openBasis") != "verified" or row.get("priceStatus") != "measured" or
            historical.get("status") != "measured" or quote.get("symbol") != row.get("symbol") or
            any(row.get(k) != historical.get(k) for k in ("year", "code", "market", "track", "entry", "end", "symbol", "stockPct"))):
        return None
    sources = historical.get("endpointSources") or []
    if not sources:
        return None
    uri = urlsplit(sources[0])
    if (uri.scheme != "https" or uri.netloc != "fchart.stock.naver.com" or
            parse_qs(uri.query).get("symbol") != [row["code"]]):
        return None
    splits = quote.get("splits")
    if not isinstance(splits, list) or any(not isinstance(s, list) or len(s) != 2 or not isinstance(s[0], str) or
                                         s[0] >= f'{row["year"]-1}-01-01' for s in splits):
        return None
    a, b = (quote.get("bars", {}).get(row[k]) for k in ("entry", "end"))
    if not all(isinstance(v, list) and len(v) == 4 and all(positive(x) for x in v) for v in (a, b)) or a[0] != row.get("entryOpenWon"):
        return None
    # Reproduce the previously two-vendor-matched adjusted result. Do not use the
    # adjusted close as the numerator of a market earnings multiple.
    adjusted_entry = dec(a[0])*dec(a[2])/dec(a[1])
    adjusted_gain = (dec(b[2])/adjusted_entry*FACTOR-1)*100
    if not number(row.get("stockPct")) or abs(adjusted_gain-dec(row["stockPct"])) > Decimal("0.00001"):
        return None
    return {"entryOpenWon": a[0], "exitCloseWon": b[1], "previouslyMatchedPriceEndpoints": True,
            "secondarySource": sources[0], "primaryEntryBar": a, "primaryExitBar": b,
            "adjustedReturnPct": row["stockPct"], "priceOnlyNetReturnPct": float(round((dec(b[1])/dec(a[0])*FACTOR-1)*100, 5))}


def paired_row(row, archived, past, evidence, quote):
    if archived.get("code") != row.get("code") or archived.get("scope") != row.get("scope") or archived.get("market") != row.get("market"):
        return None
    a, b = ((row.get("epsProof") or {}).get(k) for k in ("atEntry", "atExit"))
    if not valid_filing(a, archived.get("base"), row["scope"], row["year"], row["entry"], evidence) or not valid_filing(
            b, archived.get("y3"), row["scope"], row["year"] + YEARS, row["end"], evidence):
        return None
    price = endpoint_evidence(row, past, quote)
    start, end = a["currentEps9m"], b["currentEps9m"]
    if price is None or not positive(start) or start != row.get("baseEps9m") or end != row.get("year3Eps9m"):
        return None
    entry = dec(price["entryOpenWon"])*EPS_FACTOR/dec(start)
    exit_multiple = dec(price["exitCloseWon"])*EPS_FACTOR/dec(end) if end > 0 else None
    return {k: row[k] for k in ("year", "code", "name", "market", "track", "scope", "entry", "end", "symbol")} | price | {
        "corp": archived["corp"], "entryReceipt": a["receipt"], "exitReceipt": b["receipt"],
        "entryEps9m": start, "exitEps9m": end,
        "realizedEpsCagrPct": float(round(((dec(end)/dec(start))**(Decimal(1)/YEARS)-1)*100, 4)) if end > 0 else None,
        "entryAnnualizedNineMonthEpsMultiple": float(round(entry, 4)),
        "exitAnnualizedNineMonthEpsMultiple": float(round(exit_multiple, 4)) if exit_multiple is not None else None,
        "exitMultipleStatus": "observedProxy" if exit_multiple is not None else "nonPositiveEps"}


def achieved_eps(row, growth):
    return dec(row["exitEps9m"]) >= dec(row["entryEps9m"])*(1+Decimal(growth)/100)**YEARS


def achieved_multiple(row, multiple):
    return row["exitEps9m"] > 0 and dec(row["exitCloseWon"])*EPS_FACTOR >= dec(row["exitEps9m"])*multiple


def model_entry(row, growth, multiple):
    value = dec(row["entryEps9m"])/EPS_FACTOR*(1+Decimal(growth)/100)**YEARS*multiple/HURDLE*FACTOR
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def price_target_met(row):
    # Use the original price marks, not rounded stored returns or later earnings.
    return dec(row["exitCloseWon"])/dec(row["entryOpenWon"])*FACTOR >= HURDLE


def qrange(values):
    if not values:
        return {"n": 0, "min": None, "median": None, "max": None}
    return {"n": len(values), "min": round(min(values), 3), "median": round(median(values), 3), "max": round(max(values), 3)}


def summarize(rows, planned):
    n, missing = len(rows), planned-len(rows)
    positive_exit = [r for r in rows if r["exitEps9m"] > 0]
    eps = {}
    for g in GROWTH:
        hits = sum(achieved_eps(r, g) for r in rows)
        eps[str(g)] = {"met": hits, "observedPct": pct(hits, n), "plannedBoundsPct": [pct(hits, planned), pct(hits+missing, planned)]}
    multiples = {str(m): {"observedAtOrAbove": sum(achieved_multiple(r, m) for r in positive_exit), "positiveEpsCount": len(positive_exit)}
                 for m in MULTIPLES}
    cells = []
    for g in GROWTH:
        for m in MULTIPLES:
            qualifying = [r for r in rows if dec(r["entryOpenWon"]) <= model_entry(r, g, m)]
            joint = [r for r in rows if achieved_eps(r, g) and achieved_multiple(r, m)]
            cells.append({"growthPct": g, "exitMultiple": m, "observedJointAchievement": len(joint),
                          "entryGatePicked": len(qualifying), "pickedAchievingBoth": sum(r in joint for r in qualifying),
                          "pickedPriceOnlyReturnTargetMet": sum(price_target_met(r) for r in qualifying),
                          "pickedAdjustedReturnTargetMet": sum(dec(r["adjustedReturnPct"]) >= (HURDLE-1)*100 for r in qualifying)})
    return {"planned": planned, "paired": n, "unpaired": missing, "exitNonPositiveEps": n-len(positive_exit),
            "realizedPositiveEndpointEpsCagrPct": qrange([r["realizedEpsCagrPct"] for r in positive_exit]),
            "growthRateAchievement": eps, "entryMultipleProxy": qrange([r["entryAnnualizedNineMonthEpsMultiple"] for r in rows]),
            "exitMultipleProxy": qrange([r["exitAnnualizedNineMonthEpsMultiple"] for r in positive_exit]),
            "exitMultipleThresholds": multiples, "priceOnlyReturnTargetMet": sum(price_target_met(r) for r in rows),
            "scenarioGrid": cells}


def actual_annual_hynix(root):
    report = read_json(root, "growth-hynix-peer-multiple-results.json")
    hashes = verify_hashes(root, report)
    cycle = read_json(root, "growth-hynix-cycle-valuation-results.json")
    annual = [r for r in cycle["auditedFilings"] if r["months"] == 12]
    observed = report["observedOwnAnnualPER"]
    if [(r["year"], r["source"], r["published"]) for r in observed] != [(r["year"], r["source"], r["published"]) for r in annual]:
        raise ValueError("Own annual filing evidence changed")
    rows = []
    for index, r in enumerate(observed):
        url = urlsplit(r["source"])
        y, n = (r["openingEvidence"].get(k) for k in ("yahoo", "naver"))
        eps = r["dilutedEpsWon"]
        next_comparative = (observed[index+1]["epsEvidence"].get("diluted") or [None, None])[1] if index+1 < len(observed) else None
        if (url.scheme != "https" or url.netloc != "kind.krx.co.kr" or not r["published"] < r["quoteDay"] <= report["asOf"] or
                not isinstance(y, list) or not isinstance(n, list) or len(y) != 4 or len(n) != 3 or not all(positive(v) for v in (*y, *n)) or
                y[0] != n[0] or y[0] != r["openingWon"] or not number(eps) or r["epsEvidence"]["diluted"][0] != eps or
                cycle["annual"][str(r["year"])]["operatingMarginPct"] != r["annualOperatingMarginPct"] or
                (next_comparative is not None and (next_comparative != eps or r.get("matchesNextOriginalDilutedEpsComparative") is not True))):
            continue
        per = round(y[0]/eps, 3) if eps > 0 else None
        if r.get("per") != per or r["status"] != ("measured" if per is not None else "notMeaningfulLoss"):
            continue
        rows.append({"fiscalYear": r["year"], "published": r["published"], "quoteDay": r["quoteDay"], "source": r["source"],
                     "openingWon": r["openingWon"], "annualDilutedEpsWon": eps, "observedTrailingPER": per,
                     "annualOperatingMarginPct": r["annualOperatingMarginPct"], "openingWitnesses": r["openingEvidence"],
                     "nextOriginalComparativeMatched": r.get("matchesNextOriginalDilutedEpsComparative")})
    return {"code": "000660", "basis": "ownAnnualDilutedTrailingMultiple", "asOf": report["asOf"], "observations": rows,
            "positiveEpsSummary": qrange([r["observedTrailingPER"] for r in rows if r["observedTrailingPER"] is not None]),
            "lossYears": sum(r["annualDilutedEpsWon"] <= 0 for r in rows), "terminalMultipleVerified": False,
            "archiveSha256": sha256(path_under(root, "growth-hynix-peer-multiple-results.json").read_bytes()).hexdigest(),
            "sourceHashes": hashes}


def research(root):
    root = Path(root)
    report = read_json(root, "growth-realized-eps-results.json")
    hashes = verify_hashes(root, report)
    if report.get("newOrders") is not False or report.get("productionChanged") is not False:
        raise ValueError("Require earlier research-only data")
    evidence_file = read_json(root, "growth-realized-eps-evidence.json")
    verify_hashes(root, evidence_file)
    plan = read_json(root, "growth-realized-eps-plan.json")
    if plan["years"] != YEARS or plan["targetAnnualReturnPct"] != 12 or plan["cohorts"] != [2016, 2019, 2021]:
        raise ValueError("Original comparator changed")
    evidence = {(r["receipt"], r["year"], r["scope"], r["expectedSalesWon"]): r for r in evidence_file["filings"]}
    if len(evidence) != len(evidence_file["filings"]):
        raise ValueError("Duplicate filing observations")
    old = read_json(root, "growth-long-horizon-replay-results.json")
    past = {(r["year"], r["code"]): r for r in old["rows"] if r["years"] == YEARS}
    archive = {}
    for y in plan["cohorts"]:
        name = f"long-growth-45557103694/{y}/cohort-{y}.json"
        if name not in hashes:
            raise ValueError("Cohort was not in the original snapshot")
        data = read_json(root, name)
        archive.update({(y, r["code"]): r for r in data["rows"]})
    planned = report["rows"]
    if len(planned) != 64 or len(past) != 64 or {(r["year"], r["code"]) for r in planned} != set(past):
        raise ValueError("The original frozen candidate set changed")
    accepted, excluded = [], []
    for r in planned:
        key = (r["year"], r["code"])
        result = None
        if r.get("status") == "paired":
            name = f'growth-position-quotes-20261125/{r["symbol"]}.json'
            if name not in hashes:
                raise ValueError("Missing frozen quote digest")
            result = paired_row(r, archive[key], past[key], evidence, read_json(root, name))
        if result is not None:
            accepted.append(result)
        else:
            excluded.append({"year": r["year"], "code": r["code"], "reason": r["status"] if r["status"] != "paired" else "replayEvidenceUnmatched"})
    groups = {"pooled": summarize(accepted, len(planned))} | {
        str(y): summarize([r for r in accepted if r["year"] == y], sum(r["year"] == y for r in planned)) for y in plan["cohorts"]}
    return {"schema": 1, "mode": "archivedEpsAndMultipleAssumptionReference", "asOf": "2026-12-17",
            "executionEnabled": False, "changesValuation": False, "changesSelectionRules": False,
            "metric": "Nine-month reported basic EPS; annualized EPS proxy multiplies by 4/3, not TTM or normalized cash",
            "model": {"years": YEARS, "requiredReturnPct": 12, "feeBpsPerSide": 25, "growthGridPct": list(GROWTH), "multipleGrid": list(MULTIPLES)},
            "limitations": ["Frozen active historical candidates, not an independent holdout", "Only previous verified two-vendor endpoint status plus retained hashed primary marks are replayed; no new vendor lookup", "Reported basic EPS proxy differs from normal earnings, diluted EPS and cash flow", "Observed market multiple is not a fair or transferable terminal multiple; do not optimize the production policy on these cases"],
            "originalResultSha256": sha256(path_under(root, "growth-realized-eps-results.json").read_bytes()).hexdigest(),
            "verifiedHashCount": len(hashes), "coverage": dict(Counter(r["reason"] for r in excluded)) | {"paired": len(accepted)},
            "groups": groups, "rows": accepted, "excluded": excluded, "ownAnnualHynix": actual_annual_hynix(root)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(research(args.archive), ensure_ascii=True, indent=2)
    if args.output:
        args.output.write_text(result+"\n", encoding="utf-8")
    else:
        print(result)


if __name__ == "__main__":
    main()
