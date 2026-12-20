"""Retain fully reviewed earnings and share bases independently of price and selection."""

from datetime import date
from decimal import Decimal, ROUND_FLOOR
from hashlib import sha256
import json
import re

import growth_review_prices as prices


SCHEMA = 1
BASIS = "reviewedAdjustedOwnerEarningsAndStressedCash"
RECEIPT = re.compile(r"[0-9]{14}")
CORP = re.compile(r"[0-9]{8}")
MAX_WON = 2**63-1


def integer(n, low=0):
    return type(n) is int and low <= n <= MAX_WON


def digest(v):
    return sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def point(result, facts, review, corp, session, hashes):
    if (result.get("status") != "calculated" or result.get("executionEligible") is not False or result.get("version") != prices.VERSION or
            not isinstance(corp, str) or not CORP.fullmatch(corp) or not isinstance(facts, dict) or
            facts.get("scope") not in ("CFS", "OFS") or not isinstance(review, dict) or review.get("scopeComparable") is not True or
            type(facts.get("hasInterim")) is not bool or not isinstance(hashes, dict)):
        return None
    try:
        end = date.fromisoformat(facts["periodEnd"])
        day = date.fromisoformat(session)
        if end >= day:
            return None
        interim = facts["hasInterim"]
        keys = ["annualReceipt", "recentReceipt"] + (["priorPeriodReceipt"] if interim else [])
        receipts = {k: facts[k] for k in keys}
        if any(not isinstance(v, str) or not RECEIPT.fullmatch(v) or v[:8] >= day.strftime("%Y%m%d") or
               not re.fullmatch(r"[a-f0-9]{64}", hashes.get(v) or "") for v in receipts.values()):
            return None
        mode = "ttm" if interim else "annual"
        e = result["annualAndTrailingAdjustedEarningsWon"]
        cash = result["cashBridge"]["taxStressedPostInvestmentWon"]
        base = result["valuationBaseWon"]
        issued, diluted = result["issuedShares"], result["dilutedShares"]
        tax = result["assumptions"]["cashTaxStressBps"]
        vals = [e["annual"], e[mode], cash["annual"], cash[mode]]
        if not all(integer(v, 1) for v in [*vals, base]) or base != min(vals) or not integer(issued, 1) or not integer(diluted, issued) or not integer(tax, 1):
            return None
        adjustments = review["earningsAdjustments"]
        if not isinstance(adjustments, dict):
            return None
        methods = sorted({item["basis"] for item in adjustments.values()})
        if any(m not in ("afterTaxAttributable", "grossGainRemovalStress") for m in methods):
            return None
        row = {"corp": corp, "scope": facts["scope"], "periodEnd": end.isoformat(), "mode": mode,
               "receipts": receipts, "documentHashes": {v: hashes[v] for v in sorted(set(receipts.values()))},
               "annualAdjustedOwnerWon": e["annual"], "periodAdjustedOwnerWon": e[mode],
               "annualStressedCashWon": cash["annual"], "periodStressedCashWon": cash[mode],
               "valuationBaseWon": base, "issuedShares": issued, "dilutedShares": diluted,
               "cashTaxStressBps": tax, "earningsAdjustmentMethods": methods}
        return row | {"basisId": digest(row), "firstReviewedOn": session}
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return None


def valid_row(p):
    if not isinstance(p, dict):
        return False
    keys = {"corp", "scope", "periodEnd", "mode", "receipts", "documentHashes", "annualAdjustedOwnerWon",
            "periodAdjustedOwnerWon", "annualStressedCashWon", "periodStressedCashWon", "valuationBaseWon",
            "issuedShares", "dilutedShares", "cashTaxStressBps", "earningsAdjustmentMethods", "basisId", "firstReviewedOn"}
    if set(p) != keys:
        return False
    try:
        day = date.fromisoformat(p["firstReviewedOn"])
        end = date.fromisoformat(p["periodEnd"])
        receipts = p["receipts"]
        needed = {"annualReceipt", "recentReceipt"} | ({"priorPeriodReceipt"} if p["mode"] == "ttm" else set())
        if (end >= day or set(receipts) != needed or
                any(not isinstance(v, str) or not RECEIPT.fullmatch(v) or v[:8] >= day.strftime("%Y%m%d") or
                    not re.fullmatch(r"[a-f0-9]{64}", p["documentHashes"].get(v) or "") for v in receipts.values()) or
                set(p["documentHashes"]) != set(receipts.values())):
            return False
    except (TypeError, ValueError, AttributeError):
        return False
    return (isinstance(p["corp"], str) and bool(CORP.fullmatch(p["corp"])) and p["scope"] in ("CFS", "OFS") and
            p["mode"] in ("annual", "ttm") and isinstance(p["receipts"], dict) and isinstance(p["documentHashes"], dict) and
            all(integer(p[k], 1) for k in ("annualAdjustedOwnerWon", "periodAdjustedOwnerWon", "annualStressedCashWon", "periodStressedCashWon",
                                          "valuationBaseWon", "issuedShares", "dilutedShares", "cashTaxStressBps")) and
            p["dilutedShares"] >= p["issuedShares"] and 0 < p["cashTaxStressBps"] <= 5000 and
            isinstance(p["earningsAdjustmentMethods"], list) and
            all(m in ("afterTaxAttributable", "grossGainRemovalStress") for m in p["earningsAdjustmentMethods"]) and p["valuationBaseWon"] ==
            min(p[k] for k in ("annualAdjustedOwnerWon", "periodAdjustedOwnerWon", "annualStressedCashWon", "periodStressedCashWon")) and
            digest({k: v for k, v in p.items() if k not in ("basisId", "firstReviewedOn")}) == p["basisId"])


