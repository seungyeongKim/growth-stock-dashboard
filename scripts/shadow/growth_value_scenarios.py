"""Describe conditional future and present values using only the already-reviewed price model."""

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from itertools import product
from fractions import Fraction

import growth_value_adjustments as value
import growth_assumption_reference as reference


MAX_SAFE = 2**53-1
POLICY_KEYS = ("valueYears", "valueReturnBps", "assumedFeeBpsPerSide")
ASSUMPTION_KEYS = ("lowGrowthBps", "highGrowthBps", "lowPER", "highPER")


def integer(n, lower=0):
    return type(n) is int and lower <= n <= MAX_SAFE


def parameters(assumptions):
    if not isinstance(assumptions, dict) or any(type(assumptions.get(k)) is not int for k in (*POLICY_KEYS, *ASSUMPTION_KEYS)):
        return False
    return (1 <= assumptions["valueYears"] <= 10 and 0 <= assumptions["valueReturnBps"] <= 10_000 and
            0 <= assumptions["assumedFeeBpsPerSide"] < 10_000 and
            0 < assumptions["lowPER"] <= assumptions["highPER"] <= value.MAX_MULTIPLE and
            value.MIN_GROWTH_BPS <= assumptions["lowGrowthBps"] <= assumptions["highGrowthBps"] <= value.MAX_GROWTH_BPS)


def verified_branches(result):
    """Check the original model inputs against its already-approved outputs before reuse."""
    if result.get("status") != "calculated" or result.get("executionEligible") is not False:
        return None
    a = result.get("assumptions")
    required = ("valuationBaseWon", "issuedShares", "dilutedShares", "reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon")
    if not parameters(a) or not all(integer(result.get(k), 1) for k in required):
        return None
    if not (result["reviewCeilingWon"] <= result["rawReviewCeilingWon"] <= result["improvementScenarioWon"] and
            result["issuedShares"] <= result["dilutedShares"]):
        return None
    branches = result.get("scenarioBranches")
    if not isinstance(branches, list) or not 1 <= len(branches) <= 8:
        return None
    clean = []
    for b in branches:
        if (not isinstance(b, dict) or not isinstance(b.get("name"), str) or not b["name"] or
                not integer(b.get("shares"), result["issuedShares"]) or not integer(b.get("grossCashStressWon")) or
                b["shares"] > result["dilutedShares"] or not isinstance(b.get("settlements"), dict) or
                any(not isinstance(k, str) or not isinstance(v, str) or v not in {"convert", "cash", "shareAward"} for k, v in b["settlements"].items())):
            return None
        clean.append({k: b[k] for k in ("name", "shares", "grossCashStressWon", "settlements")})
    if len({b["name"] for b in clean}) != len(clean) or max(b["shares"] for b in clean) != result["dilutedShares"]:
        return None
    keys = sorted(clean[0]["settlements"])
    if len(keys) > 3 or any(set(b["settlements"]) != set(keys) for b in clean):
        return None
    choices = [{b["settlements"][k] for b in clean} for k in keys]
    if any(c not in ({"shareAward"}, {"convert", "cash"}) for c in choices):
        return None
    expected = set(product(*(sorted(c) for c in choices)))
    observed = [tuple(b["settlements"][k] for k in keys) for b in clean]
    if set(observed) != expected or len(observed) != len(expected):
        return None
    try:
        check = value.bounds(a, result["valuationBaseWon"], clean, a)
    except (ArithmeticError, KeyError, ValueError, TypeError, value.InputGap):
        return None
    if check["entryCeilingWon"] != result["rawReviewCeilingWon"] or check["upperValueWon"] != result["improvementScenarioWon"]:
        return None
    return clean


