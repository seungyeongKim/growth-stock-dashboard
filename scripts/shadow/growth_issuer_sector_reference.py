"""Attach archived issuer and peer observations without authorizing growth or fair multiples."""

from functools import lru_cache
import json
from pathlib import Path
import re
from math import isfinite
import growth_fundamental_history as fundamental


REFERENCE = Path(__file__).resolve().parents[2] / "research/growth-issuer-sector-basis-2026-12-17.json"
INVESTMENT = REFERENCE.with_name("growth-annual-investment-reference-2026-12-22.json")


def count(n, maximum):
    return type(n) is int and 0 <= n <= maximum


def positive(n):
    return type(n) in (int, float) and 0 < n < 1e20


def valid(report, session):
    return (isinstance(report, dict) and report.get("schema") == 1 and report.get("mode") == "archivedIssuerAndIndustryValuationReference" and
            report.get("executionEnabled") is False and report.get("changesValuation") is False and report.get("changesSelectionRules") is False and
            isinstance(session, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", session)) and report.get("asOf") == "2026-12-17" <= session and
            all(isinstance(report.get(k), dict) for k in ("issuerHistories", "auditedAnnualSeries", "historicalMultiples", "screenedCurrentMultiples")))


@lru_cache(maxsize=1)
def load():
    try:
        report = json.loads(REFERENCE.read_bytes())
    except (OSError, ValueError):
        return None
    return report if valid(report, "2026-12-17") else None


def range_ref(r):
    if not isinstance(r, dict) or type(r.get("n")) is not int or r["n"] < 0:
        return None
    if r["n"] == 0:
        return {"n": 0, "min": None, "median": None, "max": None}
    if all(positive(r.get(k)) for k in ("min", "median", "max")) and r["min"] <= r["median"] <= r["max"]:
        return {k: r[k] for k in ("n", "min", "median", "max")}
    return None


def summarize_history(item, corp, scope):
    if (not isinstance(item, dict) or item.get("corp") != corp or item.get("scope") != scope or item.get("usedForValuation") is not False or
            item.get("normalizedEarningsVerified") is not False or not isinstance(item.get("points"), list)):
        return None
    ys = [p.get("year") for p in item["points"] if isinstance(p, dict)]
    if len(ys) != len(item["points"]) or not ys or not all(type(y) is int and 2016 <= y <= 2026 for y in ys) or ys != sorted(set(ys)):
        return None
    n = sum(b == a+1 for a, b in zip(ys, ys[1:]))
    if (item.get("oneYearComparisons") != n or not count(item.get("bothGrewComparisons"), n) or not count(item.get("operatingDeclines"), n) or
            not count(item.get("nonPositiveOperatingYears"), len(ys)) or not count(item.get("longestConsecutiveBothGrowth"), item["bothGrewComparisons"])):
        return None
    result = {k: item[k] for k in ("oneYearComparisons", "bothGrewComparisons", "operatingDeclines", "nonPositiveOperatingYears",
                                   "longestConsecutiveBothGrowth")} | {"observedYears": ys, "missingCalendarYears": ys[-1]-ys[0]+1-len(ys)}
    first, last = item["points"][0], item["points"][-1]
    if ys[-1] > ys[0] and all(positive(p.get(k)) for p in (first, last) for k in ("salesWon", "operatingWon")):
        result["endpointGrowthPct"] = {k: round(((last[k]/first[k])**(1/(ys[-1]-ys[0]))-1)*100, 2) for k in ("salesWon", "operatingWon")}
    if len(ys) > 1 and all(type(p.get("operatingWon")) in (int, float) and isfinite(p["operatingWon"]) for p in item["points"]):
        peak = max(item["points"], key=lambda p: p["operatingWon"])
        if positive(peak["operatingWon"]) and last["operatingWon"] < peak["operatingWon"]:
            result["peakToLatestOperatingPct"] = {"peakYear": peak["year"], "latestYear": last["year"],
                                                  "changePct": round((last["operatingWon"]/peak["operatingWon"]-1)*100, 2)}
    return result


def annual_reference(item, corp, scope):
    if (not isinstance(item, dict) or item.get("corp") != corp or item.get("scope") != scope or item.get("usedForValuation") is not False or
            not isinstance(item.get("points"), list) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item.get("asOf") or "")):
        return None
    ys = [p.get("year") for p in item["points"] if isinstance(p, dict)]
    if len(ys) < 2 or len(ys) != len(item["points"]) or not all(type(y) is int and 2016 <= y <= 2026 for y in ys) or ys != list(range(ys[0], ys[-1]+1)):
        return None
    if (item.get("oneYearComparisons") != len(ys)-1 or not count(item.get("nonPositiveOperatingYears"), len(ys)) or
            not count(item.get("negativeAfterTangibleYears"), len(ys)) or not count(item.get("bothGrewComparisons"), len(ys)-1)):
        return None
    result = {k: item[k] for k in ("asOf", "oneYearComparisons", "bothGrewComparisons", "nonPositiveOperatingYears",
                                   "negativeAfterTangibleYears")} | {"firstYear": ys[0], "lastYear": ys[-1]}
    eps = [p.get("dilutedEpsWon") for p in item["points"]]
    if all(type(v) in (int, float) and isfinite(v) for v in eps):
        result["dilutedEpsIncreasedFromPositive"] = sum(b > a > 0 for a, b in zip(eps, eps[1:]))
        result["nonPositiveDilutedEpsYears"] = sum(v <= 0 for v in eps)
    return result


