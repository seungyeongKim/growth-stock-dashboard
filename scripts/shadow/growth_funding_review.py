"""Review financing capacity and classify why a paper entry is already blocked."""

from datetime import date
import re
from urllib.parse import parse_qs, urlsplit


VERSION = "funding-wait-v1"
CAPITAL = re.compile(r"전환사채|교환사채|신주인수권|전환청구|전환우선주|상환우선주|유상증자|조기상환|차환|사채취득|"
                     r"차입금\s*증가|차입\s*결정|신용공여")
FINANCING_GAPS = {
    "capitalTermsNotReconciledToCurrentBalance", "capitalInstrumentTypeNotModeled",
    "convertibleFloorOrCashSettlementUnknown", "conversionShareCountDoesNotMatchVerifiedFloor",
    "fullyDilutedShareTotalDoesNotReconcile", "settlementNotSeparatedFromBaseShareAndCashBasis",
    "capitalTermsDoNotReconcileToIssuanceNotice", "dilutionAmountNotBoundToFinding",
    "capitalInstrumentLedgerDoesNotMatchNotes",
}


def amount(v):
    return type(v) is int and v >= 0


def funding_plan(packet, facts, instruments, approved, engine):
    """Review contractual cash and funding, never deduct funding from the valuation stress."""
    bond_ids = {k for k,v in instruments.items() if v["kind"] == "convertibleBond"}
    if not bond_ids:
        return {"status": "notApplicable"}
    if not isinstance(packet, dict):
        return {"status": "unverified", "reason": "verifiedFundingScheduleMissing"}
    try:
        if packet["receiptBasis"] != facts["recentReceipt"] or packet["priorityCashUsesReconciled"] is not True:
            raise ValueError("fundingScopeOrSeniorUsesUnverified")
        when = engine.local(packet["verifiedAt"])
        if when > approved or when.date() < date.fromisoformat(facts["periodEnd"]):
            raise ValueError("fundingEvidenceOutsideReviewCutoff")
        allowed = (set(facts["sources"]) | {r["source"] for r in facts["eventFlags"]} |
                   {url for item in instruments.values() for url in item["sources"]})

        def source_ready(item):
            url = item["source"]
            public_on = date.fromisoformat(item["publicOn"])
            receipt = parse_qs(urlsplit(url).query).get("rcpNo", [""])[0]
            if (url not in allowed or not engine.official(url) or public_on > when.date()
                or not re.fullmatch(r"\d{14}", receipt) or receipt[:8] != public_on.strftime("%Y%m%d")):
                raise ValueError("fundingSourceNotVerifiedAtCutoff")
            return url, public_on

        obligations = packet["obligations"]
        if not isinstance(obligations, dict) or set(obligations) != bond_ids:
            raise ValueError("fundingScheduleDoesNotCoverModeledDebt")
        debts, sources = {}, {}
        for code, item in obligations.items():
            source, _ = source_ready(item)
            due = date.fromisoformat(item["earliestCashOn"])
            if due < when.date() or not amount(item["amountWon"]) or item["amountWon"] != instruments[code]["fullCashSettlementWon"]:
                raise ValueError("datedSettlementDoesNotMatchModeledDebt")
            debts[code] = {"dueOn": due.isoformat(), "grossWon": item["amountWon"], "source": source}

        ordinary_cash_pools = 0
        for item in packet["availableFunds"]:
            identity = item["fundId"]
            if not isinstance(identity, str) or not identity.strip() or identity in sources:
                raise ValueError("duplicateOrInvalidFundingSource")
            source, public_on = source_ready(item)
            start, end = (date.fromisoformat(item[k]) for k in ("availableOn", "expiresOn"))
            total, reserved = (item[k] for k in ("amountWon", "reservedForOtherCashUsesWon"))
            if (item.get("kind") not in {"unrestrictedCash", "committedDrawableFacility"} or item.get("verifiedAvailable") is not True
                or start > end or public_on > end or not amount(total) or not amount(reserved) or reserved > total):
                raise ValueError("availableFundsNotReconciled")
            ordinary_cash_pools += item["kind"] == "unrestrictedCash"
            if ordinary_cash_pools > 1:
                raise ValueError("consolidatedUnrestrictedCashCountedMoreThanOnce")
            sources[identity] = {"availableOn": start.isoformat(), "expiresOn": end.isoformat(),
                                 "availableWon": total-reserved, "kind": item["kind"], "source": source}
        return {"status": "reviewed", "verifiedAt": when.isoformat(), "receiptBasis": facts["recentReceipt"],
                "debts": debts, "sources": sources, "doesNotRaiseValuation": True}
    except (KeyError, TypeError, AttributeError):
        return {"status": "unverified", "reason": "fundingReviewShapeNotReconciled"}
    except ValueError as error:
        return {"status": "unverified", "reason": str(error)}


