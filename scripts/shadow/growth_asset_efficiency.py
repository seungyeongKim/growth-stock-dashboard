"""Compare reported asset use and balance-sheet capacity, not forecast ROIC."""

from datetime import date
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_filing_notes as notes
import growth_momentum as momentum
from growth_cash_drivers import UNITS, unit, pair
from growth_shareholder_growth import HEADING as INCOME, PERIOD, expected_dates, number
from growth_value_scenarios import MAX_SAFE


SEED = Path(__file__).resolve().parents[2] / "research/growth-asset-efficiency-originals-2026-12-23.json"
BALANCE = re.compile(r"(?:2|4)-[0-9]+\.(연결)?재무상태표")
EQUITY = re.compile(r"(?:2|4)-[0-9]+\.(연결)?자본변동표")
DATE = re.compile(r"제\d+기(?:3분기|반기)?말(\d{4})\.(\d{2})\.(\d{2})현재")
NOTE_SUFFIX = r"(?:\(주\d+(?:,\d+)*\))?"
BALANCE_ROWS = {
    "assets": r"자산총계", "currentAssets": r"유동자산", "noncurrentAssets": r"비유동자산",
    "liabilities": r"부채총계", "currentLiabilities": r"유동부채", "noncurrentLiabilities": r"비유동부채",
    "equity": r"자본총계", "totalLiabilitiesAndEquity": r"(?:자본과부채|부채및자본|자본및부채|부채와자본)총계",
    "cash": r"현금및현금성자산", "retained": r"이익잉여금(?:\(결손금\))?", "tangible": r"유형자산",
}
REQUIRED = set(BALANCE_ROWS) - {"retained", "tangible"}
INCOME_ROWS = {"sales": r"(?:매출액|영업수익|수익(?:\(매출액\))?)", "operating": r"영업이익(?:\(손실\))?|영업손실"}


def matches(pattern, label):
    return bool(re.fullmatch("(?:"+pattern+")"+NOTE_SUFFIX, label))


def sections(blocks, heading, scope, date_pattern):
    groups = []
    group = None
    legacy = False
    title = {BALANCE:r"(연결)?재무상태표",EQUITY:r"(연결)?자본변동표"}.get(
        heading,r"(연결)?(?:포괄)?손익계산서(?:\(포괄손익계산서\))?")
    for i, (kind, raw, table) in enumerate(blocks, 1):
        v = [notes.compact(s) for s in raw]
        if kind == "heading":
            m = heading.fullmatch(v[0]) if len(v) == 1 else None
            legacy = v == ["2.연결재무제표" if scope == "CFS" else "4.재무제표"]
            group = {"dates": [], "units": [], "tables": {}} if m and bool(m[1]) == (scope == "CFS") else None
            if group is not None:
                groups.append(group)
            continue
        if legacy and kind == "row" and len(v) == 1 and re.fullmatch(r"(연결)?(?:재무상태표|(?:포괄)?손익계산서|자본변동표|현금흐름표)(?:\(포괄손익계산서\))?",v[0]):
            m = re.fullmatch(title,v[0])
            group = {"dates":[],"units":[],"tables":{}} if m and bool(m[1]) == (scope == "CFS") else None
            if group is not None:
                groups.append(group)
        if group is None or kind != "row":
            continue
        if len(v) == 1:
            if m := date_pattern.fullmatch(v[0]) if date_pattern is DATE else date_pattern.search(v[0]):
                try:
                    dates = [date(*map(int, m.groups()[j:j+3])) for j in range(0, len(m.groups()), 3)]
                    group["dates"].append(dates[0] if len(dates) == 1 else tuple(dates))
                except ValueError:
                    group["dates"].append(None)
            if u := unit(v[0]):
                group["units"].append(u)
        if table is not None:
            group["tables"].setdefault(table, []).append((i,v))
    return groups


def fields(rows, patterns):
    found = {}
    for key, pattern in patterns.items():
        candidates = [r for r in rows if matches(pattern, r["label"])]
        if len(candidates) == 1:
            found[key] = candidates[0]
    return found


def consistent_balance(rows):
    if not REQUIRED <= set(rows):
        return False
    for p in ("current","comparative"):
        a = {k: v[p] for k,v in rows.items()}
        if (a["assets"] <= 0 or min(a[k] for k in REQUIRED-{"equity"}) < 0 or
                a["assets"] != a["currentAssets"]+a["noncurrentAssets"] or
                a["liabilities"] != a["currentLiabilities"]+a["noncurrentLiabilities"] or
                a["assets"] != a["liabilities"]+a["equity"] or
                a["assets"] != a["totalLiabilitiesAndEquity"] or a["cash"] > a["currentAssets"] or
                "tangible" in a and not 0 <= a["tangible"] <= a["noncurrentAssets"]):
            return False
    return True


