"""Offline durability and industry multiple diagnostics from previously frozen archives."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
import json
from math import log
from pathlib import Path
from statistics import median

import compare_growth_wics_archived as wics
from compare_growth_selection_matched import number, receipt_on_time
from growth_selection_audit import digest
import growth_industry_archive as industry_archive
from review_growth_assumption_basis import research as eps_research, qrange, verify_hashes
from review_growth_quality_preference import load_previous_cohorts


ROOT = Path(__file__).resolve().parents[1]
AS_OF = "2026-12-17"
YEARS = (2016, 2019, 2021)
POINTS = {"base": 0, "y1": 1, "y3": 3, "y5": 5, "y10": 10}


def read(path):
    return json.loads(path.read_bytes())


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def company_history(rows):
    """A single issuer and scope; refuse conflicting overlapping fiscal years."""
    identity = {(r["code"], r["corp"], r["scope"]) for r in rows}
    if len(identity) != 1:
        raise ValueError("Mixed issuer or accounting scope")
    points, conflicts = {}, set()
    for row in rows:
        for key, delta in POINTS.items():
            year = row["cohort"] + delta
            point = row.get(key)
            if (year > 2026 or not isinstance(point, dict) or
                    not receipt_on_time(point.get("receipt"), date(year, 9, 30), date(year, 11, 20)) or
                    not all(number(point.get(k)) for k in ("sales", "op")) or point["sales"] < 0):
                continue
            clean = {"year": year, "receipt": point["receipt"], "salesWon": point["sales"], "operatingWon": point["op"]}
            if year in points and points[year] != clean:
                conflicts.add(year)
            points[year] = clean
    for year in conflicts:
        points.pop(year, None)
    points = dict(sorted(points.items()))
    periods = []
    for start, end in zip(points, list(points)[1:]):
        if end != start+1:
            continue
        a, b = points[start], points[end]
        periods.append({"from": start, "to": end, "bothGrew": b["salesWon"] > a["salesWon"] > 0 and
                        b["operatingWon"] > a["operatingWon"] > 0,
                        "operatingDeclined": b["operatingWon"] < a["operatingWon"]})
    longest = run = 0
    prior = None
    for p in periods:
        run = (run+1 if prior == p["from"] else 1) if p["bothGrew"] else 0
        longest = max(longest, run)
        prior = p["to"]
    code, corp, scope = next(iter(identity))
    return {"code": code, "corp": corp, "scope": scope, "points": list(points.values()), "conflictingYears": sorted(conflicts),
            "oneYearComparisons": len(periods), "bothGrewComparisons": sum(p["bothGrew"] for p in periods),
            "operatingDeclines": sum(p["operatingDeclined"] for p in periods),
            "nonPositiveOperatingYears": sum(p["operatingWon"] <= 0 for p in points.values()),
            "longestConsecutiveBothGrowth": longest, "usedForValuation": False, "normalizedEarningsVerified": False}


def dated_groups(archive, cache, reference, cohort_paths):
    verified, provisional, hashes = {}, {}, []
    for path in cohort_paths:
        raw = read(path)
        year = raw["year"]
        expected = next(v for v in reference["inputs"] if v["cutoff"] == raw["cutoff"])
        day = date.fromisoformat(expected["wicsSession"])
        members = defaultdict(list)
        if file_hash(path) != expected["cohortSha256"]:
            raise ValueError("Cohort digest changed")
        for source in expected["wicsResponses"]:
            sector = source["sector"]
            p = cache / f"wics-{day}-{sector}.json"
            if file_hash(p) != source["sha256"]:
                raise ValueError("Frozen WICS response changed")
            # All 84 files must already exist; constituents cannot fetch a missing file.
            items, actual = wics.constituents(day, sector, cache)
            if actual != source:
                raise ValueError("WICS receipt count changed")
            for item in items:
                members[item["CMP_CD"]].append((item["CMP_KOR"], item["IDX_CD"]))
        board_path = archive / f"growth-dated-board-evidence-49990549407/boards-{year}.json"
        rows, _ = wics.cohort_rows(raw)
        records, proof = wics.read_boards(board_path, rows, path.read_bytes(), day)
        if proof != expected["boardEvidence"]:
            raise ValueError("Dated board proof changed")
        for row in rows:
            hits = members.get(row["code"], [])
            if len(hits) != 1 or wics.canonical(row["name"]) != wics.canonical(hits[0][0]):
                continue
            key = (year, row["corp"], row["code"])
            provisional[key] = hits[0][1]
            if classified := wics.attach_boards(row, members, records)[0]:
                verified[key] = {"entrySector": classified["industry"], "entryMarket": classified["market"], "scope": row["scope"],
                                 "entryReceipt": row["base"]["receipt"], "salesWon": row["base"]["sales"]}
        hashes.append({"cohort": year, "wicsResponsesVerified": len(expected["wicsResponses"]), "boardSha256": proof["sha256"]})
        if sum(k[0] == year for k in verified) != expected["confirmedBoard"]:
            raise ValueError("Dated market and sector coverage changed")
    return verified, provisional, hashes


def peer_groups(eps, classifications):
    groups, matched, reasons = defaultdict(list), [], Counter()
    for r in eps["rows"]:
        p = classifications.get((r["year"], r["corp"], r["code"]))
        if not p:
            reasons["datedSectorOrMarketMissing"] += 1
            continue
        if any(p[f] != r[g] for f, g in (("entryMarket", "market"), ("scope", "scope"), ("entryReceipt", "entryReceipt"))):
            reasons["historicalMarketOrScopeMismatch"] += 1
            continue
        item = r | p
        matched.append(item)
        groups[(p["entrySector"], p["entryMarket"], p["scope"])].append(item)
    def summary(rows):
        positive = [r for r in rows if r["exitEps9m"] > 0]
        return {"n": len(rows), "distinctIssuers": len({r["corp"] for r in rows}),
                "cohorts": sorted({r["year"] for r in rows}), "nonPositiveExitEps": len(rows)-len(positive),
                "entryMultipleProxy": qrange([r["entryAnnualizedNineMonthEpsMultiple"] for r in rows]),
                "exitMultipleProxy": qrange([r["exitAnnualizedNineMonthEpsMultiple"] for r in positive]),
                "terminalMultipleVerified": False}
    # Predict an observed proxy (not fair value) using only the other cohort,
    # same market/scope and baseline sales within factor two, excluding this issuer.
    comparisons = []
    for row in matched:
        if row["exitEps9m"] <= 0:
            continue
        def eligible(p):
            return (p["year"] != row["year"] and p["corp"] != row["corp"] and p["entryMarket"] == row["entryMarket"] and
                    p["scope"] == row["scope"] and row["salesWon"]/2 <= p["salesWon"] <= row["salesWon"]*2 and p["exitEps9m"] > 0)
        pool = [p for p in matched if eligible(p)]
        peers = [p for p in pool if p["entrySector"] == row["entrySector"]]
        if len({p["corp"] for p in peers}) < 3:
            continue
        actual = row["exitAnnualizedNineMonthEpsMultiple"]
        estimates = [median(p["exitAnnualizedNineMonthEpsMultiple"] for p in group) for group in (pool, peers)]
        comparisons.append({"code": row["code"], "year": row["year"], "pooledAbsoluteLogError": abs(log(estimates[0]/actual)),
                            "industryAbsoluteLogError": abs(log(estimates[1]/actual)), "sameIndustryPeers": len(peers)})
    sector = defaultdict(list)
    for p in matched:
        sector[p["entrySector"]].append(p)
    report = {"pairedEpsRows": len(eps["rows"]), "strictMatched": len(matched), "excluded": dict(reasons),
            "entrySectorMarketScopeGroups": [{"entrySector": k[0], "entryMarket": k[1], "scope": k[2]} | summary(v) for k, v in sorted(groups.items())],
            "sectorOnlyMixedScopeMarket": [{"entrySector": k} | summary(v) for k, v in sorted(sector.items())],
            "otherCohortComparison": {"minimumDistinctSizeMatchedPeers": 3, "comparable": len(comparisons),
                                     "prospectivePredictionVerified": False,
                                     "industryCloser": sum(r["industryAbsoluteLogError"] < r["pooledAbsoluteLogError"] for r in comparisons),
                                     "rows": comparisons}, "terminalMultipleVerified": False}
    return report, matched


def own_historical_peers(row, classification, matched):
    peers = [p for p in matched if p["corp"] != row["corp"] and p["year"] == row["cohort"] and
             all(p[k] == classification[k] for k in ("entrySector", "entryMarket", "scope")) and
             row["base"]["sales"]/2 <= p["salesWon"] <= row["base"]["sales"]*2]
    return {"entryYear": row["cohort"], "entryMarket": classification["entryMarket"], "peerCount": len(peers),
            "exitProxy": qrange([p["exitAnnualizedNineMonthEpsMultiple"] for p in peers if p["exitEps9m"] > 0])}


def scan_peers(scan, audit, listings):
    """Screened candidates alone are not an industry benchmark; preserve the date and denominator."""
    if (audit.get("executionEnabled") is not False or audit.get("scanSha256") != digest(scan) or audit.get("scanAt") != scan.get("updatedAt") or
            audit.get("auditSha256") != digest({k: v for k, v in audit.items() if k != "auditSha256"}) or
            scan.get("annualPeriod") != "2025 FY" or scan.get("recentPeriod") != "2026 Q3 누적"):
        raise ValueError("Frozen scan/audit mismatch")
    selected, excluded, planned = {}, Counter(), sum(len(t["items"]) for t in scan["tracks"].values())
    for track, data in scan["tracks"].items():
        for r in data["items"]:
            code = r["code"]
            trace = audit["rows"].get(code) or {}
            base = trace.get("rankBaseline") or {}
            board, industry, corp = listings.get(code, [None]*3)
            if (code in selected or r["track"] != track or trace.get("publishedRank") != r["rank"] or board != r["market"] or
                    industry != r["industry"] or not industry or not corp or any(trace.get(k) != r[k] for k in ("scope", "annualReceipt", "recentReceipt")) or
                    base.get("receipt") != r["recentReceipt"] or base.get("scope") != r["scope"] or base.get("periodEnd") != "2026-09-30" or
                    not number(base.get("salesWon")) or base["salesWon"] <= 0 or not number(r.get("marketCap")) or r["marketCap"] <= 0 or
                    not number(r.get("annualTotalNet"))):
                excluded["identityFinancialOrQuoteBasisUnmatched"] += 1
                continue
            quote = datetime.fromisoformat(r["priceTime"])
            if quote.date().isoformat() != "2026-12-16":
                excluded["quoteDateMismatch"] += 1
                continue
            net = r["annualTotalNet"]
            per = r["marketCap"]/net if net > 0 else None
            if per is not None and (not number(r.get("annualPer")) or abs(per-r["annualPer"]) > 0.051):
                excluded["multipleProxyMismatch"] += 1
                continue
            selected[code] = {"code": code, "corp": corp, "scope": r["scope"], "market": board, "industry": industry,
                              "salesWon": base["salesWon"], "per": per, "receipt": r["recentReceipt"], "quoteDate": quote.date().isoformat()}
    result = {}
    for code, r in selected.items():
        candidates = [p for p in selected.values() if p["corp"] != r["corp"] and
                      all(p[k] == r[k] for k in ("market", "scope", "industry", "quoteDate")) and r["salesWon"]/2 <= p["salesWon"] <= r["salesWon"]*2]
        result[code] = r | {"peerCount": len(candidates), "peerNonPositiveNet": sum(p["per"] is None for p in candidates),
                            "peerPerProxy": qrange([p["per"] for p in candidates if p["per"] is not None]), "usedForValuation": False,
                            "terminalMultipleVerified": False}
    return {"scanAt": audit["scanAt"], "scanSha256": audit["scanSha256"], "plannedShortlistCount": planned, "auditedShortlistCount": len(selected),
            "excluded": dict(excluded), "peerBasis": "screenedShortlistSameKindIndustryMarketScopeSize", "byCode": result}


def annual_series(archive, eps, listings):
    """Use original annual comparisons separately from the nine-month cohort series."""
    sources = {}
    for code, filename in (("000660", "growth-hynix-cycle-valuation-results.json"), ("089970", "growth-vm-cycle-value-results.json")):
        path = archive / filename
        original = read(path)
        verify_hashes(archive, original if code == "000660" else {"hashes": original["sourceHashes"]})
        points = []
        if code == "000660":
            annual = {r["year"]: r for r in original["auditedFilings"] if r["months"] == 12}
            eps_rows = {r["fiscalYear"]: r for r in eps["ownAnnualHynix"]["observations"]}
            for year, a in sorted(annual.items()):
                f = original["annual"][str(year)]
                if (a["source"] != eps_rows[year]["source"] or any(f[k] != a["values"][k][0] for k in
                        ("sales", "operatingProfit", "operatingCash", "tangibleCashPurchases")) or
                        f["cashAfterTangibleWon"] != f["operatingCash"]-f["tangibleCashPurchases"] or
                        (year < max(annual) and not all(annual[year+1]["values"][k][1] == a["values"][k][0] for k in a["values"]))):
                    raise ValueError("Annual Hynix comparative mismatch")
                points.append({"year": year, "salesWon": f["sales"], "operatingWon": f["operatingProfit"],
                               "cashAfterTangibleWon": f["cashAfterTangibleWon"], "dilutedEpsWon": eps_rows[year]["annualDilutedEpsWon"],
                               "source": a["source"]})
        else:
            plan = read(archive / "growth-vm-cycle-value-plan.json")
            if plan["code"] != code or plan["sources"] != original["sources"] or original["productionChanged"] is not False or original["orderAuthorized"] is not False:
                raise ValueError("VM archived basis mismatch")
            previous = None
            for y, f in sorted(original["annual"].items()):
                if (f["afterTangibleCashWon"] != f["cfoWon"][0]-f["grossTangibleCapexWon"][0] or
                        (previous is not None and (any(previous["profit"][k][0] != f["profit"][k][1] for k in ("sales", "op")) or
                         any(previous[k][0] != f[k][1] for k in ("cfoWon", "grossTangibleCapexWon"))))):
                    raise ValueError("Annual VM comparative mismatch")
                points.append({"year": int(y), "salesWon": f["profit"]["sales"][0], "operatingWon": f["profit"]["op"][0],
                               "cashAfterTangibleWon": f["afterTangibleCashWon"], "source": original["sources"]["FY"+y[-2:]]})
                previous = f
        if not points or any(not number(p[k]) for p in points for k in ("salesWon", "operatingWon", "cashAfterTangibleWon")):
            raise ValueError("Annual series missing")
        sources[code] = {"corp": listings[code][2], "scope": "CFS", "asOf": original["asOf"], "points": points,
                         "sourceSha256": file_hash(path), "usedForValuation": False,
                         "nonPositiveOperatingYears": sum(p["operatingWon"] <= 0 for p in points),
                         "negativeAfterTangibleYears": sum(p["cashAfterTangibleWon"] < 0 for p in points),
                         "bothGrewComparisons": sum(b["salesWon"] > a["salesWon"] > 0 and b["operatingWon"] > a["operatingWon"] > 0
                                                   for a, b in zip(points, points[1:])),
                         "oneYearComparisons": len(points)-1}
    return sources


def research(archive, cache):
    paths = [archive / f"long-growth-45557103694/{y}/cohort-{y}.json" for y in YEARS]
    rows, inputs = load_previous_cohorts(paths)
    dated = read(ROOT / "research/growth-selection-dated-market-2026-12-17.json")
    verified, provisional, source_hashes = dated_groups(archive, cache, dated, paths)
    eps = read(ROOT / "research/growth-assumption-basis-2026-12-17.json")
    if eps_research(archive) != eps:
        raise ValueError("Archived EPS replay does not match")
    historical, matched = peer_groups(eps, verified)
    snapshot = read(ROOT / "research/growth-industry-snapshots/2026-12-17.json")
    listings = industry_archive.validate(snapshot, date.fromisoformat(AS_OF))
    grouped = defaultdict(list)
    for r in rows:
        if r["scope"] in ("CFS", "OFS") and listings.get(r["code"], [None]*3)[2] == r["corp"]:
            grouped[(r["code"], r["corp"], r["scope"])].append(r)
    companies = {}
    for (code, corp, scope), members in sorted(grouped.items()):
        hist = company_history(members)
        candidates = [r for r in members if (r["cohort"], corp, code) in verified]
        if candidates:
            row = max(candidates, key=lambda r: r["cohort"])
            hist["historicalPeerReference"] = own_historical_peers(row, verified[(row["cohort"], corp, code)], matched)
        companies[f"{code}:{scope}"] = hist
    peers = scan_peers(read(ROOT / "data/market-growth-scan.json"), read(ROOT / "research/growth-selection-latest.json"), listings)
    return {"schema": 1, "mode": "archivedIssuerAndIndustryValuationReference", "asOf": AS_OF,
            "executionEnabled": False, "changesValuation": False, "changesSelectionRules": False,
            "sources": inputs, "historicalIndustryInputs": source_hashes, "datedIndustryCoverage": len(provisional),
            "datedIndustryAndMarketCoverage": len(verified), "epsReferenceSha256": file_hash(ROOT / "research/growth-assumption-basis-2026-12-17.json"),
            "currentKindSnapshotSha256": snapshot["snapshotSha256"], "issuerHistories": companies,
            "auditedAnnualSeries": annual_series(archive, eps, listings),
            "historicalMultiples": historical, "screenedCurrentMultiples": peers,
            "limitations": ["Reported nine-month operating profit, not normalized owner earnings or per-share earnings",
                            "Same entity and accounting-scope label does not prove constant consolidation composition",
                            "Industry refers to the dated entry WICS group, not necessarily the exit or current industry",
                            "Current shortlist uses reported total annual net, not normalized owner earnings, and is not the whole market",
                            "Price proxy observations do not establish a fair future exit multiple or authorize forecasts"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--wics-cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = research(args.archive, args.wics_cache)
    args.output.write_text(json.dumps(result, ensure_ascii=True, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
