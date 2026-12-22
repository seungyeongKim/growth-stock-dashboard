"""Reconcile reported growth drivers and translate reviewed value into business requirements."""

from datetime import date
from decimal import Decimal

import growth_momentum as momentum
import growth_value_scenarios as scenarios
import growth_review_prices as prices
import growth_joint_requirements as joint


def money(value):
    return type(value) is int and abs(value) <= scenarios.MAX_SAFE


def operating_split(current, prior):
    if not momentum.valid_period(current) or not momentum.valid_period(prior):
        return None
    sales, old_sales = current["salesWon"], prior["salesWon"]
    op, old_op = current["operatingWon"], prior["operatingWon"]
    change = op - old_op
    # Hold the old margin fixed for the sales effect, assign the interaction to margin.
    sales_effect = Decimal(sales - old_sales) * old_op / old_sales
    sales_won = int(sales_effect.to_integral_value())
    margin_won = change - sales_won
    group = ("turnedProfitable" if old_op <= 0 < op else
             ("salesLed" if sales_effect * 2 >= change else "marginLed")
             if sales > old_sales and op > old_op > 0 else "notBothGrowingFromProfit")
    return {"currentSalesWon": sales, "priorSalesWon": old_sales,
            "currentOperatingWon": op, "priorOperatingWon": old_op,
            "operatingChangeWon": change, "salesEffectWon": sales_won, "marginEffectWon": margin_won,
            "classification": group}


def interim_identity(facts, when):
    if (facts.get("hasInterim") is not True or facts.get("scope") not in {"CFS", "OFS"} or
            not isinstance(facts.get("eventFlags"), list)):
        return False
    try:
        end = date.fromisoformat(facts["periodEnd"])
        prior_end = end.replace(year=end.year - 1)
        recent, prior = (momentum.receipt_day(facts.get(k)) for k in ("recentReceipt", "priorPeriodReceipt"))
    except (ValueError, KeyError, TypeError):
        return False
    return (end.month, end.day) in {(3, 31), (6, 30), (9, 30)} and bool(
        recent and prior and prior_end <= prior < recent and end <= recent < when.date())


def equal_fields(current, prior, direct, fields):
    return all(money(r.get(k)) for r in (current, prior, direct) for k in fields) and all(
        prior[k] == direct[k] for k in fields)


def reported(facts, when):
    if not interim_identity(facts, when):
        return None
    current, prior, direct = (facts.get(k) or {} for k in ("recent", "prior", "directPrior"))
    if not equal_fields(current, prior, direct, momentum.FIELDS):
        return None
    bridge = operating_split(current, prior)
    if not bridge:
        return None
    out = {"schema": 1, "basis": "reportedYtdOperatingBridge", "usedForValuation": False,
           "scope": facts["scope"], "periodEnd": facts["periodEnd"], "recentReceipt": facts["recentReceipt"],
           "priorReceipt": facts["priorPeriodReceipt"], "organicGrowthVerified": False, "operating": bridge}
    if equal_fields(current, prior, direct, ("ownerWon",)):
        owner_change = current["ownerWon"] - prior["ownerWon"]
        ownership = {"currentOwnerWon": current["ownerWon"], "priorOwnerWon": prior["ownerWon"],
                     "ownerChangeWon": owner_change,
                     "ownerLessOperatingChangeWon": owner_change - bridge["operatingChangeWon"],
                     "normalizedOwnerGrowthVerified": False}
        if equal_fields(current, prior, direct, ("pretaxWon",)):
            pretax_change = current["pretaxWon"] - prior["pretaxWon"]
            ownership.update(currentPretaxWon=current["pretaxWon"], priorPretaxWon=prior["pretaxWon"],
                             pretaxChangeWon=pretax_change,
                             pretaxLessOperatingChangeWon=pretax_change - bridge["operatingChangeWon"],
                             ownerLessPretaxChangeWon=owner_change - pretax_change)
        out["ownerBridge"] = ownership
    return out


def requirements(result, facts, when, engine):
    """Two conditional paths, not a sales forecast or a new approved price."""
    scenario = scenarios.build(result, as_of=when.date().isoformat())
    if not scenario or not scenarios.integer(result.get("closeWon"), 1):
        return None
    if not interim_identity(facts, when):
        return None  # No annual-only comparative receipt in this input contract.
    try:
        binding = {k: facts[k] for k in prices.BINDING} | {"sha256": engine.shadow.fingerprint(prices.financial_basis(facts))}
    except (KeyError, TypeError, ValueError):
        return None
    if result.get("reviewedFinancialBinding") != binding:
        return None
    annual, recent, prior, direct, ttm = (facts.get(k) or {} for k in ("annual", "recent", "prior", "directPrior", "ttm"))
    if (not equal_fields(recent, prior, direct, ("salesWon",)) or
            not all(money(p.get("salesWon")) and p["salesWon"] > 0 for p in (annual, recent, prior, ttm)) or
            ttm["salesWon"] != annual["salesWon"] + recent["salesWon"] - prior["salesWon"]):
        return None
    receipts = [facts.get(k) for k in ("annualReceipt", "recentReceipt", "priorPeriodReceipt")]
    if any(not momentum.receipt_day(r) or momentum.receipt_day(r) >= when.date() or
           "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + r not in facts.get("sources", []) for r in receipts):
        return None
    sales, base = ttm["salesWon"], result["valuationBaseWon"]
    if not 0 < base <= sales:
        return None
    a = result["assumptions"]
    rows = []
    for req in scenario["requiredGrowthAtClose"]:
        multiple = req["multiple"]
        total = req["terminalBaseEarningsWon"]
        demand = (total * sales + base - 1) // base
        conversion_bps = (total * 10000 + sales - 1) // sales
        if not scenarios.integer(demand, 1) or not scenarios.integer(conversion_bps, 1):
            return None
        rows.append({"multiple": multiple, "requiredTerminalBaseWon": total,
                     "requiredTerminalSalesAtSameConversionWon": demand,
                     "requiredAnnualSalesGrowthBps": req["annualGrowthBps"],
                     "requiredConversionAtFlatSalesBps": conversion_bps})
    output = {"schema": 1, "basis": "reviewedBaseToTrailingSalesConditional", "usedForValuation": False,
            "forecastVerified": False, "terminalMultipleVerified": False, "changesValuation": False,
            "periodEnd": facts["periodEnd"], "recentReceipt": facts["recentReceipt"], "trailingSalesWon": sales, "reviewedBaseWon": base,
            "baseToSalesBps": base * 10000 // sales, "closeWon": result["closeWon"],
            "years": a["valueYears"], "returnBps": a["valueReturnBps"], "rows": rows}
    if combined := joint.build(output, reported(facts, when), result):
        output["jointEarningsCashRequirement"] = combined
    return output
