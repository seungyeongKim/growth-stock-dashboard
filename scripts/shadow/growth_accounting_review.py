"""Receipt-bound accounting observations, never a valuation clearance or order input."""

import argparse
from datetime import date
from hashlib import sha256
import importlib
import json
from pathlib import Path
import re
import subprocess

import growth_auto_review as auto
import growth_cash_drivers as cash_drivers
import growth_fundamental_history as history
import growth_earnings_cash_quality as quality
import growth_normalization_bridge as normalization
import growth_profit_bridge as profit
import growth_momentum as momentum


ROOT = Path(__file__).resolve().parents[2]
BOOK = ROOT / "data/growth-accounting-evidence.json"
FEED = ROOT / "data/daily-valuation-review.json"
SCAN = ROOT / "data/market-growth-scan.json"
SNAPSHOTS = ROOT / "data/financial-snapshots.json"
PUBLIC = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
CASH = history.CASH_FIELDS
FIELDS = ("salesWon", "operatingWon", "ownerWon", "pretaxWon", *CASH, "cashTaxPaidWon")
RECEIPT = re.compile(r"\d{14}")


def read(path):
    return json.loads(path.read_bytes())


def identity(code, scope, receipt):
    if (re.fullmatch(r"[0-9A-Z]{6}", code or "") and scope in {"CFS", "OFS"} and
            RECEIPT.fullmatch(receipt or "")):
        return f"{code}:{scope}:{receipt}"
    return None


def valid_date(day):
    try:
        return date.fromisoformat(day).isoformat() == day
    except (ValueError, TypeError):
        return False


def observed_receipt(receipt, day):
    return bool(RECEIPT.fullmatch(receipt or "") and valid_date(day) and receipt[:8] < day.replace("-", ""))


def values(row):
    return {k: row[k] for k in FIELDS if history.signed(row.get(k)) and
            (k not in CASH[1:] or row[k] >= 0)}


def post(row):
    if all(history.signed(row.get(k)) for k in CASH) and min(row[k] for k in CASH[1:]) >= 0:
        amount = row[CASH[0]] - sum(row[k] for k in CASH[1:])
        return amount if history.signed(amount) else None
    return None


def fact_packet(facts, day):
    """Retain the reported API rows without claiming that the originals matched."""
    if not isinstance(facts, dict) or facts.get("hasInterim") is not True or facts.get("scope") not in {"CFS", "OFS"}:
        return None
    end = facts.get("periodEnd")
    if not valid_date(end) or end[5:] not in {"03-31", "06-30", "09-30"}:
        return None
    refs = {k: facts.get(v) for k, v in (("annual", "annualReceipt"), ("recent", "recentReceipt"), ("prior", "priorPeriodReceipt"))}
    if (not all(observed_receipt(r, day) and PUBLIC+r in (facts.get("sources") or []) for r in refs.values()) or
            not refs["prior"] < refs["recent"] or not refs["annual"] < refs["recent"]):
        return None
    periods = {k: values(facts.get(k) or {}) for k in (*refs, "directPrior")}
    if not periods["recent"]:
        return None
    direct = [k for k in FIELDS if k in periods["prior"] and periods["prior"][k] == periods["directPrior"].get(k)]
    return {"basis": "reportedDartStatementRows", "usedForValuation": False, "scope": facts["scope"],
            "periodEnd": end, "observedOn": day, "receipts": refs, "periods": periods,
            "directPriorMatchedFields": direct}


def empty():
    return {"schema": 1, "executionEnabled": False, "usedForValuation": False,
            "records": {}, "annualCash": {}}


def record(book, code, scope, receipt, end, day):
    key = identity(code, scope, receipt)
    if not key or not observed_receipt(receipt, day) or not valid_date(end) or end.replace("-", "") > receipt[:8]:
        return None
    row = book["records"].setdefault(key, {"code": code, "scope": scope, "recentReceipt": receipt,
                                        "periodEnd": end, "usedForValuation": False})
    return row if row["periodEnd"] == end else None


def keep(row, key, value, source, *, quality=0):
    if row is None or not value:
        return
    old = row.get(key, {})
    # Prefer completeness over a later incomplete collection. Never present the
    # observation as a fresh financial approval for the later date.
    if (quality, source["observedOn"]) > (old.get("quality", -1), old.get("source", {}).get("observedOn", "")):
        row[key] = {"source": source, "quality": quality, "value": value}


def put_facts(book, code, packet, source):
    if not packet or packet.get("basis") != "reportedDartStatementRows" or packet.get("usedForValuation") is not False:
        return
    try:
        # Rebuild from the compact packet to validate scope, dates and field matches.
        refs = packet["receipts"]
        facts = packet["periods"] | {"hasInterim": True, "scope": packet["scope"], "periodEnd": packet["periodEnd"],
                                    "annualReceipt": refs["annual"], "recentReceipt": refs["recent"], "priorPeriodReceipt": refs["prior"],
                                    "sources": [PUBLIC+r for r in refs.values()]}
        if fact_packet(facts, packet["observedOn"]) != packet:
            return
        row = record(book, code, packet["scope"], refs["recent"], packet["periodEnd"], packet["observedOn"])
        keep(row, "reportedApi", packet, source | {"observedOn": packet["observedOn"]},
             quality=sum(len(v) for v in packet["periods"].values()))
    except (KeyError, TypeError, ValueError):
        return


def put_profit(book, code, bridge, source):
    if not isinstance(bridge, dict) or bridge.get("usedForValuation") is not False:
        return
    b = profit.compare(bridge.get("current"), bridge.get("prior"))
    if not b:
        return
    f = b["current"]["financial"]
    row = record(book, code, f["scope"], f["receipt"], f["periodEnd"], f["observedOn"])
    amount = {}
    for label in ("current", "comparative"):
        p = b["periods"][label]
        amount[label] = {k: p[k] for k in ("operatingWon", "pretaxWon", "attributableNetWon", "totalNetWon", "taxExpenseWon", "netFinanceWon", "otherNetWon", "equityMethodNetWon") if history.signed(p.get(k))}
        amount[label]["salesWon"] = f["income"]["rows"]["sales"][label]*f["income"]["unitWon"]
    # Only the matched income statement can supply a standalone owner result.
    # It has no sales row for the single quarter: require a separate sales witness in the UI.
    q = b["periods"]["quarter"]
    if history.signed(q.get("attributableNetWon")):
        keep(row, "originalQuarterProfit", {"scope": f["scope"], "receipt": f["receipt"], "periodEnd": f["periodEnd"],
             "documentSha256": f["documentSha256"], "usedForValuation": False,
             "operatingWon": q["operatingWon"], "pretaxWon": q["pretaxWon"], "ownerWon": q["attributableNetWon"],
             "cumulativeOwnerWon": amount["current"].get("attributableNetWon")},
             source | {"observedOn": f["observedOn"]}, quality=2 if b["comparisonState"] == "directMatched" else 1)
    keep(row, "profitBridge", {"periods": amount, "comparisonState": b["comparisonState"],
         "documentSha256": f["documentSha256"], "unitWon": f["income"]["unitWon"],
         "priorReceipt": (b.get("prior") or {}).get("financial", {}).get("receipt"),
         "financeDetails": b.get("financeDetails"), "changes": b.get("changes")},
         source | {"observedOn": f["observedOn"]}, quality=2 if b["comparisonState"] == "directMatched" else 1)


