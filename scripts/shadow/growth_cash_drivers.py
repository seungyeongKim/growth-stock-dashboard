"""Reconcile reported operating cash and cash tied up in operating assets."""

from datetime import date
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_filing_notes as notes
import growth_momentum as momentum
from growth_shareholder_growth import expected_dates, number, PERIOD


SEED = Path(__file__).resolve().parents[2] / "research/growth-cash-drivers-originals-2026-12-23.json"
SUPPLEMENT = SEED.with_name("growth-cash-drivers-originals-2026-12-24.json")
HEADING = re.compile(r"(?:2|4)-[0-9]+\.(연결)?현금흐름표")
NOTE = re.compile(r"\d+\.(?:분기|반기)?(?:연결)?현금흐름표\((연결|별도)\)")
UNITS = {"원": 1, "천원": 1000, "백만원": 1000000}
CFO = r"영업활동(?:으로인한(?:순)?)?현금흐름"
WC = r"영업활동으로인한자산부채의변동"
GENERATED = r"영업(?:활동에서|으로부터|에서)창출된현금(?:흐름)?"
NET = r"(?:당기|분기|반기)순이익(?:\(손실\))?"
ADJUST = r"(?:비현금항목등의조정|수익비용항목의조정|당기순이익조정을위한가감|당기순이익에대한조정|분기순이익조정을위한가감|현금의유출이없는비용등의가산|현금의유입이없는수익등의차감)"
FINANCIAL = r"(?:이자(?:의)?수취|이자수입|이자(?:의)?지급|배당(?:금)?(?:의)?수취|배당수입|법인세(?:의)?(?:납부|환급|납부액|지급))(?:\((?:지급|수취|환급|납부|영업)\))?(?:액)?"
NAMED = {
    "receivables": r"매출채권(?:의감소\(증가\)|의증가\(감소\)|의증가|의감소|의변동)?",
    "inventory": r"재고자산(?:의감소\(증가\)|의증가\(감소\)|의증가|의감소|의변동)?",
    "payables": r"매입채무(?:의증가\(감소\)|의감소\(증가\)|의증가|의감소|의변동)?",
    "customerAdvance": r"(?:계약부채|선수금)(?:의증가\(감소\)|의감소\(증가\)|의증가|의감소|의변동)?",
}


def matches(pattern, label):
    return bool(re.fullmatch(pattern + r"(?:\(주\d+\))?", label))


def unit(label):
    m = re.fullmatch(r"\(단위[:：](원|천원|백만원)\)", label)
    return UNITS[m[1]] if m else None


def pair(i, values):
    if len(values) != 3:
        return None
    a, b = map(number, values[1:])
    if a is None or b is None:
        return None
    return {"block": i, "label": values[0], "current": a, "comparative": b}


def one(rows, pattern):
    found = [r for r in rows if matches(pattern, r["label"])]
    return found[0] if len(found) == 1 else None


def sums(rows, total):
    return all(sum(r[k] for r in rows) == total[k] for k in ("current", "comparative"))


def bridge(rows):
    cfo = one(rows, CFO)
    wc = one(rows, WC)
    generated = one(rows, GENERATED)
    net = one(rows, NET)
    adjustment = [r for r in rows if matches(ADJUST, r["label"])]
    if not cfo or not (wc or generated):
        return None
    anchor = wc or generated
    tail = [r for r in rows if r["block"] > anchor["block"]]
    start = next((i for i, r in enumerate(tail) if matches(FINANCIAL, r["label"])), len(tail))
    details, financial = tail[:start], tail[start:]
    if not financial or not all(matches(FINANCIAL, r["label"]) for r in financial):
        return None
    if generated:
        if not sums([generated, *financial], cfo):
            return None
        if wc and (not net or not adjustment or not sums([net, *adjustment, wc], generated)):
            return None
    elif not net or not adjustment or not sums([net, *adjustment, wc, *financial], cfo):
        return None
    out = {"cfo": cfo, "financial": financial}
    if generated:
        out["generated"] = generated
    if wc:
        out.update(wc=wc, net=net, adjustment=adjustment)
        if details and sums(details, wc):
            out["detail"] = details
    return out