def parse_balance(blocks, scope, end):
    out = []
    suffix = "3분기말" if end.month == 9 else "반기말"
    for g in sections(blocks, BALANCE, scope, DATE):
        if g["dates"] != [end,date(end.year-1,12,31)] or len(g["units"]) != 1:
            continue
        for table in g["tables"].values():
            headers = []
            for i,v in table:
                if len(v) == 3 and v[0] == "":
                    a,b = re.fullmatch(r"제(\d+)기"+suffix,v[1]),re.fullmatch(r"제(\d+)기말",v[2])
                    if a and b and int(a[1]) == int(b[1])+1:
                        headers.append(i)
            if len(headers) != 1:
                continue
            rows = fields([r for i,v in table if i > headers[0] and (r := pair(i,v))],BALANCE_ROWS)
            if consistent_balance(rows):
                out.append({"unitWon":g["units"][0],"rows":rows})
    return out[0] if len(out) == 1 else None


def parse_income(blocks, scope, end):
    out = []
    month = "3개월"
    for g in sections(blocks, INCOME, scope, PERIOD):
        if g["dates"] != expected_dates(end) or len(g["units"]) != 1:
            continue
        for table in g["tables"].values():
            header = [i for i,v in table if v == [month,"누적",month,"누적"]]
            if len(header) != 1:
                continue
            rows = fields([r for i,v in table if i > header[0] and len(v) == 5 and
                           (r := pair(i,[v[0],v[2],v[4]]))],INCOME_ROWS)
            if set(rows) == set(INCOME_ROWS) and min(rows["sales"][k] for k in ("current","comparative")) > 0:
                out.append({"unitWon":g["units"][0],"rows":rows})
    return out[0] if len(out) == 1 else None


def equity_check(proof, balance, end):
    try:
        u = proof["unitWon"]
        if type(u) is not int or u not in UNITS.values():
            return False
        start,finish = proof["opening"],proof["closing"]
        rows = proof["rows"]
        if not rows or start["label"] != f"{end.year}.01.01(기초자본)" or finish["label"] != end.strftime("%Y.%m.%d")+"(기말자본)":
            return False
        all_rows = [start,*rows,finish]
        blocks = [v["block"] for v in all_rows]
        if (any(type(i) is not int or i<=0 for i in blocks) or sorted(set(blocks)) != blocks or
                any(not isinstance(v["label"],str) or any(type(v[k]) is not int or abs(v[k])*u>MAX_SAFE for k in ("equity","retained")) for v in all_rows)):
            return False
        for k in ("equity","retained"):
            if (start[k]*u != balance["rows"][k]["comparative"]*balance["unitWon"] or
                    finish[k]*u != balance["rows"][k]["current"]*balance["unitWon"] or
                    start[k]+sum(v[k] for v in rows) != finish[k]):
                return False
        return True
    except (KeyError,TypeError,ValueError):
        return False


def parse_equity(blocks, scope, end, balance):
    """Reconcile the retained-earnings and total-equity columns to both balance dates."""
    if "retained" not in balance["rows"]:
        return None
    out = []
    opening,closing = f"{end.year}.01.01(기초자본)",end.strftime("%Y.%m.%d")+"(기말자본)"
    for g in sections(blocks,EQUITY,scope,PERIOD):
        if g["dates"] != expected_dates(end) or len(g["units"])!=1:
            continue
        for table in g["tables"].values():
            start = [j for j,(_,v) in enumerate(table) if v and v[0]==opening]
            finish = [j for j,(_,v) in enumerate(table) if v and v[0]==closing]
            if len(start)!=1 or len(finish)!=1 or start[0]>=finish[0]:
                continue
            length = len(table[start[0]][1])
            indexes = set()
            for _,header in table[:start[0]]:
                for j,label in enumerate(header):
                    if matches(BALANCE_ROWS["retained"],label):
                        indexes.add(j if header[0]=="" else j+1)
            for col in indexes:
                if not 0<col<length-1:
                    continue
                rows = []
                for i,v in table[start[0]:finish[0]+1]:
                    if len(v)!=length or (e:=number(v[-1])) is None or (r:=number(v[col])) is None:
                        rows = []
                        break
                    rows.append({"block":i,"label":v[0],"equity":e,"retained":r})
                if len(rows)>2:
                    proof = {"unitWon":g["units"][0],"opening":rows[0],"closing":rows[-1],"rows":rows[1:-1]}
                    if equity_check(proof,balance,end):
                        out.append(proof)
    return out[0] if len(out)==1 else None