def cash_coverage(plan, settlements, observed):
    keys = {k for k,v in settlements.items() if v == "cash"}
    if not keys:
        return {"status": "noCashSettlementInPath", "uncoveredWon": 0, "payments": []}
    if (not plan or plan["status"] != "reviewed" or not keys <= set(plan["debts"])
        or any(plan["debts"][k]["dueOn"] < observed for k in keys)):
        return {"status": "unverified", "uncoveredWon": None}
    remaining = {k:v["availableWon"] for k,v in plan["sources"].items()}
    payments = []
    for key, debt in sorted(((k,plan["debts"][k]) for k in keys), key=lambda item: (item[1]["dueOn"], item[0])):
        due, need = debt["dueOn"], debt["grossWon"]
        draw = {}
        # Use funds with the earliest expiry first. A won allocated once is not available to a later payment.
        for k, src in sorted(plan["sources"].items(), key=lambda item: (item[1]["expiresOn"], item[0])):
            if src["availableOn"] <= due <= src["expiresOn"] and remaining[k] and need:
                used = min(need, remaining[k])
                remaining[k] -= used
                need -= used
                draw[k] = used
        payments.append({"instrument": key, "dueOn": due, "grossWon": debt["grossWon"],
                         "assignedWon": draw, "uncoveredWon": need})
    uncovered = sum(r["uncoveredWon"] for r in payments)
    return {"status": "verifiedFundingShortfall" if uncovered else "reviewedSourcesCoverSchedule",
            "uncoveredWon": uncovered, "payments": payments}


def filing_wait(audit):
    if not audit:
        return False
    notes = audit.get("originalNotes", {}).get("findings", []) + [
        r for doc in audit.get("materialEventOriginals", {}).get("observed", []) for r in doc["findings"]]
    return (audit.get("status") in FINANCING_GAPS
            or any(CAPITAL.search(r.get("title", "")) for r in (audit.get("eventFlags") or []))
            or any(r.get("category") == "dilution" and r.get("requiresResolution") for r in notes))


def classify(state, price, evidence, audit, day):
    if state == "needsData" and evidence is None and price is not None and audit and audit.get("status") == "capitalStressExhaustsLowCase":
        bridge = audit["blockedValuationBridge"]
        return classify("watchPrice", price, {"entryCeilingWon": bridge["valuation"]["entryCeilingWon"],
                                             "valuationBridge": bridge}, None, day)
    if state == "needsData" and evidence is None and filing_wait(audit):
        return "watchCapitalEvidence", {"trigger": "newOfficialSettlementOrFundingEvidence",
                                        "reason": "capitalDisclosedButNotReconciled"}
    if state != "watchPrice":
        return state, None
    bridge = evidence.get("valuationBridge", {})
    valuation = bridge.get("valuation", {})
    neutral = valuation.get("settlementNeutralLowWon")
    gross = evidence["entryCeilingWon"]
    if (not amount(neutral) or neutral <= gross or price > neutral):
        return "watchPrice", {"trigger": "verifiedCloseAtOrBelowEntryCeiling", "entryCeilingWon": gross}
    coverage = [cash_coverage(bridge.get("settlementFunding"), r["settlements"], day)
                for r in valuation.get("branches", []) if r["grossCashStressWon"] and r["lowWon"] < price]
    details = {"grossStressEntryCeilingWon": gross, "settlementNeutralLowWon": neutral,
               "pathFunding": coverage, "valuationRuleUnchanged": True,
               "alsoRecheckAtOrBelowGrossCeilingWon": gross}
    if not coverage or any(x["status"] == "unverified" for x in coverage):
        return "watchCapitalEvidence", details | {"trigger":"newOfficialSettlementOrFundingEvidence",
                                                   "reason":"grossStressAloneFailsAndFundingUnknown"}
    if any(x["status"] == "verifiedFundingShortfall" for x in coverage):
        return "watchFundingShortfall", details | {"trigger":"newVerifiedCashOrCommittedFunding",
                                                   "reason":"documentedFundingDoesNotCoverAllStressPaths"}
    return "watchGrossStressReview", details | {"trigger":"reviewSettlementEconomicsOrVerifiedLowerClose",
                                               "reason":"fundableDoesNotMeanNoEconomicCost"}