def parse_statement(blocks, scope, end):
    groups = []
    group = None
    for i, (kind, cells, table) in enumerate(blocks, 1):
        v = [notes.compact(c) for c in cells]
        if kind == "heading":
            m = HEADING.fullmatch(v[0]) if len(v) == 1 else None
            group = {"dates": [], "unit": None, "tables": {}} if m and bool(m[1]) == (scope == "CFS") else None
            if group is not None:
                groups.append(group)
            continue
        if group is None or kind != "row":
            continue
        if len(v) == 1:
            if m := PERIOD.search(v[0]):
                try:
                    group["dates"].append((date(*map(int, m.groups()[:3])), date(*map(int, m.groups()[3:]))))
                except ValueError:
                    group["dates"].append(None)
            if u := unit(v[0]):
                group["unit"] = u
        if table is not None:
            group["tables"].setdefault(table, []).append((i, v))
    out = []
    for g in groups:
        if g["dates"] != expected_dates(end) or not g["unit"]:
            continue
        for table in g["tables"].values():
            suffix = "3분기" if end.month == 9 else "반기"
            headers = []
            for i, v in table:
                if len(v) != 3 or v[0] != "":
                    continue
                periods = [re.fullmatch(r"제(\d+)기" + suffix, s) for s in v[1:]]
                if all(periods) and int(periods[0][1]) == int(periods[1][1])+1:
                    headers.append(i)
            if len(headers) != 1:
                continue
            rows = []
            for i, v in table:
                if i <= headers[0]:
                    continue
                if v and v[0].startswith("투자활동"):
                    break
                if r := pair(i, v):
                    rows.append(r)
                elif len(v) == 3 and any(v[1:]):
                    rows = []
                    break
            if rows and (b := bridge(rows)):
                out.append({"unitWon": g["unit"], "statement": b})
    return out[0] if len(out) == 1 else None


def note_details(blocks, scope, statement, u):
    """Accept only period-labelled note tables tied exactly to a statement subtotal."""
    active = False
    period = None
    candidates = {"current": [], "comparative": []}
    tables = {}
    for i, (kind, cells, table) in enumerate(blocks, 1):
        v = [notes.compact(c) for c in cells]
        if kind == "heading":
            m = NOTE.fullmatch(v[0]) if len(v) == 1 else None
            active = bool(m and m[1] == ("연결" if scope == "CFS" else "별도"))
            period = None
        if not active or kind != "row" or table is None:
            continue
        if len(v) == 2 and v[0] in ("당분기", "전분기", "당반기", "전반기"):
            period = ("current" if v[0].startswith("당") else "comparative") if unit(v[1]) == u else None
        elif period:
            tables.setdefault((period, table), []).append((i, v))
    anchor = statement.get("wc") or statement.get("generated")
    pattern = WC if "wc" in statement else GENERATED
    for (period, _), rows in tables.items():
        if not rows or rows[0][1][-1] != "공시금액":
            continue
        parsed = []
        for i, v in rows[1:]:
            if len(v) not in (2, 3) or (n := number(v[-1])) is None:
                parsed = []
                break
            parsed.append({"block": i, "label": v[-2], "amount": n})
        totals = [j for j, r in enumerate(parsed) if matches(pattern, r["label"])]
        if len(totals) != 1:
            continue
        j = totals[0]
        total = parsed[j]
        if total["amount"] != anchor[period]:
            continue
        detail = parsed[j+1:] if "wc" in statement else parsed[:j]
        if detail and sum(r["amount"] for r in detail) == total["amount"]:
            candidates[period].append({"total": total, "rows": detail})
    if all(len(v) == 1 for v in candidates.values()):
        return {"basis": "reportedAssetLiabilitySubtotal" if "wc" in statement else "generatedCashSubtotal",
                **{k: v[0] for k, v in candidates.items()}}
    return None