def read_report(raw, receipt, scope, period_end, observed):
    try:
        end = date.fromisoformat(period_end); filed = momentum.receipt_day(receipt)
        if scope not in {"CFS","OFS"} or (end.month,end.day) not in {(6,30),(9,30)} or not filed or not end <= filed < date.fromisoformat(observed):
            return None
        body = notes.verified_body((raw or {}).get("originalDocuments") or {},receipt)
        parser = notes.Blocks(); parser.feed(notes.text_bytes(body)); parser.flush()
        b,i = parse_balance(parser.blocks,scope,end),parse_income(parser.blocks,scope,end)
        if b and i:
            r = {"receipt":receipt,"scope":scope,"periodEnd":period_end,"observedOn":observed,
                 "documentSha256":notes.sha(body),"source":notes.PUBLIC+receipt,"balance":b,"income":i}
            if movements := parse_equity(parser.blocks,scope,end,b):
                r["equityMovement"] = movements
            return r if valid_report(r) else None
    except (ValueError,KeyError,TypeError,OSError,AttributeError):
        return None
    return None


def valid_report(r):
    try:
        end = date.fromisoformat(r["periodEnd"]); filed = momentum.receipt_day(r["receipt"])
        if (r["scope"] not in {"CFS","OFS"} or (end.month,end.day) not in {(6,30),(9,30)} or
                not filed or not end <= filed < date.fromisoformat(r["observedOn"]) or
                not re.fullmatch(r"[0-9a-f]{64}",r["documentSha256"]) or r["source"] != notes.PUBLIC+r["receipt"]):
            return False
        used_blocks = set()
        for section, labels in (("balance",BALANCE_ROWS),("income",INCOME_ROWS)):
            d = r[section]; u = d["unitWon"]; rows = d["rows"]
            if type(u) is not int or u not in UNITS.values() or not isinstance(rows,dict) or set(rows)-set(labels):
                return False
            for k,v in rows.items():
                if (not matches(labels[k],v["label"]) or type(v["block"]) is not int or v["block"] <= 0 or
                        v["block"] in used_blocks or any(type(v[p]) is not int or abs(v[p])*u > MAX_SAFE for p in ("current","comparative"))):
                    return False
                used_blocks.add(v["block"])
        b,i = r["balance"]["rows"],r["income"]["rows"]
        return (consistent_balance(b) and set(i) == set(INCOME_ROWS) and min(i["sales"][k] for k in ("current","comparative")) > 0 and
                ("equityMovement" not in r or equity_check(r["equityMovement"],r["balance"],end)))
    except (ValueError,KeyError,TypeError,AttributeError):
        return False


def amounts(r, section, column):
    d = r[section]
    return {k:v[column]*d["unitWon"] for k,v in d["rows"].items()}


def bps(value, denominator):
    return round(Fraction(value*10000, denominator)) if denominator > 0 else None


def snapshot(b):
    return {k:v for k,v in {"currentRatioBps":bps(b["currentAssets"],b["currentLiabilities"]),
                            "cashToCurrentLiabilitiesBps":bps(b["cash"],b["currentLiabilities"]),
                            "liabilitiesToEquityBps":bps(b["liabilities"],b["equity"])}.items() if v is not None}


def period(r):
    a,b = (amounts(r,"balance",k) for k in ("current","comparative"))
    i = amounts(r,"income","current")
    return {"openingAssetsWon":b["assets"],"closingAssetsWon":a["assets"],"averageAssetsTwiceWon":a["assets"]+b["assets"],
            "salesWon":i["sales"],"operatingWon":i["operating"],
            "turnoverBps":bps(2*i["sales"],a["assets"]+b["assets"]),
            "operatingReturnOnAverageAssetsBps":bps(2*i["operating"],a["assets"]+b["assets"]),
            "operatingMarginBps":bps(i["operating"],i["sales"])}


def bridge(a,b):
    # Exact sequential arithmetic, not causal attribution or ROIC.
    asset0,asset1 = (Fraction(v["averageAssetsTwiceWon"],2) for v in (b,a))
    turnover0,turnover1 = (Fraction(v["salesWon"],1)/c for v,c in ((b,asset0),(a,asset1)))
    margin0 = Fraction(b["operatingWon"],b["salesWon"])
    scale = round((asset1-asset0)*turnover0*margin0)
    turnover = round(asset1*(turnover1-turnover0)*margin0)
    change = a["operatingWon"]-b["operatingWon"]
    return {"operatingChangeWon":change,"assetScaleEffectWon":scale,"assetTurnoverEffectWon":turnover,
            "operatingMarginEffectWon":change-scale-turnover,"averageAssetsGrowthBps":bps(asset1-asset0,asset0),
            "salesGrowthBps":bps(a["salesWon"]-b["salesWon"],b["salesWon"])}