@lru_cache(maxsize=1)
def investment_reference():
    try:
        return json.loads(INVESTMENT.read_bytes())
    except (OSError, ValueError):
        return {}


def annual_investment(item, recorded):
    if (not isinstance(recorded,dict) or recorded.get("usedForValuation") is not False or
            any(recorded.get(k) != item.get(k) for k in ("corp","scope","asOf","sourceSha256")) or
            not isinstance(recorded.get("points"),list) or len(recorded["points"]) != len(item["points"])):
        return None
    try:
        for a,b in zip(item["points"],recorded["points"],strict=True):
            if ({k:v for k,v in b.items() if k not in {"cfoWon","grossTangibleSpendWon"}} != a or
                    not fundamental.signed(b["cfoWon"]) or not fundamental.signed(b["grossTangibleSpendWon"]) or
                    b["grossTangibleSpendWon"] < 0 or b["cfoWon"]-b["grossTangibleSpendWon"] != b["cashAfterTangibleWon"]):
                return None
        return {"basis":"auditedAnnualCashAfterTangibleOnly","usedForValuation":False,"projectPaybackVerified":False,
                "normalizationVerified":False,"asOf":recorded["asOf"],"points":recorded["points"],
                "recovery":fundamental.recovery(recorded["points"],"cashAfterTangibleWon")}
    except (KeyError,TypeError,ValueError):
        return None


def assess(report, code, corp, scope, market, industry, receipt, session):
    if (not valid(report, session) or not isinstance(code, str) or not re.fullmatch(r"[0-9A-Z]{6}", code) or
            not isinstance(corp, str) or not re.fullmatch(r"[0-9]{8}", corp) or scope not in ("CFS", "OFS") or
            market not in ("KOSPI", "KOSDAQ")):
        return None
    result = {"asOf": report["asOf"], "usedForValuation": False, "futureGrowthForecastVerified": False, "terminalMultipleVerified": False}
    h = report["issuerHistories"].get(f"{code}:{scope}")
    if own := summarize_history(h, corp, scope):
        result["issuerReportedHistory"] = own
        # This is the issuer's old WICS classification, not a current classification.
        p = h.get("historicalPeerReference")
        if isinstance(p, dict) and type(p.get("entryYear")) is int and p.get("entryMarket") == {"KOSPI": "Y", "KOSDAQ": "K"}[market]:
            r = range_ref(p.get("exitProxy"))
            if r and type(p.get("peerCount")) is int and count(r["n"], p["peerCount"]):
                result["historicalIndustryPeers"] = {"entryYear": p["entryYear"], "peerCount": p["peerCount"],
                                                     "observedPositiveExitCount": r["n"], "exitProxyMin": r["min"], "exitProxyMax": r["max"]}
    if annual := annual_reference(report["auditedAnnualSeries"].get(code), corp, scope):
        result["annualOriginalHistory"] = annual
        if session >= "2026-12-22" and (invest := annual_investment(report["auditedAnnualSeries"][code],investment_reference().get(code))):
            result["annualInvestmentRecovery"] = invest
    current = report["screenedCurrentMultiples"]
    by_code = current.get("byCode")
    candidate = by_code.get(code) if isinstance(by_code, dict) else None
    if (isinstance(candidate, dict) and candidate.get("corp") == corp and candidate.get("scope") == scope and candidate.get("market") == market and
            candidate.get("industry") == industry and isinstance(industry, str) and industry and candidate.get("receipt") == receipt and
            candidate.get("usedForValuation") is False and candidate.get("terminalMultipleVerified") is False and
            current.get("peerBasis") == "screenedShortlistSameKindIndustryMarketScopeSize" and candidate.get("quoteDate") == "2026-12-16"):
        stats = range_ref(candidate.get("peerPerProxy"))
        n = candidate.get("peerCount")
        if stats and type(n) is int and n >= 0 and count(candidate.get("peerNonPositiveNet"), n) and stats["n"] + candidate["peerNonPositiveNet"] == n:
            result["screenedIndustryPeers"] = {"quoteDate": candidate["quoteDate"], "industry": industry, "peerCount": n,
                                               "positiveNetCount": stats["n"], "observedPerProxy": stats}
    return result
