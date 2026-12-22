"""Dated accounting observations independent of positive valuation or price approval."""

from datetime import date
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import re

import growth_filing_notes as notes
import growth_normalized_history as normalized
import growth_review_prices as prices
import growth_value_adjustments as value


BASIS = "reviewedSignedFundamentalPeriods"
SHA = re.compile(r"[a-f0-9]{64}")
CORP = re.compile(r"[0-9]{8}")
SEED = Path(__file__).resolve().parents[2]/"research/growth-fundamental-history-seed-2026-12-22.json"
CASH_SEED = SEED.with_name("growth-reported-annual-cash-seed-2026-12-22.json")
MAX = 2**53-1
AMOUNTS = ("salesWon", "operatingWon", "reportedOwnerWon", "ownerReductionWon", "adjustedOwnerWon",
           "cfoWon", "tangibleSpendWon", "intangibleSpendWon", "leaseSpendWon", "cashTaxPaidWon",
           "pretaxWon", "cashTaxReserveWon", "reportedPostInvestmentWon", "stressedCashWon")
CASH_FIELDS = ("cfoWon","tangibleSpendWon","intangibleSpendWon","leaseSpendWon")


def signed(n):
    return type(n) is int and abs(n) <= MAX


def instant(when):
    return when.date().isoformat()