def put_cash_driver(book, code, bridge, source):
    if not isinstance(bridge, dict) or bridge.get("usedForValuation") is not False:
        return
    b = cash_drivers.compare(bridge.get("current"), bridge.get("prior"))
    if not b:
        return
    f = b["current"]
    row = record(book, code, f["scope"], f["receipt"], f["periodEnd"], f["observedOn"])
    prior = b.get("prior") or {}
    keep(row, "cashDrivers", {k: b[k] for k in ("comparisonState", "currentAmounts", "comparativeAmounts", "changeWon", "followupChecks")} |
         {"documentSha256": f["documentSha256"], "priorReceipt": prior.get("receipt"),
          "priorDocumentSha256": prior.get("documentSha256"), "receipt": f["receipt"],
          "scope": f["scope"], "periodEnd": f["periodEnd"]},
         source | {"observedOn": f["observedOn"]}, quality=4 if b["comparisonState"] == "directMatched" else 3)


def put_audit(book, code, audit, source):
    g = audit.get("comparisonGaps") or {}
    docs = audit.get("receiptBasis") or {}
    recent = docs.get("recent") or {}
    day = source["observedOn"]
    if g.get("clearanceImplied") is not False:
        return
    row = record(book, code, g.get("scope"), recent.get("receipt"), g.get("periodEnd"), day)
    if row is None:
        return
    api_periods, refs = {}, {}
    for period, doc in docs.items():
        if period not in {"annual", "recent", "prior"} or not auto.document_reference(doc) or not observed_receipt(doc["receipt"], day):
            continue
        matched = {}
        for k, v in (doc.get("cashRows") or {}).items():
            if (k in FIELDS and not v.get("flowSignVerified") and (doc.get("cashMatch") or {}).get(k) is True and history.signed(v.get("won")) and
                    (k not in CASH[1:] or v["won"] >= 0) and type(v.get("block")) is int and v["block"] > 0):
                matched[k] = v
        if matched:
            keep(row, "matched"+period.title(), {"receipt": doc["receipt"], "documentSha256": doc["documentSha256"], "rows": matched}, source,
                 quality=len(matched))
        api_values = {k: v["won"] for k, v in matched.items()}
        for gap in g.get("cashRowsNeedingReview", []):
            k, v = gap.get("field"), gap.get("statementWon")
            if gap.get("period") == period and gap.get("receipt") == doc["receipt"] and k in FIELDS and history.signed(v) and (k not in CASH[1:] or v >= 0):
                api_values.setdefault(k, v)
        api_periods[period], refs[period] = api_values, doc["receipt"]
    if api_periods:
        prior_gaps = g.get("priorComparisonsNeedingReview")
        direct = isinstance(prior_gaps, list) and not any(v.get("field") in CASH for v in prior_gaps)
        keep(row, "auditApiCash", {"periods": api_periods, "receipts": refs, "directCashMatched": direct}, source,
             quality=sum(len(v) for v in api_periods.values()))
    trend = auto.cash_trend(audit)
    if trend:
        keep(row, "cashTrend", trend, source)
    keep(row, "cashGaps", {"cash": g.get("cashRowsNeedingReview", []), "prior": g.get("priorComparisonsNeedingReview", [])}, source)


def store_quarter(row, q, source):
    """Retain standalone operating evidence only after replaying the two YTD reconciliations."""
    if (not row or q.get("basis") != "reconciledReportedQuarterAndCumulativeApi" or
            q.get("usedForValuation") is not False or q.get("scope") != row["scope"] or
            q.get("recentReceipt") != row["recentReceipt"] or q.get("periodEnd") != row["periodEnd"] or
            not observed_receipt(q.get("priorReceipt"), source["observedOn"]) or q["priorReceipt"] >= row["recentReceipt"]):
        return
    latest, ytd = q.get("latestQuarter") or {}, q.get("yearToDate") or {}
    match = momentum.compare_interim(latest.get("current"), latest.get("prior"), ytd.get("current"), ytd.get("prior"))
    if not match or any(q.get(k) != v for k, v in match.items()) or row["periodEnd"][5:] not in ("06-30", "09-30"):
        return
    keep(row, "quarterCumulative", {"current": ytd["current"], "prior": ytd["prior"], "priorReceipt": q["priorReceipt"]}, source)
    keep(row, "quarterCheck", {k: q[k] for k in ("scope", "recentReceipt", "priorReceipt", "periodEnd", "usedForValuation")} |
         {"current": latest["current"], "prior": latest["prior"], "cumulative": {k:ytd[k] for k in ("current","prior")}}, source)