def compare(current, prior):
    if not valid_report(current):
        return None
    end = date.fromisoformat(current["periodEnd"])
    if not (valid_report(prior) and prior["scope"] == current["scope"] and
            prior["periodEnd"] == end.replace(year=end.year-1).isoformat() and prior["receipt"] < current["receipt"]):
        prior = None
    a,b = (amounts(current,"balance",k) for k in ("current","comparative"))
    now = period(current)
    out = {"schema":1,"basis":"reportedAverageTotalAssetEfficiency","usedForValuation":False,"forecastVerified":False,
           "investedCapitalVerified":False,"financingCashVerified":False,"current":current,"prior":prior,
           "currentPeriod":now,"closingBalanceWon":a,"openingBalanceWon":b,
           "closingRatios":snapshot(a),"openingRatios":snapshot(b),
           "balanceChangeWon":{k:a[k]-b[k] for k in a if k in b},
           "comparisonState":"priorOriginalPending" if not prior else "directMismatch"}
    if prior:
        reported = amounts(current,"income","comparative")
        direct = amounts(prior,"income","current")
        if reported == direct:
            old = period(prior)
            out.update(comparisonState="directMatched",priorPeriod=old,operatingChangeBridge=bridge(now,old))
    if movement := current.get("equityMovement"):
        u = movement["unitWon"]
        out["equityMovementsWon"] = [{"label":r["label"],"equityWon":r["equity"]*u,"retainedWon":r["retained"]*u}
                                     for r in movement["rows"] if r["equity"] or r["retained"]]
    checks = []
    if out["comparisonState"] != "directMatched":
        checks.append("samePeriodAssetEfficiencyPending")
    elif out["operatingChangeBridge"]["averageAssetsGrowthBps"] > 0:
        if now["turnoverBps"] < out["priorPeriod"]["turnoverBps"]:
            checks.append("verifyUtilizationOfExpandedAssets")
        if now["operatingReturnOnAverageAssetsBps"] < out["priorPeriod"]["operatingReturnOnAverageAssetsBps"]:
            checks.append("verifyProfitYieldOnExpandedAssets")
    if a["equity"] <= 0 or a["currentAssets"] < a["currentLiabilities"]:
        checks.append("verifyNearTermFundingCapacity")
    if out["balanceChangeWon"].get("retained",0) < 0 < out["balanceChangeWon"]["equity"]:
        transfers = [r for r in out.get("equityMovementsWon",[]) if r["label"]=="자본조정전입" and r["equityWon"]==0 and r["retainedWon"]<0]
        checks.append("retainedEquityReclassificationObserved" if transfers else "reconcileEquityGrowthAndRetainedEarnings")
    if a["cash"] < b["cash"] and a["liabilities"] > b["liabilities"]:
        checks.append("reconcileLiquidityAndLiabilityGrowth")
    out["followupChecks"] = checks
    return out


def matches_facts(report, facts, column, key):
    """An independently captured API number may only differ by displayed rounding."""
    d = facts.get(key) or {}
    for label, name in (("sales","salesWon"),("operating","operatingWon")):
        actual = d.get(name)
        if type(actual) is int:
            stated = amounts(report,"income",column)[label]
            if abs(actual-stated)*2 > report["income"]["unitWon"]:
                return False
    return True


@lru_cache(maxsize=1)
def seeds():
    try:
        return json.loads(SEED.read_bytes())
    except (OSError,ValueError):
        return {}


def build(facts, raw, when, previous=None):
    try:
        receipt,scope,end = (facts[k] for k in ("recentReceipt","scope","periodEnd"))
        day = when.date().isoformat()
        if not facts.get("hasInterim") or not isinstance(facts.get("eventFlags"),list):
            return None
        pr = facts.get("priorPeriodReceipt")
        e = date.fromisoformat(end)
        current = read_report(raw,receipt,scope,end,day)
        prior = read_report(raw,pr,scope,e.replace(year=e.year-1).isoformat(),day)
        fresh = current is not None
        docs = (raw or {}).get("originalDocuments") or {}
        for old in (previous,seeds().get(receipt)):
            if not isinstance(old,dict) or old.get("usedForValuation") is not False:
                continue
            c,p = old.get("current"),old.get("prior")
            if (not valid_report(c) or (c["receipt"],c["scope"],c["periodEnd"]) != (receipt,scope,end) or
                    c["observedOn"] > day or current and current["documentSha256"] != c["documentSha256"]):
                continue
            if not current and not (docs.get(receipt) or {}).get("zipBase64"):
                current = c
            if current and not prior and not (docs.get(pr) or {}).get("zipBase64") and valid_report(p) and p["receipt"] == pr and p["observedOn"] <= day:
                prior = p
        if not current or not matches_facts(current,facts,"current","recent") or not matches_facts(current,facts,"comparative","prior"):
            return None
        if prior and not matches_facts(prior,facts,"current","directPrior"):
            return None
        if out := compare(current,prior):
            return out|{"currentOriginalRechecked":fresh}
    except (KeyError,TypeError,ValueError,AttributeError):
        return None
    return None