def valid_period(row, seen_on, tax):
    try:
        end = date.fromisoformat(row["periodEnd"])
        receipt_date = date(int(row["receipt"][:4]), int(row["receipt"][4:6]), int(row["receipt"][6:8]))
        if (not prices.RECEIPT.fullmatch(row["receipt"]) or not SHA.fullmatch(row["documentSha256"]) or
                not end <= receipt_date < date.fromisoformat(seen_on) or
                not all(signed(row[k]) for k in AMOUNTS) or row["salesWon"] <= 0 or
                min(row[k] for k in ("ownerReductionWon", "tangibleSpendWon", "intangibleSpendWon", "leaseSpendWon")) < 0):
            return False
        post = row["cfoWon"] - row["tangibleSpendWon"] - row["intangibleSpendWon"] - row["leaseSpendWon"]
        reserve = max(row["cashTaxPaidWon"], (max(0, row["pretaxWon"])*tax+9999)//10000)
        return (row["adjustedOwnerWon"] == row["reportedOwnerWon"]-row["ownerReductionWon"] and
                row["reportedPostInvestmentWon"] == post and row["cashTaxReserveWon"] == reserve and
                row["stressedCashWon"] == post+row["cashTaxPaidWon"]-reserve)
    except (TypeError, KeyError, ValueError):
        return False


def valid_packet(p):
    try:
        tax = p["cashTaxStressBps"]
        if (p["basis"] != BASIS or p["usedForValuation"] is not False or p["priceIndependent"] is not True or
                p["normalizedFutureEarningsVerified"] is not False or not CORP.fullmatch(p["corp"]) or
                not re.fullmatch(r"[0-9A-Z]{6}", p["code"]) or p["scope"] not in {"CFS", "OFS"} or
                not SHA.fullmatch(p["reviewedFinancialBasisSha256"]) or not 0 < tax <= 5000 or type(tax) is not int or
                p["methods"] != sorted(set(p["methods"])) or any(m not in {"afterTaxAttributable", "grossGainRemovalStress"} for m in p["methods"]) or
                date.fromisoformat(p["reviewSession"]) > date.fromisoformat(p["firstObservedOn"])):
            return False
        periods = p["periods"]
        end = date.fromisoformat(p["periodEnd"])
        expected = {"annual": f"{end.year-1}-12-31", "recent": p["periodEnd"], "prior": end.replace(year=end.year-1).isoformat()} if p["mode"] == "interim" else {"annual": p["periodEnd"]}
        if (p["mode"] not in {"interim", "annual"} or
                (end.month,end.day) not in ({(3,31),(6,30),(9,30)} if p["mode"] == "interim" else {(12,31)}) or
                set(periods) != set(expected) or any(row["periodEnd"] != expected[k] or
                    not valid_period(row, p["reviewSession"], tax) for k,row in periods.items())):
            return False
        if "archiveProof" in p:
            proof = p["archiveProof"]
            if (not SHA.fullmatch(proof["sealedStateSha256"]) or not re.fullmatch(r"https://github\.com/seungyeongKim/growth-stock-dashboard/actions/runs/[0-9]+", proof["source"])):
                return False
        return p["basisId"] == normalized.digest({k:v for k,v in p.items() if k not in {"basisId","firstObservedOn","reviewSession","archiveProof"}})
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def capture(code, corp, facts, review, hashes, when, policy, engine, *, observed_on=None, archive_proof=None):
    """Only reviewed, receipt-bound accounting inputs qualify, including verified losses."""
    try:
        if not review or review.get("status") != "reviewed":
            return None
        accounting = prices.reviewed_fundamentals(facts, review, when, policy, engine)
        end = date.fromisoformat(facts["periodEnd"])
        bounds = {"annual": f"{end.year-1}-12-31", "recent": facts["periodEnd"], "prior": end.replace(year=end.year-1).isoformat()} if facts["hasInterim"] else {"annual": facts["periodEnd"]}
        periods = {}
        cash = accounting["cash"]
        for k, period_end in bounds.items():
            receipt = facts[{"annual":"annualReceipt","recent":"recentReceipt","prior":"priorPeriodReceipt"}[k]]
            if ("https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+receipt not in facts["sources"] or
                    not SHA.fullmatch(hashes.get(receipt) or "")):
                return None
            b, c = accounting["base"][k], review["cashEvidence"][k]
            periods[k] = {"periodEnd": period_end, "receipt": receipt, "documentSha256": hashes[receipt],
                          **{f:b[f] for f in ("salesWon","operatingWon","cfoWon","tangibleSpendWon","intangibleSpendWon")},
                          "reportedOwnerWon": b["ownerWon"], "ownerReductionWon": accounting["removed"][k],
                          "adjustedOwnerWon": accounting["periodAdjustedOwnerWon"][k],
                          **{f:c[f] for f in ("leaseSpendWon","cashTaxPaidWon","pretaxWon")},
                          "cashTaxReserveWon": cash["cashTaxReserveWon"][k],
                          "reportedPostInvestmentWon": cash["reportedPostInvestmentWon"][k],
                          "stressedCashWon": cash["taxStressedPostInvestmentWon"][k]}
        row = {"basis": BASIS, "usedForValuation": False, "priceIndependent": True, "normalizedFutureEarningsVerified": False,
               "code": code, "corp": corp, "scope": facts["scope"], "periodEnd": facts["periodEnd"],
               "mode": "interim" if facts["hasInterim"] else "annual",
               "reviewedFinancialBasisSha256": review["financialBasisSha256"],
               "cashTaxStressBps": review["cashTaxStressBps"],
               "methods": sorted({v["basis"] for v in review["earningsAdjustments"].values()}), "periods": periods}
        result = row | {"basisId": normalized.digest(row), "reviewSession": instant(when), "firstObservedOn": observed_on or instant(when)}
        if archive_proof:
            result["archiveProof"] = archive_proof
        return result if valid_packet(result) else None
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError, value.InputGap):
        return None


def original_hashes(facts, raw, already):
    if not isinstance(facts, dict):
        return {}
    docs = (raw or {}).get("originalDocuments") or {}
    keys = ("annualReceipt","recentReceipt","priorPeriodReceipt") if facts.get("hasInterim") else ("annualReceipt","recentReceipt")
    hashes = {}
    for receipt in {facts.get(k) for k in keys}:
        if not isinstance(receipt, str):
            continue
        # Discovery has already inspected these originals. Otherwise verify
        # the actual archive, rather than carrying an old hash as new proof.
        if SHA.fullmatch((already or {}).get(receipt) or ""):
            hashes[receipt] = already[receipt]
            continue
        try:
            d = notes.inspect_item(docs, receipt, facts["scope"])
            if d["statementNotesLocated"]:
                hashes[receipt] = d["documentSha256"]
        except (KeyError, TypeError, ValueError, OSError):
            continue
    return hashes