def put_row(book, code, r, source):
    t = r.get("thesisReview") or {}
    put_facts(book, code, r.get("accountingFacts"), source)
    g = t.get("reportedGrowthDrivers") or {}
    day = source["observedOn"]
    if g.get("basis") == "reportedYtdOperatingBridge" and g.get("usedForValuation") is False:
        row = record(book, code, g.get("scope"), g.get("recentReceipt"), g.get("periodEnd"), day)
        if observed_receipt(g.get("priorReceipt"), day):
            keep(row, "reportedGrowth", g, source, quality=len(g.get("ownerBridge") or {}))
    q = t.get("quarterMomentum") or {}
    if q.get("basis") == "reconciledReportedQuarterAndCumulativeApi" and q.get("usedForValuation") is False and observed_receipt(q.get("priorReceipt"), day):
        y = q.get("yearToDate") or {}
        if all(history.signed((y.get(p) or {}).get(k)) for p in ("current", "prior") for k in ("salesWon", "operatingWon")):
            row = record(book, code, q.get("scope"), q.get("recentReceipt"), q.get("periodEnd"), day)
            store_quarter(row, q, source)
    put_profit(book, code, t.get("reportedProfitBridge") or t.get("profitBridge"), source)
    put_cash_driver(book, code, t.get("operatingCashDrivers") or t.get("reportedOperatingCashDrivers"), source)
    audit = r.get("accountingAudit") or (r.get("discovery") or {}).get("automaticReview") or {}
    put_audit(book, code, audit, source)
    l = r.get("filingEvidenceLedger") or {}
    topics = l.get("topics") or {}
    e = (topics.get("earnings") or {}).get("interpretation") or {}
    if e.get("basis") == "reportedInterimPretaxComponents" and e.get("usedForValuation") is False and history.SHA.fullmatch(e.get("documentSha256") or ""):
        row = record(book, code, e.get("scope"), e.get("receipt"), e.get("periodEnd"), day)
        keep(row, "earningsNotes", e, source)
    # The ledger itself may lack a receipt on some older schema versions. Only
    # bind blockers to an explicitly referenced current interim filing.
    for key in ("earningsNotes", "reportedGrowth", "reportedApi", "audit"):
        if key == "earningsNotes" and e.get("receipt"):
            receipt, scope, end = e.get("receipt"), e.get("scope"), e.get("periodEnd")
        elif key == "reportedGrowth" and g.get("recentReceipt"):
            receipt, scope, end = g.get("recentReceipt"), g.get("scope"), g.get("periodEnd")
        elif key == "reportedApi" and r.get("accountingFacts"):
            p = r["accountingFacts"]
            receipt, scope, end = p["receipts"]["recent"], p["scope"], p["periodEnd"]
        elif key == "audit" and (audit.get("receiptBasis") or {}).get("recent"):
            receipt = audit["receiptBasis"]["recent"].get("receipt")
            scope, end = (audit.get("comparisonGaps") or {}).get("scope"), (audit.get("comparisonGaps") or {}).get("periodEnd")
        else:
            continue
        row = record(book, code, scope, receipt, end, day)
        keep(row, "reviewNotes", {"reasonCodes": r.get("reasonCodes", []), "nextChecks": r.get("nextChecks", []),
              "cash": topics.get("cash", {}), "earningsNextCheck": (topics.get("earnings") or {}).get("nextCheck"),
              "statusAtObservation": r.get("status")}, source)


def ingest(book, feed, source):
    if feed.get("executionEnabled") is not False or not valid_date(feed.get("asOf")):
        raise ValueError("Not a dated review-only publication")
    source = source | {"observedOn": feed["asOf"]}
    for section in (feed, feed.get("scanFollowup") or {}):
        for code, row in (section.get("companies") or {}).items():
            put_row(book, code, row, source)
    for code, w in ((feed.get("valuationWatch") or {}).get("records") or {}).items():
        put_row(book, code, {"thesisReview": w.get("latestThesis") or {}}, source)
    h = feed.get("fundamentalHistory") or {}
    for packets in (h.get("records") or {}).values():
        for p in packets:
            if history.valid_packet(p) and p["mode"] == "interim":
                row = record(book, p["code"], p["scope"], p["periods"]["recent"]["receipt"], p["periodEnd"], p["reviewSession"])
                keep(row, "historicalAdjustment", p, source | {"observedOn": p["reviewSession"]})
    for packets in (h.get("reportedCashRecords") or {}).values():
        for p in packets:
            if history.valid_cash(p):
                key = identity(p["code"], p["scope"], p["receipt"])
                keep(book["annualCash"], key, p, source | {"observedOn": p["reviewSession"]})


def archived_state(book, path):
    paper = importlib.import_module("run-growth-paper")
    state = read(path)
    if state != paper.seal(state["book"], state["report"]):
        raise ValueError("Sealed valuation archive differs")
    r = state["report"]
    if r["realOrders"] is not False or r["inputs"]["filingAuditSha256"] != paper.shadow.fingerprint(r["filingAudit"]):
        raise ValueError("Filing archive differs")
    for code, f in r["filingAudit"]["issuerFacts"].items():
        put_facts(book, code, fact_packet(f, r["asOf"]), {"observedOn": r["asOf"], "sealedStateSha256": state["sha256"],
              "url": "https://github.com/seungyeongKim/growth-stock-dashboard/actions/runs/48533774902"})


def seeds(book, market):
    items = {r["recentReceipt"]: r for r in market.get("items", [])}
    for receipt, s in profit.seeds().items():
        if receipt in items:
            put_profit(book, items[receipt]["code"], s, {"file": str(profit.SEED.relative_to(ROOT)).replace("\\", "/")})
    supplemental = read(cash_drivers.SUPPLEMENT) if cash_drivers.SUPPLEMENT.is_file() else {}
    for receipt, s in cash_drivers.seeds().items():
        if receipt in items:
            seed = cash_drivers.SUPPLEMENT if receipt in supplemental else cash_drivers.SEED
            put_cash_driver(book, items[receipt]["code"], s, {"file": seed.relative_to(ROOT).as_posix()})
    for seed, field in ((normalization.SEED, "priorTaxNote"), (normalization.CASH_SEED, "cashOriginalReplay")):
        if not seed.is_file():
            continue
        raw = seed.read_bytes()
        data = json.loads(raw)
        source = {"file": seed.relative_to(ROOT).as_posix(), "artifactSha256": sha256(raw).hexdigest(), "observedOn": "2026-12-24"}
        if field == "priorTaxNote":
            data = {normalization.RECEIPT: normalization.protek(data)}
        for receipt, p in data.items():
            if not p or receipt not in items:
                continue
            c = items[receipt]
            if field == "cashOriginalReplay" and (p["scope"] != c["scope"] or not normalization.validate_cash_original(receipt, p)):
                continue
            if field == "priorTaxNote" and c["scope"] != "CFS":
                continue
            row = record(book, c["code"], c["scope"], receipt, p["periodEnd"], source["observedOn"])
            keep(row, field, p, source)


