"""Reconcile verified earnings reductions and mutually exclusive capital stress branches."""

from decimal import Decimal, ROUND_FLOOR
from itertools import product
import re


PERIODS = ("annual", "recent", "prior")
REDUCTIONS = {
    "removedFromNormalizedEarnings": "nonRecurring",
    "comparableAfterAdjustment": "scopeChange",
}
KEY = re.compile(r"[a-zA-Z0-9_.-]{1,80}")


class InputGap(ValueError):
    """Unresolved or inconsistent valuation input; not a verified price signal."""


def integer(value, lower=0):
    return type(value) is int and value >= lower


def unique_effects(facts, review, findings):
    """Amounts are approved after tax and minority attribution, not gross sales."""
    resolutions = review["noteResolutions"]
    effects = review.get("ownerEarningsEffects", {})
    if not isinstance(effects, dict):
        raise InputGap("earningsEffectsSchemaInvalid")
    expected = {}
    by_id = {r["id"]: r for r in findings if r["requiresResolution"]}
    for fid, row in resolutions.items():
        kind = REDUCTIONS.get(row.get("treatment"))
        if kind and fid in by_id:
            effect_id = row.get("effectId")
            if not isinstance(effect_id, str) or not KEY.fullmatch(effect_id):
                raise InputGap("normalizationAmountNotBoundToFinding")
            if effect_id in expected and expected[effect_id]["kind"] != kind:
                raise InputGap("sameEarningsEffectHasConflictingPurpose")
            entry = expected.setdefault(effect_id, {"kind": kind, "sources": set()})
            entry["sources"].add(by_id[fid]["source"])
    if set(effects) != set(expected):
        raise InputGap("earningsReductionLedgerDoesNotMatchNotes")
    totals = dict.fromkeys(PERIODS, 0)
    period_receipts = {"annual": facts.get("annualReceipt"), "recent": facts.get("recentReceipt"), "prior": facts.get("priorPeriodReceipt")}
    for key, item in effects.items():
        amounts = item.get("removeOwnerEarningsWon", {})
        if (item.get("kind") != expected[key]["kind"] or item.get("basis") != "afterTaxAttributableKRW"
            or not isinstance(amounts, dict) or set(amounts) != set(PERIODS)
            or not all(integer(v) for v in amounts.values()) or not any(amounts.values())
            or not isinstance(item.get("sources"), list) or set(item["sources"]) != expected[key]["sources"]):
            raise InputGap("earningsReductionNotAfterTaxOrSourceMismatch")
        if (
            not facts.get("hasInterim", True) and (amounts["recent"] or amounts["prior"])
            or not isinstance(item.get("basisExplanation"), str) or not item["basisExplanation"].strip()
        ):
            raise InputGap("earningsReductionPeriodOrReconciliationMissing")
        expected_receipts = {p: period_receipts[p] for p in PERIODS if amounts[p]}
        if any(not receipt for receipt in expected_receipts.values()) or item.get("periodReceipts") != expected_receipts:
            raise InputGap("earningsReductionNotMappedToFiscalReceipts")
        for p in PERIODS:
            totals[p] += amounts[p]
    return totals


def earnings_bridge(facts, review, findings):
    removed = unique_effects(facts, review, findings)
    fy, trailing = (facts[p]["ownerWon"] for p in ("annual", "ttm"))
    cap = review["normalizedEarningsWon"]
    if not integer(cap, 1) or not all(type(v) is int and v >= cap for v in (fy, trailing)):
        raise InputGap("normalizedEarningsNotSupportedByAttributedResults")
    # An older prior-period removal can raise mathematical TTM, but cannot raise our price inputs.
    delta = removed["annual"] + removed["recent"] - removed["prior"]
    adjusted = {"annual": fy-removed["annual"], "ttm": trailing-delta}
    selected = min(fy, trailing, *adjusted.values(), cap)
    return {"reportedOwnerWon": {"annual": fy, "ttm": trailing}, "reductionsOwnerWon": removed,
            "ttmReductionOwnerWon": delta, "adjustedOwnerWon": adjusted, "reviewedCapOwnerWon": cap,
            "valuationBaseOwnerWon": selected, "favorableAdjustmentDoesNotRaiseBase": True,
            "reviewedEffects": review.get("ownerEarningsEffects", {})}