def required_at_multiple(close, base, multiple, years, return_bps, fee_bps, branches):
    """Invert the existing hurdle/fee/settlement formula across all capital outcomes."""
    if (not all(integer(v, 1) for v in (close, base, multiple, years)) or multiple > value.MAX_MULTIPLE or years > 10 or
            not integer(return_bps) or return_bps > 10_000 or not integer(fee_bps) or fee_bps >= 10_000 or not branches):
        return None
    try:
        scale = Decimal(10_000)
        hurdle, fee = 1 + Decimal(return_bps)/scale, Decimal(fee_bps)/scale
        computed = []
        for b in branches:
            shares, cash = b["shares"], b["grossCashStressWon"]
            if not integer(shares, 1) or not integer(cash):
                return None
            required = (Decimal(close) * shares * (1+fee)/(1-fee) + cash) * hurdle**years / multiple
            computed.append((required, shares))
        total, shares = max(computed)
        eps, growth = total/shares, ((total/base)**(Decimal(1)/years)-1)*scale
        required_growth = int(growth.to_integral_value(rounding=ROUND_CEILING))
        required_eps = int(eps.to_integral_value(rounding=ROUND_CEILING))
        required_total = int(total.to_integral_value(rounding=ROUND_CEILING))
        if not integer(required_eps, 1) or not integer(required_total, 1) or abs(required_growth) > MAX_SAFE:
            return None
        return {"terminalEpsWon": required_eps, "terminalBaseEarningsWon": required_total, "annualGrowthBps": required_growth,
                "years": years, "multiple": multiple, "returnBps": return_bps}
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None