def put_snapshot_owner(book, market, path):
    raw = path.read_bytes()
    snapshot = json.loads(raw)
    session = (snapshot.get("updatedAt") or "")[:10]
    for c in market.get("items", []):
        code, scope, receipt = (c[k] for k in ("code", "scope", "recentReceipt"))
        company = snapshot.get("companies", {}).get(code) or {}
        p = company.get("latestInterim") or {}
        year, report = p.get("year"), p.get("reportCode")
        suffix = {"11013": "03-31", "11012": "06-30", "11014": "09-30"}.get(report)
        if (company.get("code") != code or not suffix or type(year) is not int or not 2000 <= year <= 2100 or
                p.get("source") != "OpenDART 단일회사 전체 재무제표" or p.get("fsDiv") != scope or p.get("receipt") != receipt or
                not history.signed(p.get("cumulativeOwnerNet"))):
            continue
        end = f"{year}-{suffix}"
        existing = book["records"].get(identity(code, scope, receipt), {})
        observed = existing.get("summary", {}).get("reported", {}).get("recent", {}).get("ownerWon")
        if history.signed(observed) and observed != p["cumulativeOwnerNet"]:
            continue
        row = record(book, code, scope, receipt, end, session)
        if row is None:
            continue
        period = {"ownerWon": p["cumulativeOwnerNet"], "receipt": receipt, "scope": scope, "periodEnd": end, "reportCode": report,
                  "usedForValuation": False, "originalVerified": False, "source": PUBLIC+receipt}
        if history.signed(prior := (p.get("priorComparable") or {}).get("cumulativeOwnerNet")):
            period["priorAsFiledOwnerWon"] = prior
        # Interim API "ownerNet" is a single quarter, not the YTD figure.
        # Annual and standalone evidence must survive correction/scope checks separately.
        kind = (row.get("kindReview") or {}).get("value", {})
        api_name = p["source"]
        def agrees(amounts, source):
            return (isinstance(source, dict) and all(history.signed(amounts.get(k)) and
                    amounts[k] == source.get(k) for k in ("salesWon", "operatingWon")))
        prior = p.get("priorComparable") or {}
        latest = {"salesWon":p.get("revenue"), "operatingWon":p.get("operatingProfit")}
        older = {"salesWon":prior.get("revenue"), "operatingWon":prior.get("operatingProfit")}
        def standalone(x, result):
            if history.signed(result) and history.signed(x.get("salesWon")) and x["salesWon"]>0 and history.signed(x.get("operatingWon")):
                return x | {"ownerWon":result}
        if (report in ("11012","11014") and (q:=standalone(latest,p.get("ownerNet"))) and
                (baseline:=standalone(older,prior.get("ownerNet"))) and
                history.signed(period.get("priorAsFiledOwnerWon")) and
                (row.get("quarterCheck") or {}).get("value",{}).get("priorReceipt") == (company.get("priorInterim") or {}).get("receipt") and
                (company.get("priorInterim") or {}).get("fsDiv")==scope and
                (company.get("priorInterim") or {}).get("reportCode")==report and
                all(agrees(v,w) for v,w in ((q,(row.get("quarterCheck") or {}).get("value",{}).get("current")),
                                            (baseline,(row.get("quarterCheck") or {}).get("value",{}).get("prior"))))):
            period["singleQuarter"] = q
            period["priorComparableQuarter"] = baseline
        years = [x for x in (company.get("annual") or []) if isinstance(x,dict) and x.get("year")==year-1 and x.get("reportCode")=="11011"]
        if len(years)==1:
            a=years[0]
            annual={"salesWon":a.get("revenue"),"operatingWon":a.get("operatingProfit"),"ownerWon":a.get("ownerNet")}
            if (a.get("fsDiv")==scope and a.get("source")==api_name and a.get("receipt")==c.get("annualReceipt")==kind.get("annualReceipt")
                    and observed_receipt(a.get("receipt"),session) and a["receipt"]<receipt and
                    history.signed(annual["ownerWon"]) and annual["ownerWon"]==a.get("cumulativeOwnerNet") and
                    agrees(annual,kind.get("periods",{}).get("annual"))):
                period["annual"] = annual | {"receipt": a["receipt"], "periodEnd": f"{year-1}-12-31"}
        keep(row, "reportedStatementSnapshot", period,
             {"file": path.relative_to(ROOT).as_posix(), "artifactSha256": sha256(raw).hexdigest(), "observedOn": session},
             quality=int("singleQuarter" in period)+int("annual" in period))