def summarize(book, *, current_basis=None):
    if not isinstance(book, dict) or book.get("schema") != SCHEMA or book.get("basis") != BASIS or book.get("usedForValuation") is not False:
        return None
    points = book.get("observations")
    if not isinstance(points, list) or not points or not all(valid_row(p) for p in points) or len({p["basisId"] for p in points}) != len(points):
        return None
    # A revision is retained, but only the most recently reviewed basis for each
    # unchanged entity/scope/period is considered when looking for a year pair.
    current = next((p for p in reversed(points) if p["basisId"] == current_basis), None) if current_basis else points[-1]
    if current is None:
        return None
    prior = None
    try:
        end = date.fromisoformat(current["periodEnd"])
        candidates = [p for p in points if p["corp"] == current["corp"] and p["scope"] == current["scope"] and p["mode"] == current["mode"] and
                      date.fromisoformat(p["periodEnd"]).year == end.year-1 and p["periodEnd"][5:] == current["periodEnd"][5:] and
                      date.fromisoformat(p["firstReviewedOn"]) < date.fromisoformat(current["firstReviewedOn"])]
        if current["mode"] == "ttm":
            candidates = [p for p in candidates if p["receipts"]["recentReceipt"] == current["receipts"].get("priorPeriodReceipt")]
        else:
            # Annual-only data lack a directly bound prior-period receipt here.
            candidates = []
        if candidates:
            prior = candidates[-1]
    except (ValueError, KeyError, TypeError):
        return None
    def per_share(n, shares):
        return int((Decimal(n)*100/shares).to_integral_value(rounding=ROUND_FLOOR))
    output = {"basis": BASIS, "usedForValuation": False, "accountingDilutedEps": False, "basisId": current["basisId"],
              "periodEnd": current["periodEnd"], "firstReviewedOn": current["firstReviewedOn"], "mode": current["mode"],
              "reviewedBasisCount": len(points), "distinctPeriods": len({(p["corp"], p["scope"], p["periodEnd"], p["mode"]) for p in points}),
              "adjustedOwnerWon": current["periodAdjustedOwnerWon"], "stressedCashWon": current["periodStressedCashWon"],
              "valuationBaseWon": current["valuationBaseWon"], "dilutedShares": current["dilutedShares"],
              "adjustedOwnerPerModeledShareHundredthsWon": per_share(current["periodAdjustedOwnerWon"], current["dilutedShares"]),
              "comparisonStatus": "priorComparablePeriodMissing"}
    if prior:
        output["priorPeriodEnd"] = prior["periodEnd"]
        if (prior["earningsAdjustmentMethods"] != current["earningsAdjustmentMethods"] or
                prior["cashTaxStressBps"] != current["cashTaxStressBps"]):
            output["comparisonStatus"] = "normalizationPolicyChanged"
        elif (prior["issuedShares"], prior["dilutedShares"]) != (current["issuedShares"], current["dilutedShares"]):
            output["comparisonStatus"] = "shareBasisChanged"
        else:
            output["comparisonStatus"] = "comparableReviewedBasis"
            for k, label in (("periodAdjustedOwnerWon", "adjustedOwnerGrowthPct"), ("periodStressedCashWon", "stressedCashGrowthPct")):
                output[label] = float(round((Decimal(current[k])/prior[k]-1)*100, 2))
    return output


def check_identity(record, corp):
    book = record.get("normalizedHistory")
    if book is None:
        return
    if not isinstance(corp, str) or not CORP.fullmatch(corp):
        record["normalizedHistoryStatus"] = "identityUnavailable"
        return
    summary = record.get("normalizedHistorySummary")
    if (not isinstance(summary, dict) or summarize(book, current_basis=summary.get("basisId")) != summary or
            any(p["corp"] != corp for p in book["observations"])):
        record["normalizedHistoryStatus"] = "archiveOrIssuerUnverified"
        return
    record["normalizedHistoryStatus"] = "reviewedEvidenceStored"


def retain(record, result, facts, review, corp, session, hashes):
    new = point(result, facts, review, corp, session, hashes)
    if new is None:
        return "inputUnverified"
    book = record.get("normalizedHistory")
    outcome = "recorded"
    if book is None:
        book = {"schema": SCHEMA, "basis": BASIS, "usedForValuation": False, "observations": [new]}
    else:
        if summarize(book) is None or any(p["corp"] != corp for p in book["observations"]):
            record["normalizedHistoryStatus"] = "archiveOrIssuerUnverified"
            return "archiveUnverified"
        if not any(p["basisId"] == new["basisId"] for p in book["observations"]):
            book = book | {"observations": [*book["observations"], new]}
        else:
            outcome = "unchangedBasis"
    if summary := summarize(book, current_basis=new["basisId"]):
        record["normalizedHistory"] = book
        record["normalizedHistorySummary"] = summary
        record["normalizedHistoryStatus"] = "reviewedEvidenceStored"
        return outcome
    return "archiveUnverified"