def recovery(points, field):
    """Track a company-level observed cash deficit and later coverage, not project ROI."""
    episodes, active = [], None
    for row in points:
        year, cash = row["year"], row[field]
        if active is None and cash < 0:
            active = {"startYear": year, "deficitWon": 0, "subsequentSurplusWon": 0, "outstandingWon": 0}
        if active is None:
            continue
        if cash < 0:
            active["deficitWon"] += -cash
        else:
            active["subsequentSurplusWon"] += cash
        active["outstandingWon"] = max(0, active["deficitWon"]-active["subsequentSurplusWon"])
        if not active["outstandingWon"]:
            episodes.append(active | {"coveredOnYear": year})
            active = None
    if active:
        episodes.append(active | {"coveredOnYear": None})
    return {"projectPaybackVerified": False, "scopeContinuityBeyondReportsVerified": False, "episodes": episodes,
            "periods": len(points), "netCashWon": sum(r[field] for r in points),
            "negativeCashYears": sum(r[field] < 0 for r in points)}


def valid_cash(p):
    try:
        return (p["basis"] == "matchedReportedAnnualCash" and p["usedForValuation"] is False and
                p["projectPaybackVerified"] is False and CORP.fullmatch(p["corp"]) and re.fullmatch(r"[0-9A-Z]{6}",p["code"]) and
                p["scope"] in {"CFS","OFS"} and re.fullmatch(r"\d{4}-12-31",p["periodEnd"]) and
                prices.RECEIPT.fullmatch(p["receipt"]) and p["periodEnd"].replace("-","") <= p["receipt"][:8] < p["reviewSession"].replace("-","") and
                date.fromisoformat(p["reviewSession"]) <= date.fromisoformat(p["firstObservedOn"]) and SHA.fullmatch(p["documentSha256"]) and
                all(signed(p[k]) for k in (*CASH_FIELDS,"reportedPostInvestmentWon")) and min(p[k] for k in CASH_FIELDS[1:]) >= 0 and
                p["reportedPostInvestmentWon"] == p["cfoWon"]-sum(p[k] for k in CASH_FIELDS[1:]) and
                set(p["sourceBlocks"]) == set(CASH_FIELDS) and all(type(v) is int and v>0 for v in p["sourceBlocks"].values()) and
                p["basisId"] == normalized.digest({k:v for k,v in p.items() if k not in {"basisId","reviewSession","firstObservedOn","archiveRevision"}}))
    except (KeyError,TypeError,ValueError):
        return False


def annual_cash(code,corp,scope,period_end,receipt,audit,session,*,observed_on=None,checkpoint=None,archive_revision=None):
    """Record a full-year original/API cash match even if earnings are held."""
    try:
        doc = audit["receiptBasis"]["annual"]
        g = audit["comparisonGaps"]
        end = date.fromisoformat(period_end)
        annual_end = f"{end.year if end.month==12 else end.year-1}-12-31"
        if (g["scope"] != scope or g["periodEnd"] != period_end or doc["receipt"] != receipt or
                doc["source"] != "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+receipt or
                not doc["statementNotesLocated"] or g["clearanceImplied"] is not False or
                not all(doc["cashMatch"].get(k) is True for k in CASH_FIELDS)):
            return None
        if checkpoint is not None and (checkpoint["documentSha256"] != doc["documentSha256"] or checkpoint["scope"] != scope):
            return None
        vals = {k:doc["cashRows"][k]["won"] for k in CASH_FIELDS}
        row = {"basis":"matchedReportedAnnualCash","usedForValuation":False,"projectPaybackVerified":False,
               "corp":corp,"code":code,"scope":scope,"periodEnd":annual_end,"receipt":receipt,
               "documentSha256":doc["documentSha256"],**vals,
               "reportedPostInvestmentWon":vals["cfoWon"]-sum(vals[k] for k in CASH_FIELDS[1:]),
               "sourceBlocks":{k:doc["cashRows"][k]["block"] for k in CASH_FIELDS}}
        result = row|{"basisId":normalized.digest(row),"reviewSession":session,"firstObservedOn":observed_on or session}
        if archive_revision:
            result["archiveRevision"] = archive_revision
        return result if valid_cash(result) else None
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return None