def local_research(book, market, folder):
    """Import the existing read-only KIND research, with all recorded input hashes checked."""
    def checked(name, day):
        path = folder/name
        payload = read(path)
        deps = payload.get("sourceHashes") or {}
        if not deps or any(Path(k).name != k or sha256((folder/k).read_bytes()).hexdigest() != v for k, v in deps.items()):
            raise ValueError(f"Research inputs changed: {name}")
        if payload.get("productionChanged") is not False or payload.get("realOrders", payload.get("orders", False)) is not False:
            raise ValueError(f"Not a read-only artifact: {name}")
        return payload, {"observedOn": day, "localArtifact": name, "artifactSha256": sha256(path.read_bytes()).hexdigest(), "inputHashes": deps}

    day = "2026-12-10"
    refresh, refresh_source = checked("growth-market-refresh-results.json", day)
    items = {r["code"]: r for r in market.get("items", [])}
    for name in ("growth-shortlist-decision-results.json", "growth-priority-earnings-results.json"):
        payload, src = checked(name, day)
        for code, card in payload["cards"].items():
            c = items.get(code)
            matched = refresh["items"].get(code, {})
            snap = matched.get("publishedFinancialSnapshot") or {}
            if not c or card.get("orderAuthorized") is not False or any(c[k] != snap.get(k) for k in ("scope", "annualReceipt", "recentReceipt")) or card.get("scope") != c["scope"]:
                continue
            if name.startswith("growth-shortlist"):
                refs = card.get("statementSources") or {}
                if matched.get("reusedArtifact") != name or matched.get("reportEvidenceStatus") != "priorReportEvidenceReusable" or refs != matched.get("reportSources"):
                    continue
                metrics = card.get("metrics") or {}
            else:
                if any(card.get(k) != c[k] for k in ("annualReceipt", "recentReceipt")):
                    continue
                refs = {k: (card.get("filings") or {}).get(k, {}).get("source") for k in ("annual", "quarter")}
                f = card.get("financials") or {}
                metrics = f.get("metrics") or f.get("operatingCashMetricsOnly") or {}
            if not all(isinstance(refs.get(k), str) and refs[k].startswith("https://kind.krx.co.kr/external/") for k in ("annual", "quarter")):
                continue
            periods = {}
            fields = {"salesWon": "salesWon", "opWon": "operatingWon", "parentOrSeparateNetWon": "ownerWon", "pretaxWon": "pretaxWon",
                      "nonControllingNetWon": "minorityWon", "discontinuedNetWon": "discontinuedWon",
                      "taxExpenseWon": "taxExpenseWon", "operatingCashWon": "cfoWon", "tangibleCashWon": "tangibleSpendWon"}
            for p, label in (("annual", "FY25"), ("recent", "2026NineMonths"), ("priorFiled", "2025NineMonths")):
                a = metrics.get(label) or {}
                v = {f: a[k] for k, f in fields.items() if history.signed(a.get(k)) and (f != "tangibleSpendWon" or a[k] >= 0)}
                if all(k in v for k in ("cfoWon", "tangibleSpendWon")):
                    value = v["cfoWon"] - v["tangibleSpendWon"]
                    if a.get("postTangibleCashWon") != value:
                        raise ValueError(f"Tangible cash arithmetic differs: {code} {p}")
                    v["postTangibleWon"] = value
                periods[p] = v
            if not periods["recent"]:
                continue
            row = record(book, code, c["scope"], c["recentReceipt"], "2026-09-30", day)
            keep(row, "kindReview", {"periods": periods, "annualReceipt": c["annualReceipt"], "kindSources": refs,
                 "usedForValuation": False, "directPriorVerified": False}, src | {"marketLinkageSha256": refresh_source["artifactSha256"]}, quality=len(periods["recent"]))
            single = card.get("q3Standalone") or card.get("financials", {}).get("q3Standalone") or {}
            names = {"salesWon":"salesWon", "opWon":"operatingWon", "parentOrSeparateNetWon":"ownerWon",
                     "pretaxWon":"pretaxWon", "taxExpenseWon":"taxExpenseWon", "nonControllingNetWon":"minorityWon",
                     "discontinuedNetWon":"discontinuedWon"}
            if (all(history.signed(single.get(k)) for k in names) and single["salesWon"] > 0 and
                    single["pretaxWon"] - single["taxExpenseWon"] + single["discontinuedNetWon"]
                    - single["nonControllingNetWon"] == single["parentOrSeparateNetWon"]):
                keep(row, "standaloneQuarter", {"receipt":c["recentReceipt"], "scope":c["scope"],
                     "periodEnd":"2026-09-30", "source":refs["quarter"], "usedForValuation":False,
                     "amounts":{v:single[k] for k,v in names.items()}}, src)
            financials = card.get("financials") or {}
            issue = financials.get("expandedParserIssue") or ""
            if (financials.get("issue") == "cannotReconcileStatement" and financials.get("incomeAttributionUsable") is False
                    and isinstance(issue,str) and not single):
                why = ("attributionMismatch" if "parent and noncontrolling interest do not reconcile" in issue else
                       "ownerMissing" if "parent income not attributed" in issue else
                       "netCaptionUnmatched" if "expected exactly one match" in issue and "순" in issue else "statementPending")
                keep(row, "quarterAttributionGap", {"receipt":c["recentReceipt"], "scope":c["scope"],
                     "periodEnd":"2026-09-30","usedForValuation":False,"source":refs["quarter"],"reason":why}, src)
            finding = card.get("businessEvidence") or {}
            if finding.get("source") == refs["quarter"] and isinstance(finding.get("officialFinding"), str) and isinstance(finding.get("decisionChangeCondition"), str):
                keep(row, "kindInterpretation", {k: finding[k] for k in ("source", "officialFinding", "decisionChangeCondition")}, src)
    for name in ("growth-pharmicell-protec-review-results.json", "growth-commercial-evidence-batch-results.json", "growth-core-cash-batch-results.json", "growth-growth-driver-review-results.json", "growth-final-three-review-results.json"):
        payload, src = checked(name, "2026-12-09")
        for code, case in payload["cases"].items():
            c, refs = items.get(code), case.get("sources") or {}
            if name == "growth-pharmicell-protec-review-results.json":
                if (not c or refs.get("code") != code or refs.get("scope") != c["scope"] or
                        refs.get("receipt") != c["recentReceipt"] or not c["recentReceipt"].startswith("202611")):
                    continue
                refs = {"current":refs["filings"]["Q326"],"prior":refs["filings"]["Q325"],"receipt":refs["receipt"]}
            elif (not c or case.get("validatedBuy") is not False or case.get("orderAuthorized") is not False or case.get("scope") != c["scope"] or refs.get("receipt") != c["recentReceipt"]):
                continue
            if not all(isinstance(refs.get(k), str) and refs[k].startswith("https://kind.krx.co.kr/external/") for k in ("current", "prior")):
                continue
            row = record(book, code, c["scope"], c["recentReceipt"], "2026-09-30", src["observedOn"])
            if "review" in case:
                keep(row, "businessCashContext", {"review": case["review"], "sources": refs, "usedForValuation": False}, src)
            periods = (row.get("kindReview") or {}).get("value", {}).get("periods", {})
            pair, cumulative = case.get("quarterProfit") or {}, case.get("profit") or {}
            if (all(isinstance(a.get(k), list) and len(a[k]) == 2 and all(history.signed(v) for v in a[k])
                    for k in ("sales", "op") for a in (pair, cumulative)) and
                    all(cumulative[k] == [periods.get(p,{}).get(field) for p in ("recent", "priorFiled")]
                        for k,field in (("sales","salesWon"),("op","operatingWon"))) and
                    refs["current"] == row["kindReview"]["value"]["kindSources"]["quarter"]):
                keep(row, "comparativeQuarter", {"receipt":c["recentReceipt"], "scope":c["scope"],
                     "periodEnd":"2026-09-30", "source":refs["current"], "usedForValuation":False,
                     "periods":{label:{"salesWon":pair["sales"][i],"operatingWon":pair["op"][i]}
                                for i,label in enumerate(("current","prior"))}}, src)
    overlay, src = checked("growth-operating-source-overlay-results.json", "2026-12-08")
    for case in overlay["items"]:
        c = items.get(case["code"])
        ev = case.get("evidence") or {}
        if (c and case.get("orderAuthorized") is False and case.get("validatedBuy") is False and case.get("scope") == c["scope"] and
                ev.get("receipt") == c["recentReceipt"] and ev.get("scope") == c["scope"] and (ev.get("url") or "").startswith("https://kind.krx.co.kr/external/")):
            row = record(book, c["code"], c["scope"], c["recentReceipt"], "2026-09-30", src["observedOn"])
            keep(row, "kindOperatingContext", {"type": ev.get("type"), "details": ev.get("details"), "source": ev["url"]}, src)
    n2, src = checked("growth-n2tech-earnings-quality-results.json", "2026-12-08")
    c = items.get("227950", {})
    row = book["records"].get(identity(c.get("code"), c.get("scope"), c.get("recentReceipt")))
    source = (row or {}).get("kindReview", {}).get("value", {}).get("kindSources", {}).get("quarter")
    a = n2.get("financialAssets") or {}
    cash_fields = ("securitiesCashPurchasedWon", "securitiesCashSoldWon", "securitiesCashNetOutflowWon", "securitiesNetMarkWon")
    if (row and n2.get("code") == row["code"] and n2.get("orderAuthorized") is False and source and n2["filings"]["Q326"] == source and
            all(history.signed(a.get(k)) for k in cash_fields) and a[cash_fields[0]]-a[cash_fields[1]] == a[cash_fields[2]]):
        keep(row, "reportedSecuritiesCash", {k: a[k] for k in cash_fields} | {"source": source, "usedForValuation": False}, src)


