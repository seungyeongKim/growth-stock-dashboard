"""Annual reported net-income market-multiple reference independent of growth screening."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
import re
from statistics import median

from growth_selection_audit import digest


MODE = "eligibleUniverseAnnualTotalNetMultipleProxy"
KST = timedelta(hours=9)


def won(v, *, signed=False):
    if type(v) is int:
        n = v
    elif isinstance(v, str) and re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)", v.strip()):
        n = int(v.replace(",", ""))
    else:
        return None
    return n if abs(n) < 2**63 and (signed or n > 0) else None


def annual_basis(code, corp, accounts, year, now):
    scope = "CFS" if any(k[0] == "CFS" for k in accounts) else "OFS"
    candidates = sorted((k[1], v) for k, v in accounts.items() if k[0] == scope)
    # Do not resurrect an older filing when the latest filing is incomplete.
    if not candidates:
        return None
    receipt, latest = candidates[-1]
    if not re.fullmatch(r"[0-9]{14}", receipt) or not f"{year+1}0101" <= receipt[:8] < now.strftime("%Y%m%d"):
        return None
    rows = [latest.get(k) for k in ("sales", "net")]
    if any(not isinstance(r, dict) or r.get("stock_code") != code or (r.get("corp_code") is not None and r.get("corp_code") != corp) or
           r.get("fs_div") != scope or r.get("rcept_no") != receipt or r.get("currency") != "KRW" or
           str(r.get("bsns_year")) != str(year) or r.get("reprt_code") != "11011" for r in rows):
        return None
    sales, net = won(rows[0].get("thstrm_amount")), won(rows[1].get("thstrm_amount"), signed=True)
    if sales is None or net is None:
        return None
    return {"scope": scope, "annualReceipt": receipt, "periodEnd": f"{year}-12-31", "annualSalesWon": sales, "reportedTotalNetWon": net,
            "issuerBasis": "matchedResponseCorpCode" if all(r.get("corp_code") == corp for r in rows) else "requestedDartMappingAndReturnedStockCode"}


def quote_basis(quote, now):
    if not isinstance(quote, dict) or quote.get("tradableStatus") != "tradable":
        return None
    try:
        observed = datetime.fromisoformat(quote["localTradedAt"])
    except (KeyError, TypeError, ValueError):
        return None
    if observed.utcoffset() != KST or observed > now or not 0 <= (now.date()-observed.date()).days <= 7:
        return None
    cap, price, volume = (won(quote.get(k)) for k in ("marketValueRaw", "closePriceRaw", "accumulatedTradingVolumeRaw"))
    if any(v is None for v in (cap, price, volume)):
        return None
    return {"quoteDate": observed.date().isoformat(), "quoteAt": observed.isoformat(), "marketCapWon": cap}


def collect(eligible, mappings, annuals, quotes, annual_year, now):
    raw, reason = {}, Counter()
    for code, issuer in eligible.items():
        corp = mappings.get(code)
        if not isinstance(corp, str) or not re.fullmatch(r"[0-9]{8}", corp) or not issuer.get("industry") or issuer.get("market") not in ("KOSPI", "KOSDAQ"):
            reason["identityUnavailable"] += 1
            continue
        annual = annual_basis(code, corp, annuals.get(code, {}), annual_year, now)
        quote = quote_basis(quotes.get(code), now)
        if annual is None or quote is None:
            reason["annualBasisUnavailable" if annual is None else "quoteUnavailable"] += 1
            continue
        raw[code] = {"corp": corp, "industry": issuer["industry"], "market": issuer["market"]} | annual | quote
    if not raw:
        return None, {}
    dates = Counter(v["quoteDate"] for v in raw.values())
    day = max(dates, key=lambda d: (dates[d], d))
    rows = {k: v for k, v in raw.items() if v["quoteDate"] == day}
    reason["differentQuoteDate"] = len(raw)-len(rows)
    groups = defaultdict(list)
    for code, row in rows.items():
        groups[row["industry"], row["market"], row["scope"]].append((code, row))
    refs = {}
    for members in groups.values():
        for code, row in members:
            sales = row["annualSalesWon"]
            peers = [p for c, p in members if p["corp"] != row["corp"] and sales <= 2*p["annualSalesWon"] and p["annualSalesWon"] <= 2*sales]
            multiples = sorted(float(Decimal(p["marketCapWon"])/p["reportedTotalNetWon"]) for p in peers if p["reportedTotalNetWon"] > 0)
            refs[code] = {"corp": row["corp"], "industry": row["industry"], "market": row["market"], "scope": row["scope"],
                          "annualReceipt": row["annualReceipt"], "annualSalesWon": sales, "peerCount": len(peers),
                          "positiveNetCount": len(multiples), "nonPositiveNetCount": len(peers)-len(multiples),
                          "observedPerProxy": {"n": len(multiples), "min": round(min(multiples), 3) if multiples else None,
                                               "median": round(median(multiples), 3) if multiples else None,
                                               "max": round(max(multiples), 3) if multiples else None}}
    pack = {"schema": 1, "mode": MODE, "usedForValuation": False, "terminalMultipleVerified": False, "quoteDate": day,
            "annualPeriod": f"{annual_year}-12-31", "eligible": len(eligible), "matched": len(rows),
            "excluded": dict(reason), "inputSha256": digest(rows), "referenceSha256": digest(refs), "byCode": refs}
    return pack, rows


def validated_snapshot(scan, audit, session):
    if not isinstance(scan, dict) or not isinstance(audit, dict):
        return None
    pack = scan.get("industryMultipleReference")
    try:
        if (not isinstance(pack, dict) or pack.get("schema") != 1 or pack.get("mode") != MODE or
                pack.get("usedForValuation") is not False or pack.get("terminalMultipleVerified") is not False or
                audit.get("executionEnabled") is not False or audit.get("scanSha256") != digest(scan) or
                audit.get("auditSha256") != digest({k: v for k, v in audit.items() if k != "auditSha256"})):
            return None
        quote_day = date.fromisoformat(pack["quoteDate"])
        scan_day = datetime.fromisoformat(scan["updatedAt"])
        if (scan_day.utcoffset() != KST or audit.get("scanAt") != scan["updatedAt"] or
                not quote_day <= scan_day.date() <= date.fromisoformat(session) or
                not 0 <= (date.fromisoformat(session)-quote_day).days <= 7):
            return None
        rows = {code: row["annualPeerBasis"] for code, row in audit["rows"].items() if "annualPeerBasis" in row}
        refs = {code: row["annualPeerReference"] for code, row in audit["rows"].items() if "annualPeerReference" in row}
        if (pack["inputSha256"] != digest(rows) or pack["referenceSha256"] != digest(refs) or pack["matched"] != len(rows) or set(refs) != set(rows) or
                pack["matched"] > pack["eligible"]):
            return None
        return pack | {"byCode": refs}, rows
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def reference_for(snapshot, code, corp, market, industry, scope, receipt):
    if snapshot is None:
        return None
    pack, rows = snapshot
    try:
        r = pack["byCode"][code]
        observation = rows[code]
        for expected, key in ((corp, "corp"), (market, "market"), (industry, "industry"), (scope, "scope"), (receipt, "annualReceipt")):
            if not expected or r[key] != expected or observation[key] != expected:
                return None
        if observation["quoteDate"] != pack["quoteDate"] or observation["periodEnd"] != pack["annualPeriod"] or r["annualSalesWon"] != observation["annualSalesWon"]:
            return None
        return {k: r[k] for k in ("industry", "peerCount", "positiveNetCount", "nonPositiveNetCount", "observedPerProxy")} | {
            "basis": MODE, "quoteDate": pack["quoteDate"], "annualPeriod": pack["annualPeriod"],
            "eligible": pack["eligible"], "matched": pack["matched"], "usedForValuation": False, "terminalMultipleVerified": False}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