def cash_summary(records,code,corp,scope,session,*,current_basis=None):
    selected = [p for p in (records or []) if p["code"]==code and p["scope"]==scope and p["firstObservedOn"]<=session]
    if not selected or not all(valid_cash(p) and p["corp"]==corp for p in selected):
        return None
    annual = {}
    for p in sorted(selected,key=lambda p:p["reviewSession"]):
        annual[p["periodEnd"]] = p
    latest = annual[max(annual)]
    year = int(latest["periodEnd"][:4])
    seq = []
    while (end:=f"{year}-12-31") in annual:
        seq.append(annual[end]|{"year":year})
        year-=1
    seq.reverse()
    return {"basis":"matchedReportedAnnualCash","usedForValuation":False,"projectPaybackVerified":False,
            "corp":corp,"code":code,"scope":scope,"latestReceipt":latest["receipt"],"basisId":latest["basisId"],
            "firstObservedOn":latest["firstObservedOn"],"reviewSession":latest["reviewSession"],
            "currentBasisObserved":current_basis==latest["basisId"],"distinctAnnualPeriods":len(annual),
            "points":[{k:p[k] for k in ("year","receipt",*CASH_FIELDS,"reportedPostInvestmentWon")} for p in seq],
            "recovery":recovery(seq,"reportedPostInvestmentWon")}


def summarize(packets, code, corp, scope, session, *, current_basis=None):
    if not packets or not all(valid_packet(p) and p["corp"] == corp for p in packets):
        return None
    eligible = [p for p in packets if p["code"] == code and p["scope"] == scope and p["firstObservedOn"] <= session]
    if not eligible:
        return None
    latest = max(eligible, key=lambda p:(p["periodEnd"],p["firstObservedOn"],eligible.index(p)))
    annual = {}
    for p in sorted(eligible, key=lambda p:p["firstObservedOn"]):
        a = p["periods"]["annual"]
        annual[a["periodEnd"]] = (p, a)
    sequence = []
    if annual:
        year = int(max(annual)[:4])
        while (key := f"{year}-12-31") in annual:
            packet, a = annual[key]
            sequence.append({"year": year, "cashWon": a["reportedPostInvestmentWon"],"receipt":a["receipt"],
                             "adjustedOwnerWon":a["adjustedOwnerWon"],"stressedCashWon":a["stressedCashWon"],
                             "methods":packet["methods"],"cashTaxStressBps":packet["cashTaxStressBps"]})
            year -= 1
    # Start at the newest reviewed period; link backwards only when the exact
    # prior receipt/hash/amounts and accounting method match the previous record.
    chain = []
    if latest["mode"] == "interim":
        chain = [latest["periods"]["recent"], latest["periods"]["prior"]]
        while True:
            prev = next((p for p in reversed(eligible) if p["mode"] == "interim" and p["periods"]["recent"] == chain[-1] and
                         p["cashTaxStressBps"] == latest["cashTaxStressBps"] and p["methods"] == latest["methods"]), None)
            if not prev:
                break
            chain.append(prev["periods"]["prior"])
        chain.reverse()
    out = {"basis": BASIS, "usedForValuation": False, "normalizedFutureEarningsVerified": False,
           "projectPaybackVerified": False, "code": code, "corp": corp, "scope": scope, "periodEnd": latest["periodEnd"],
           "firstObservedOn": latest["firstObservedOn"], "reviewSession": latest["reviewSession"],
           "basisId": latest["basisId"], "currentBasisObserved": current_basis == latest["basisId"],
           "distinctAnnualPeriods": len(annual), "consecutiveAnnualPeriods": len(sequence),
           "annualReportedCashRecovery": recovery(list(reversed(sequence)), "cashWon"),
           "annualPoints":[{k:p[k] for k in ("year","receipt","adjustedOwnerWon","stressedCashWon")} for p in reversed(sequence)],
           "annualMethodComparable":len(sequence)>=2 and all(p["methods"]==sequence[0]["methods"] and
                p["cashTaxStressBps"]==sequence[0]["cashTaxStressBps"] for p in sequence),
           "annualThreeYearObservation":len(sequence)>=4,
           "directlyLinkedSamePeriodCount": len(chain),
           "threeYearPathObserved": len(chain) >= 4,
           "samePeriodPoints": [{"periodEnd":p["periodEnd"],"receipt":p["receipt"],"adjustedOwnerWon":p["adjustedOwnerWon"],
                                 "stressedCashWon":p["stressedCashWon"]} for p in chain]}
    if chain:
        out["positiveBothPeriods"] = sum(p["adjustedOwnerWon"] > 0 and p["stressedCashWon"] > 0 for p in chain)
        out["bothIncreasedComparisons"] = sum(b["adjustedOwnerWon"] > a["adjustedOwnerWon"] > 0 and
                                               b["stressedCashWon"] > a["stressedCashWon"] > 0 for a,b in zip(chain,chain[1:]))
        out["decliningOwnerComparisons"] = sum(b["adjustedOwnerWon"] < a["adjustedOwnerWon"] for a,b in zip(chain,chain[1:]))
        out["decliningCashComparisons"] = sum(b["stressedCashWon"] < a["stressedCashWon"] for a,b in zip(chain,chain[1:]))
    return out