def reconcile_cfo(row, period, matched, api, vals):
    """The independent CFO parser verifies both period columns and statement subtotals."""
    proof = row.get("cashDrivers", {}).get("value", {})
    if (not proof or not valid_date(row.get("periodEnd")) or period not in {"recent", "prior"} or
            "cfoWon" in vals or not history.signed(api.get("cfoWon")) or
            (proof.get("receipt"), proof.get("scope"), proof.get("periodEnd")) !=
            (row["recentReceipt"], row["scope"], row["periodEnd"])):
        return None
    is_prior = period == "prior"
    if is_prior and proof.get("comparisonState") != "directMatched":
        return None
    digest = proof.get("priorDocumentSha256" if is_prior else "documentSha256")
    receipt = proof.get("priorReceipt" if is_prior else "receipt")
    amount = proof.get("comparativeAmounts" if is_prior else "currentAmounts", {}).get("cfoWon")
    if (not history.SHA.fullmatch(digest or "") or digest != matched.get("documentSha256") or
            receipt != matched.get("receipt") or not history.signed(amount) or api["cfoWon"] != amount):
        return None
    return amount


def summarize(row, annual_book, annual_hint=None):
    """Compute only observed accounting quantities; different evidence grades stay distinct."""
    def get(k):
        return row.get(k, {}).get("value", {})

    def source(k):
        return row.get(k, {}).get("source", {})

    api, growth, bridge, adjusted = (get(k) for k in ("reportedApi", "reportedGrowth", "profitBridge", "historicalAdjustment"))
    recent, prior, field_sources = {}, {}, {}
    if api:
        recent = dict(api["periods"]["recent"])
        field_sources.update({k: "reportedApi" for k in recent})
        prior = {k: api["periods"]["prior"][k] for k in api["directPriorMatchedFields"]}
    if growth:
        for period, pref in ((recent, "current"), (prior, "prior")):
            for key, name in (("salesWon", "SalesWon"), ("operatingWon", "OperatingWon"), ("ownerWon", "OwnerWon"), ("pretaxWon", "PretaxWon")):
                val = (growth.get("operating", {}) | growth.get("ownerBridge", {})).get(pref+name)
                if history.signed(val) and key not in period:
                    period[key] = val
                    if period is recent:
                        field_sources[key] = "reportedGrowth"
    if bridge:
        # The original may be rounded to the printed unit. Do not overwrite
        # exact API amounts or use its comparative as independently verified.
        for dest, label in ((recent, "current"), (prior, "comparative")):
            if label == "comparative" and bridge["comparisonState"] != "directMatched":
                continue
            for k, v in bridge["periods"][label].items():
                if label == "comparative" and k == "salesWon":
                    continue  # The profit bridge does not independently match sales.
                target = "ownerWon" if k == "attributableNetWon" else k
                if target not in dest:
                    dest[target] = v
                    if dest is recent:
                        field_sources[target] = "profitBridge"
    quarter = get("quarterCumulative")
    for dest, label in ((recent, "current"), (prior, "prior")):
        for k, v in quarter.get(label, {}).items():
            if k in ("salesWon", "operatingWon") and history.signed(v):
                if k not in dest:
                    dest[k] = v
                    if dest is recent:
                        field_sources[k] = "quarterCumulative"
    kind = get("kindReview")
    kind_recent = kind.get("periods", {}).get("recent", {})
    for k in ("salesWon", "operatingWon", "ownerWon", "pretaxWon"):
        if history.signed(kind_recent.get(k)) and k not in recent:
            recent[k], field_sources[k] = kind_recent[k], "kindReview"
    snapshot = get("reportedStatementSnapshot")
    if "ownerWon" not in recent and snapshot.get("receipt") == row["recentReceipt"] and snapshot.get("scope") == row["scope"] and history.signed(snapshot.get("ownerWon")):
        recent["ownerWon"], field_sources["ownerWon"] = snapshot["ownerWon"], "reportedStatementSnapshot"
    as_filed = {k: v for k, v in kind.get("periods", {}).get("priorFiled", {}).items() if k in ("salesWon", "operatingWon", "ownerWon", "pretaxWon")}
    if field_sources.get("ownerWon") == "reportedStatementSnapshot" and history.signed(snapshot.get("priorAsFiledOwnerWon")):
        as_filed.setdefault("ownerWon", snapshot["priorAsFiledOwnerWon"])
    # A new API capture can fill current earnings without a direct prior-period attribution.
    # Preserve the separately corroborated comparative, never promote it to priorDirect.
    if (api and snapshot and snapshot.get("scope")==row["scope"] and
            snapshot.get("receipt")==row["recentReceipt"]==api["receipts"]["recent"] and
            snapshot.get("periodEnd")==row["periodEnd"]==api["periodEnd"] and
            snapshot.get("ownerWon")==recent.get("ownerWon") and
            history.signed(snapshot.get("priorAsFiledOwnerWon")) and
            snapshot["priorAsFiledOwnerWon"]==api["periods"]["prior"].get("ownerWon")):
        as_filed.setdefault("ownerWon",snapshot["priorAsFiledOwnerWon"])
    reported = {"recent": {k: v for k, v in recent.items() if k in ("salesWon", "operatingWon", "ownerWon", "pretaxWon")},
                "priorDirect": {k: v for k, v in prior.items() if k in ("salesWon", "operatingWon", "ownerWon", "pretaxWon")},
                "priorAsFiled": as_filed,
                "recentFieldSources": {k: v for k, v in field_sources.items() if k in ("salesWon", "operatingWon", "ownerWon", "pretaxWon")},
                "sources": {k: source(k) for k in ("reportedApi", "reportedGrowth", "profitBridge", "quarterCumulative", "kindReview", "reportedStatementSnapshot") if get(k)}}
    cash = {}
    trend = get("cashTrend")
    for period in ("annual", "recent", "prior"):
        key = "matched"+period.title()
        matched = get(key)
        api_period = api.get("periods", {}).get(period, {})
        api_source = "reportedApi"
        audit_values = get("auditApiCash").get("periods", {}).get(period, {})
        if sum(k in audit_values for k in CASH) > sum(k in api_period for k in CASH):
            api_period, api_source = audit_values, "auditApiCash"
        # Full current and comparative original/API matches have priority;
        # a more complete older API-only reading remains a separate observation.
        vals = {k: v["won"] for k, v in matched.get("rows", {}).items()}
        derived = trend.get("periods", {}).get(period, {})
        if derived and (not matched or matched["receipt"] == derived["receipt"] and matched["documentSha256"] == derived["documentSha256"]):
            vals.update({k: derived[k] for k in CASH})
        a = adjusted.get("periods", {}).get(period, {})
        if a and (not matched or matched["receipt"] == a["receipt"] and matched["documentSha256"] == a["documentSha256"]):
            vals.update({k: a[k] for k in (*CASH, "cashTaxPaidWon", "pretaxWon")})
        ref = matched.get("receipt") or derived.get("receipt") or a.get("receipt") or get(api_source).get("receipts", {}).get(period) or ((kind.get("annualReceipt") or annual_hint) if period == "annual" else None)
        # Do not transfer API figures between corrected or different reports.
        if ref != get(api_source).get("receipts", {}).get(period):
            api_period = {}
        reconciled_cfo = reconcile_cfo(row, period, matched, api_period, vals)
        if reconciled_cfo is not None:
            vals["cfoWon"] = reconciled_cfo
        raw_cash = get("cashOriginalReplay") if period == "recent" else {}
        original = normalization.validate_cash_original(row["recentReceipt"], raw_cash) if raw_cash else None
        # Only independently agreeing fields are upgraded to an original/API match.
        # A complete original without all API fields still gives a distinct reported total.
        if original and (ref not in (None, raw_cash["receipt"]) or matched and matched["documentSha256"] != raw_cash["documentSha256"] or
                         any(original[k] != v for k, v in vals.items() if k in original) or
                         any(original[k] != v for k, v in api_period.items() if k in original)):
            original = None
        if original:
            ref = raw_cash["receipt"]
            for k, v in original.items():
                if k not in vals and api_period.get(k) == v:
                    vals[k] = v
        annual_source = {}
        if period == "annual" and ref:
            entry = annual_book.get(identity(row["code"], row["scope"], ref), {})
            annual = entry.get("value", {})
            if annual and history.valid_cash(annual) and (not matched or matched["documentSha256"] == annual["documentSha256"]):
                vals.update({k: annual[k] for k in CASH})
                annual_source = entry.get("source", {})
        amount = post(vals)
        api_amount = post(api_period)
        upper = None
        if amount is None and history.signed(vals.get("cfoWon")):
            upper = vals["cfoWon"]-sum(vals.get(k, 0) for k in CASH[1:])
        elif amount is None and api_amount is None and history.signed(api_period.get("cfoWon")):
            upper = api_period["cfoWon"]-sum(api_period.get(k, 0) for k in CASH[1:])
        driver = get("cashDrivers").get("currentAmounts", {}) if period == "recent" else {}
        kind_period = kind.get("periods", {}).get("priorFiled" if period == "prior" else period, {})
        kind_bound = kind_period.get("postTangibleWon")
        upper_basis = "originalAndApi" if "cfoWon" in vals else "apiOnly"
        if amount is None and api_amount is None and history.signed(kind_bound) and (upper is None or kind_bound < upper):
            upper, upper_basis = kind_bound, "kindTangibleOnly"
        cash[period] = {"receipt": ref, "matchedAmounts": vals, "matchedPostInvestmentWon": amount,
                        "cfoStatementReconciled": reconciled_cfo is not None,
                        "apiAmounts": {k: api_period[k] for k in (*CASH, "cashTaxPaidWon", "pretaxWon") if k in api_period},
                        "apiPostInvestmentWon": api_amount, "reportedOriginalCfoWon": driver.get("cfoWon"),
                        "originalReplayAmounts": original or {}, "originalReplayPostInvestmentWon": post(original) if original else None,
                        "apiSource": api_source if api_period else None,
                        "kindTangibleOnlyWon": kind_bound, "kindCfoWon": kind_period.get("cfoWon"), "kindTangibleSpendWon": kind_period.get("tangibleSpendWon"),
                        "upperBoundWon": upper, "upperBoundBasis": upper_basis,
                        "missingMatchedFields": [k for k in (*CASH, "cashTaxPaidWon", "pretaxWon") if k not in vals],
                        "sources": {k: source(k) for k in (key, "cashTrend", "historicalAdjustment", "reportedApi", "auditApiCash", "cashDrivers", "kindReview", "cashOriginalReplay") if get(k)} | ({"annualCash": annual_source} if annual_source else {})}
    current, old = cash["recent"], cash["prior"]
    # Comparing across original filings requires direct-prior matching of all
    # cash components, not merely two individually printed numbers.
    comparable = bool(trend and all(trend["periods"][p]["receipt"] == cash[p]["receipt"] and
                      trend["periods"][p]["cashAfterInvestmentAndFinancingLeaseWon"] == cash[p]["matchedPostInvestmentWon"] for p in ("recent", "prior")) or adjusted and all(
                      adjusted["periods"][p]["receipt"] == cash[p]["receipt"] and adjusted["periods"][p]["reportedPostInvestmentWon"] == cash[p]["matchedPostInvestmentWon"] for p in ("recent", "prior")))
    annual_ref = cash["annual"]["receipt"]
    driver_packet = get("cashDrivers")
    # An independently reconciled original can supply an unparsed CFO row.
    # Prior statement checks for the other outflows remain mandatory.
    if (old["cfoStatementReconciled"] and driver_packet.get("comparisonState") == "directMatched"
            and get("auditApiCash").get("directCashMatched") is True and
            all(get("auditApiCash").get("receipts", {}).get(k) == cash[k]["receipt"]
                and all(cash[k]["matchedAmounts"].get(f) == get("auditApiCash").get("periods", {}).get(k, {}).get(f)
                        and history.signed(cash[k]["matchedAmounts"].get(f)) for f in CASH) for k in ("recent","prior"))):
        comparable = True
    ttm = None
    if comparable and all(history.signed(cash[p]["matchedPostInvestmentWon"]) for p in ("annual", "recent", "prior")):
        ttm = cash["annual"]["matchedPostInvestmentWon"] + current["matchedPostInvestmentWon"] - old["matchedPostInvestmentWon"]
        if not history.signed(ttm):
            ttm = None
    normal = None
    if adjusted and history.valid_packet(adjusted):
        normal = {"reviewSession": adjusted["reviewSession"], "annualReceipt": adjusted["periods"]["annual"]["receipt"],
                  "cashTaxStressBps": adjusted["cashTaxStressBps"], "source": source("historicalAdjustment"),
                  "periods": {k: {f: v[f] for f in ("reportedOwnerWon", "ownerReductionWon", "adjustedOwnerWon", "reportedPostInvestmentWon", "stressedCashWon")} for k, v in adjusted["periods"].items()},
                  "currentApproval": False}
    api_comparable = bool((current["apiSource"] == old["apiSource"] == "reportedApi" and api and set(CASH) <= set(api["directPriorMatchedFields"]) or
                           current["apiSource"] == old["apiSource"] == "auditApiCash" and get("auditApiCash").get("directCashMatched") is True) and
                          all(history.signed(cash[p]["apiPostInvestmentWon"]) for p in ("recent", "prior")))
    expense = bridge.get("periods", {}).get("current", {}).get("taxExpenseWon")
    tax_basis = "originalStatement"
    if not history.signed(expense):
        expense, tax_basis = kind_recent.get("taxExpenseWon"), "kindStatementReconciliation"
    paid, paid_basis = current["matchedAmounts"].get("cashTaxPaidWon"), "originalAndApi"
    if not history.signed(paid):
        paid, paid_basis = current["originalReplayAmounts"].get("cashTaxPaidWon"), "archivedOriginal"
    if not history.signed(paid):
        paid, paid_basis = current["apiAmounts"].get("cashTaxPaidWon"), "reportedApi"
    tax_conflict = paid_basis == "reportedApi" and any(
        g.get("receipt") == row["recentReceipt"] and g.get("period") == "recent" and
        g.get("field") == "cashTaxPaidWon" and g.get("state") == "amountMismatch"
        for g in get("cashGaps").get("cash", []))
    if tax_conflict:
        paid = None
    followup = normalization.FOLLOWUP.get(row["recentReceipt"])
    return {"usedForValuation": False, "reported": reported, "cash": cash, "directCashComparison": comparable,
            "earningsCashQuality": quality.cash_check(row, reported, cash), "taxPaymentConflict": tax_conflict,
            "matchedCashChangeWon": current["matchedPostInvestmentWon"]-old["matchedPostInvestmentWon"] if comparable else None,
            "apiCashChangeWon": current["apiPostInvestmentWon"]-old["apiPostInvestmentWon"] if api_comparable else None,
            "matchedTrailingCashWon": ttm, "annualReceipt": annual_ref, "historicalAdjustment": normal,
            "taxCashDifference": normalization.tax_cash(expense, paid, tax_basis, paid_basis), "normalizationNextCheck": followup}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("--state", type=Path)
    p.add_argument("--local-research", type=Path)
    p.add_argument("--output", type=Path, default=BOOK)
    p.add_argument("--verify-owner-originals", action="store_true",
                   help="Check a bounded set of unresolved consolidated income statements against public DART")
    args = p.parse_args()
    book = empty() if args.rebuild or not args.output.exists() else read(args.output)
    if book.get("usedForValuation") is not False or book.get("executionEnabled") is not False:
        raise ValueError("Invalid accounting evidence book")
    if args.rebuild:
        revisions = subprocess.check_output(["git", "log", "--format=%H", "--", "data/daily-valuation-review.json"], cwd=ROOT, text=True).splitlines()
        for revision in reversed(revisions):
            feed = json.loads(subprocess.check_output(["git", "show", revision+":data/daily-valuation-review.json"], cwd=ROOT))
            ingest(book, feed, {"revision": revision})
    if args.state:
        archived_state(book, args.state)
    ingest(book, read(FEED), {"file": "data/daily-valuation-review.json"})
    scan = read(SCAN)
    seeds(book, scan)
    if args.local_research:
        local_research(book, scan, args.local_research)
    if SNAPSHOTS.is_file():
        put_snapshot_owner(book, scan, SNAPSHOTS)
    annual_hints = {identity(c["code"], c["scope"], c["recentReceipt"]): c["annualReceipt"] for c in scan.get("items", [])}
    for row in book["records"].values():
        row["summary"] = summarize(row, book["annualCash"], annual_hints.get(identity(row["code"], row["scope"], row["recentReceipt"])))
    if args.verify_owner_originals:
        import growth_owner_source
        growth_owner_source.refresh(book,scan)
        import growth_cash_handoff
        growth_cash_handoff.update_supplements(book,read(FEED))
        import growth_profit_notes
        print(json.dumps({"stage":"profitNoteCheck",**growth_profit_notes.refresh(book,read(FEED))}),flush=True)
    # This evidence is for the research queue only, after all price decisions.
    import growth_persistence
    options = {}
    if args.verify_owner_originals:
        from growth_owner_source import read_url
        options["read"] = read_url
    book["growthPersistence"] = growth_persistence.report(read(FEED), book, **options)
    tmp = args.output.with_suffix(".tmp")
    tmp.write_text(json.dumps(book, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    tmp.replace(args.output)
    print(json.dumps({"records": len(book["records"]), "annualCash": len(book["annualCash"]), "executionEnabled": False}))


if __name__ == "__main__":
    main()