def capital_sensitivity(result, branches):
    """Invert the verified model for the exit multiple and extra share capacity."""
    try:
        a=result["assumptions"]; close=result["closeWon"]; base=result["valuationBaseWon"]
        if not parameters(a) or not integer(close,1) or not integer(base,1) or not branches:
            return None
        years=a["valueYears"]
        hurdle=Fraction(10000+a["valueReturnBps"],10000)**years
        net_fee=Fraction(10000-a["assumedFeeBpsPerSide"],10000+a["assumedFeeBpsPerSide"])
        rows=[]
        minimum=[]
        for growth in dict.fromkeys((a["lowGrowthBps"],a["highGrowthBps"])):
            earnings=base*Fraction(10000+growth,10000)**years
            if earnings<=0:
                return None
            required=max((Fraction(close*b["shares"],1)/net_fee+b["grossCashStressWon"])*hurdle/earnings for b in branches)
            hundredths=-(-(required*100).numerator//(required*100).denominator)
            if not integer(hundredths,1):
                return None
            minimum.append({"growthBps":growth,"minimumExitMultipleHundredths":hundredths})
            for multiple in dict.fromkeys((a["lowPER"],a["highPER"])):
                capacities=[]
                for b in branches:
                    allowed=(earnings*multiple/hurdle-b["grossCashStressWon"])*net_fee/close
                    cap=max(0,allowed.numerator//allowed.denominator)
                    capacities.append((cap-b["shares"],b["name"],cap,b["shares"]))
                headroom,name,allowed,modeled=min(capacities)
                if not integer(allowed) or abs(headroom)>MAX_SAFE:
                    return None
                rows.append({"growthBps":growth,"exitMultiple":multiple,"limitingBranch":name,
                             "modeledShares":modeled,"maximumTotalSharesAtClose":allowed,
                             "additionalShareHeadroom":headroom})
        return {"schema":1,"basis":"reviewedExitMultipleAndIncrementalShareStress","usedForValuation":False,
                "forecastVerified":False,"futureIssuanceVerified":False,"changesValuation":False,
                "newProceedsOrEarningsIncluded":False,"closeWon":close,"issuedShares":result["issuedShares"],
                "branches":branches,"minimumExitMultiples":minimum,"shareCapacityScenarios":rows}
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return None


def build(result, *, as_of=None):
    branches = verified_branches(result)
    close = result.get("closeWon")
    if not branches or not integer(close, 1):
        return None
    a, base = result["assumptions"], result["valuationBaseWon"]
    years = a["valueYears"]
    rows, inverse, downside = [], [], []
    archived_reference = reference.load_for_session(as_of)
    try:
        for growth in dict.fromkeys((a["lowGrowthBps"], a["highGrowthBps"])):
            for multiple in dict.fromkeys((a["lowPER"], a["highPER"])):
                g = {"lowGrowthBps": growth, "highGrowthBps": growth, "lowPER": multiple, "highPER": multiple}
                ranges = value.bounds(g, base, branches, a)
                earning = Decimal(base) * (1+Decimal(growth)/10_000)**years
                terminal = [int((earning*multiple/b["shares"]).to_integral_value(rounding=ROUND_FLOOR)) for b in branches]
                row = {"growthBps": growth, "exitMultiple": multiple,
                       "terminalBaseEarningsWon": int(earning.to_integral_value(rounding=ROUND_FLOOR)),
                       "terminalGrossPerShareMinWon": min(terminal), "terminalGrossPerShareMaxWon": max(terminal),
                       "presentReviewValueMinWon": ranges["entryCeilingWon"], "presentReviewValueMaxWon": ranges["upperValueWon"]}
                if any(not integer(row[k]) for k in row if k.endswith("Won")):
                    return None
                if historical := reference.joint_reference(archived_reference, growth, multiple, a):
                    row["historicalReference"] = historical
                rows.append(row)
        # A no-growth scenario is not a floor. Test deterioration within the
        # existing model domain without changing the reviewed range or ceiling.
        for growth in (value.MIN_GROWTH_BPS, -1000):
            if growth >= a["lowGrowthBps"]:
                continue
            multiple = a["lowPER"]
            stress = value.bounds({"lowGrowthBps": growth, "highGrowthBps": growth, "lowPER": multiple, "highPER": multiple}, base, branches, a)
            row = {"growthBps": growth, "exitMultiple": multiple, "stressPresentMinWon": stress["entryCeilingWon"],
                   "stressPresentMaxWon": stress["upperValueWon"], "usedForValuation": False}
            if any(not integer(row[k]) for k in ("stressPresentMinWon", "stressPresentMaxWon")):
                return None
            if historical := reference.joint_reference(archived_reference, growth, multiple, a):
                row["historicalReference"] = historical
            downside.append(row)
        for multiple in dict.fromkeys((a["lowPER"], a["highPER"])):
            req = required_at_multiple(close, base, multiple, years, a["valueReturnBps"], a["assumedFeeBpsPerSide"], branches)
            if not req:
                return None
            growth = req["annualGrowthBps"]
            inverse.append(req | {"growthVsReviewedRange": "aboveReviewedGrowth" if growth > a["highGrowthBps"] else
                                  "atOrBelowLowGrowth" if growth <= a["lowGrowthBps"] else "withinReviewedGrowth",
                                  "aboveModelGrowthLimit": growth > value.MAX_GROWTH_BPS})
    except (ArithmeticError, KeyError, ValueError, TypeError, value.InputGap):
        return None
    output = {"schema": 1, "basis": "reviewedConditionalValueOnly", "executionEnabled": False, "changesValuation": False,
            "closeWon": close, "valuationBaseWon": base, "reviewCeilingWon": result["reviewCeilingWon"],
            "reviewedUpperPresentValueWon": result["improvementScenarioWon"], "years": years,
            "returnBps": a["valueReturnBps"], "reviewedGrowthRangeBps": [a["lowGrowthBps"], a["highGrowthBps"]],
            "modelGrowthLimitBps": value.MAX_GROWTH_BPS, "futureGrowthForecastVerified": False, "terminalMultipleVerified": False,
            "terminalGrossBeforeImmediateCashStress": True, "cashStressInPresentValue": True,
            "pricePosition": "withinReviewCeiling" if close <= result["reviewCeilingWon"] else
                             "aboveReviewedUpperPresentValue" if close > result["improvementScenarioWon"] else "betweenReviewedPresentValues",
            "scenarios": rows, "requiredGrowthAtClose": inverse, "unapprovedDownsideStress": downside}
    if capital := capital_sensitivity(result,branches):
        output["capitalSensitivity"]=capital
    return output