def valid_book(book):
    try:
        date.fromisoformat(book["asOf"])
        cash = book.get("reportedCashRecords",{})
        return (book["schema"] == 1 and book["executionEnabled"] is False and book["usedForValuation"] is False and
                isinstance(book["records"], dict) and all(CORP.fullmatch(c) and isinstance(ps,list) and
                all(valid_packet(p) and p["corp"] == c and p["firstObservedOn"] <= book["asOf"] for p in ps) and
                len({p["basisId"] for p in ps}) == len(ps) for c,ps in book["records"].items()) and
                isinstance(cash,dict) and all(CORP.fullmatch(c) and isinstance(ps,list) and
                all(valid_cash(p) and p["corp"]==c and p["firstObservedOn"]<=book["asOf"] for p in ps) and
                len({p["basisId"] for p in ps})==len(ps) for c,ps in cash.items()))
    except (KeyError, TypeError, ValueError):
        return False


def update(previous, session, fresh, *, seed=SEED, fresh_cash=(), cash_seed=CASH_SEED):
    old = (previous or {}).get("fundamentalHistory")
    if old is not None and (not valid_book(old) or old["asOf"] > session):
        raise ValueError("Unverified fundamental archive; preserve prior publication")
    records = {c:list(ps) for c,ps in (old or {}).get("records",{}).items()}
    prior_seed = json.loads(seed.read_bytes()) if seed.is_file() else []
    if not isinstance(prior_seed,list) or not all(valid_packet(p) and "archiveProof" in p for p in prior_seed):
        raise ValueError("Invalid verified archival seed")
    for p in [*prior_seed,*fresh]:
        if not valid_packet(p):
            raise ValueError("Invalid reviewed fundamental packet")
        if p["firstObservedOn"] > session:
            continue
        ps = records.setdefault(p["corp"],[])
        if not any(old["basisId"] == p["basisId"] for old in ps):
            ps.append(p)
    cash = {c:list(ps) for c,ps in (old or {}).get("reportedCashRecords",{}).items()}
    archived = json.loads(cash_seed.read_bytes()) if cash_seed.is_file() else []
    if not isinstance(archived,list) or not all(valid_cash(p) and re.fullmatch(r"[a-f0-9]{40}",p.get("archiveRevision") or "") for p in archived):
        raise ValueError("Invalid verified annual cash seed")
    for p in [*archived,*fresh_cash]:
        if not valid_cash(p):
            raise ValueError("Invalid annual cash observation")
        if p["firstObservedOn"] <= session:
            ps = cash.setdefault(p["corp"],[])
            if not any(x["basisId"] == p["basisId"] for x in ps):
                ps.append(p)
    return {"schema":1,"asOf":session,"executionEnabled":False,"usedForValuation":False,"records":records,"reportedCashRecords":cash}