def capital_scenarios(facts, review, findings):
    floor = facts["reportedShares"]["allIssuedSharesFloor"]
    fully = review["dilutedShares"]
    if not integer(fully, floor):
        raise InputGap("fullyDilutedSharesBelowReportedFloor")
    instruments = review.get("capitalInstruments", {})
    expected = {}
    for r in findings:
        if not r["requiresResolution"]:
            continue
        disposition = review["noteResolutions"].get(r["id"], {})
        if disposition.get("treatment") != "includedInShareBasis":
            continue
        instrument_id = disposition.get("instrumentId")
        if not isinstance(instrument_id, str) or not KEY.fullmatch(instrument_id):
            raise InputGap("dilutionAmountNotBoundToFinding")
        expected.setdefault(instrument_id, set()).add(r["source"])
    if not isinstance(instruments, dict) or set(instruments) != set(expected) or len(instruments) > 3:
        raise InputGap("capitalInstrumentLedgerDoesNotMatchNotes")
    if not instruments:
        return [{"name": "verifiedShareBasis", "shares": fully, "grossCashStressWon": 0, "settlements": {}}]
    base = review.get("sharesBeforeModeledInstruments")
    if not integer(base, floor) or review.get("modeledSettlementExcludedFromBase") is not True:
        raise InputGap("settlementNotSeparatedFromBaseShareAndCashBasis")
    all_new_shares, bonds, always = 0, {}, {}
    original_offers = {doc["source"]: doc["conversionOfferDraft"] for doc in
                       facts.get("materialEventOriginals", {}).get("observed", []) if doc.get("conversionOfferDraft")}
    for key, item in sorted(instruments.items()):
        if not isinstance(item, dict):
            raise InputGap("capitalInstrumentSchemaInvalid")
        shares = item.get("incrementalShares")
        if (not integer(shares, 1) or item.get("outstandingBalanceVerified") is not True
            or item.get("receiptBasis") != facts["recentReceipt"]
            or not isinstance(item.get("sources"), list) or set(item["sources"]) != expected[key]):
            raise InputGap("capitalTermsNotReconciledToCurrentBalance")
        all_new_shares += shares
        if item.get("kind") == "incrementalShareAward":
            always[key] = shares
            continue
        if item.get("kind") != "convertibleBond":
            raise InputGap("capitalInstrumentTypeNotModeled")
        principal, price, cash = (item.get(k) for k in ("outstandingPrincipalWon", "verifiedMinimumConversionPriceWon", "fullCashSettlementWon"))
        if not integer(principal, 1) or not integer(price, 1) or not integer(cash, principal):
            raise InputGap("convertibleFloorOrCashSettlementUnknown")
        if shares != principal // price:
            raise InputGap("conversionShareCountDoesNotMatchVerifiedFloor")
        offered = [original_offers[url] for url in item["sources"] if url in original_offers]
        if len(offered) > 1 or (offered and (principal > offered[0]["proposedFaceWon"]
                                            or price > offered[0]["initialConversionPriceWon"])):
            raise InputGap("capitalTermsDoNotReconcileToIssuanceNotice")
        bonds[key] = shares, cash
    if fully != base + all_new_shares:
        raise InputGap("fullyDilutedShareTotalDoesNotReconcile")
    result = []
    for decisions in product(("convert", "cash"), repeat=len(bonds)):
        settlements = dict.fromkeys(always, "shareAward") | dict(zip(bonds, decisions, strict=True))
        extra = sum(always.values()) + sum(bonds[k][0] for k in bonds if settlements[k] == "convert")
        cash = sum(bonds[k][1] for k in bonds if settlements[k] == "cash")
        result.append({"name": "+".join(f"{k}:{v}" for k, v in settlements.items()), "shares": base+extra,
                       "grossCashStressWon": cash, "settlements": settlements})
    return result


MIN_GROWTH_BPS, MAX_GROWTH_BPS, MAX_MULTIPLE = -2000, 3000, 40


def bounds(review, net, branches, policy):
    if not 0 < review["lowPER"] <= review["highPER"] <= MAX_MULTIPLE:
        raise InputGap("valuationMultipleOutOfRange")
    if not MIN_GROWTH_BPS <= review["lowGrowthBps"] <= review["highGrowthBps"] <= MAX_GROWTH_BPS:
        raise InputGap("valuationGrowthOutOfRange")
    years, denom = policy["valueYears"], Decimal(10_000)
    hurdle = 1 + Decimal(policy["valueReturnBps"]) / denom
    fee = Decimal(policy["assumedFeeBpsPerSide"]) / denom

    def value(growth, multiple, branch):
        terminal = (Decimal(net) * (1 + Decimal(growth)/denom)**years * multiple)
        today = (terminal / hurdle**years - branch["grossCashStressWon"]) / branch["shares"]
        return max(0, int((today * (1-fee) / (1+fee)).to_integral_value(rounding=ROUND_FLOOR)))

    evaluated = [branch | {"lowWon": value(review["lowGrowthBps"], review["lowPER"], branch),
                           "highWon": value(review["highGrowthBps"], review["highPER"], branch),
                           "settlementNeutralLowWon": value(review["lowGrowthBps"], review["lowPER"],
                                                            branch | {"grossCashStressWon": 0})} for branch in branches]
    return {"branches": evaluated, "entryCeilingWon": min(r["lowWon"] for r in evaluated),
            "upperValueWon": max(r["highWon"] for r in evaluated),
            "settlementNeutralLowWon": min(r["settlementNeutralLowWon"] for r in evaluated),
            "basis": "grossImmediateCashStressWithoutInterestOrProceedsOffsets"}