def read_report(raw, receipt, scope, period_end, observed):
    try:
        end = date.fromisoformat(period_end)
        filed = momentum.receipt_day(receipt)
        if scope not in {"CFS", "OFS"} or (end.month, end.day) not in {(6,30), (9,30)} or not filed or not end <= filed < date.fromisoformat(observed):
            return None
        body = notes.verified_body((raw or {}).get("originalDocuments") or {}, receipt)
        parser = notes.Blocks()
        parser.feed(notes.text_bytes(body))
        parser.flush()
        if not (report := parse_statement(parser.blocks, scope, end)):
            return None
        if detail := note_details(parser.blocks, scope, report["statement"], report["unitWon"]):
            report["noteDetail"] = detail
        return {"receipt": receipt, "source": notes.PUBLIC + receipt, "documentSha256": notes.sha(body),
                "scope": scope, "periodEnd": period_end, "observedOn": observed, **report}
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        return None


def valid_report(report):
    try:
        end = date.fromisoformat(report["periodEnd"])
        filed = momentum.receipt_day(report["receipt"])
        if (report["scope"] not in {"CFS", "OFS"} or (end.month, end.day) not in {(6,30), (9,30)} or
                not filed or not end <= filed < date.fromisoformat(report["observedOn"]) or
                report["source"] != notes.PUBLIC + report["receipt"] or not re.fullmatch(r"[0-9a-f]{64}", report["documentSha256"]) or
                report["unitWon"] not in UNITS.values()):
            return False
        b = report["statement"]
        rows = [b[k] for k in ("cfo", "wc", "generated", "net") if k in b]
        rows += [r for k in ("adjustment", "detail", "financial") for r in b.get(k, [])]
        if any(not isinstance(r["label"], str) or type(r["block"]) is not int or r["block"] <= 0 or
               any(type(r[k]) is not int or abs(r[k])*report["unitWon"] > 9007199254740991 for k in ("current", "comparative")) for r in rows):
            return False
        if len({r["block"] for r in rows}) != len(rows) or bridge(sorted(rows, key=lambda r:r["block"])) != b:
            return False
        if n := report.get("noteDetail"):
            anchor = b.get("wc") or b["generated"]
            if n["basis"] != ("reportedAssetLiabilitySubtotal" if "wc" in b else "generatedCashSubtotal"):
                return False
            for k in ("current", "comparative"):
                item = n[k]
                if (not item["rows"] or item["total"]["amount"] != anchor[k] or
                        not matches(WC if "wc" in b else GENERATED, item["total"]["label"]) or
                        sum(r["amount"] for r in item["rows"]) != anchor[k] or
                        any(type(r["amount"]) is not int or type(r["block"]) is not int or r["block"] <= 0 or
                            not isinstance(r["label"],str) or abs(r["amount"])*report["unitWon"] > 9007199254740991 for r in item["rows"])):
                    return False
        return True
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def amounts(report, period):
    b, u = report["statement"], report["unitWon"]
    out = {"cfoWon": b["cfo"][period]*u}
    if "wc" in b:
        out["assetLiabilityEffectWon"] = b["wc"][period]*u
        out["cfoExcludingAssetLiabilityEffectWon"] = out["cfoWon"]-out["assetLiabilityEffectWon"]
    if "generated" in b:
        out["generatedCashWon"] = b["generated"][period]*u
    financial = {}
    for r in b["financial"]:
        financial[r["label"]] = financial.get(r["label"], 0) + r[period]*u
    out["financialCashEffectsWon"] = financial
    details = [(r["label"], r[period]) for r in b.get("detail", [])]
    if not details and report.get("noteDetail"):
        details = [(r["label"], r["amount"]) for r in report["noteDetail"][period]["rows"]]
    named = {}
    for key, pattern in NAMED.items():
        vals = [v*u for label, v in details if matches(pattern, label)]
        if vals:
            named[key] = sum(vals)
    if named:
        out["namedOperatingCashEffectsWon"] = named
    return out


def compare(current, prior):
    if not valid_report(current):
        return None
    end = date.fromisoformat(current["periodEnd"])
    if not (valid_report(prior) and prior["scope"] == current["scope"] and
            prior["periodEnd"] == end.replace(year=end.year-1).isoformat() and prior["receipt"] < current["receipt"]):
        prior = None
    a, b = (amounts(current, k) for k in ("current", "comparative"))
    # Comparison from the current filing is useful but not independent confirmation.
    keys = [k for k in ("cfoWon", "assetLiabilityEffectWon", "generatedCashWon") if k in b]
    direct = amounts(prior, "current") if prior else {}
    state = "directMatched" if prior and all(b[k] == direct.get(k) for k in keys) else "directMismatch" if prior else "priorOriginalPending"
    change = {k: a[k]-b[k] for k in keys + ["cfoExcludingAssetLiabilityEffectWon"] if k in a and k in b}
    if state == "directMismatch":
        change = {}
    checks = []
    if state != "directMatched":
        checks.append("reconcileDirectPrior")
    if "assetLiabilityEffectWon" not in a:
        checks.append("assetLiabilitySubtotalPending")
    if change.get("assetLiabilityEffectWon", 0) < 0:
        checks.append("greaterOperatingAssetLiabilityCashBurden")
        if change["cfoWon"] < 0 < change["cfoExcludingAssetLiabilityEffectWon"]:
            checks.append("cashDeclinedDespiteOtherCashImprovement")
    named = a.get("namedOperatingCashEffectsWon", {})
    if (named.get("customerAdvance", 0) > 0 and "receivables" in named and "inventory" in named and
            named["receivables"] + named["inventory"] < 0):
        checks.append("customerFundingAndOperatingAssetBurdenCoexist")
    if named.get("inventory", 0) < 0:
        checks.append("verifyInventoryConversion")
    if named.get("receivables", 0) < 0:
        checks.append("verifyReceivableCollection")
    return {"schema": 1, "basis": "asFiledOperatingCashBridge", "usedForValuation": False,
            "forecastVerified": False, "normalizedCashVerified": False, "current": current, "prior": prior,
            "comparisonState": state, "currentAmounts": a, "comparativeAmounts": b, "changeWon": change,
            "followupChecks": checks}


@lru_cache(maxsize=1)
def seeds():
    try:
        originals = json.loads(SEED.read_bytes())
    except (OSError, ValueError):
        return {}
    if SUPPLEMENT.is_file():
        extra = json.loads(SUPPLEMENT.read_bytes())
        if originals.keys() & extra.keys():
            raise ValueError("Duplicate original cash packet")
        originals.update(extra)
    return originals


def build(facts, raw, when, previous=None):
    try:
        receipt, scope, end = (facts[k] for k in ("recentReceipt", "scope", "periodEnd"))
        day = when.date().isoformat()
        if not facts.get("hasInterim") or not isinstance(facts.get("eventFlags"), list):
            return None
        prior_receipt = facts.get("priorPeriodReceipt")
        e = date.fromisoformat(end)
        current = read_report(raw, receipt, scope, end, day)
        prior = read_report(raw, prior_receipt, scope, e.replace(year=e.year-1).isoformat(), day)
        fresh = current is not None
        docs = (raw or {}).get("originalDocuments") or {}
        for old in (previous, seeds().get(receipt)):
            if not isinstance(old, dict) or old.get("usedForValuation") is not False:
                continue
            c, p = old.get("current"), old.get("prior")
            if (not valid_report(c) or c["receipt"] != receipt or c["scope"] != scope or c["periodEnd"] != end or
                    c["observedOn"] > day or current and current["documentSha256"] != c["documentSha256"]):
                continue
            if not current and not (docs.get(receipt) or {}).get("zipBase64"):
                current = c
            if current and not prior and not (docs.get(prior_receipt) or {}).get("zipBase64") and valid_report(p) and p["receipt"] == prior_receipt and p["observedOn"] <= day:
                prior = p
        if out := compare(current, prior):
            return out | {"currentOriginalRechecked": fresh}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return None
