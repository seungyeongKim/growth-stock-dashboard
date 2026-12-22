"""Reverse the reviewed earnings-and-cash constraint without projecting a new value."""

from fractions import Fraction

import growth_value_scenarios as scenarios


BASIS_KEYS = ("annualAdjustedOwnerWon", "trailingAdjustedOwnerWon",
              "annualStressedCashWon", "trailingStressedCashWon")


def ceildiv(n, d):
    return -(-n // d)


def growth_bps(current, target, years):
    # Exact integer inversion: the first whole basis point that covers the target.
    lo, hi = -10000, scenarios.MAX_SAFE
    needed = target * 10000**years
    if current * (10000 + hi)**years < needed:
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if current * (10000 + mid)**years >= needed:
            hi = mid
        else:
            lo = mid + 1
    return lo


def reviewed_basis(result):
    try:
        earnings = result["annualAndTrailingAdjustedEarningsWon"]
        cash = result["cashBridge"]["taxStressedPostInvestmentWon"]
        return dict(zip(BASIS_KEYS, (earnings["annual"], earnings["ttm"], cash["annual"], cash["ttm"]), strict=True))
    except (KeyError, TypeError):
        return None


def calculate(requirement, reported, basis):
    """Both future profit and cash must cover the already-reviewed inverse target."""
    try:
        if (not isinstance(basis, dict) or set(basis) != set(BASIS_KEYS) or
                not all(scenarios.integer(v, 1) for v in basis.values()) or
                min(basis.values()) != requirement["reviewedBaseWon"] or
                reported["usedForValuation"] is not False or reported["organicGrowthVerified"] is not False or
                reported["basis"] != "reportedYtdOperatingBridge" or
                reported["recentReceipt"] != requirement["recentReceipt"] or
                reported["periodEnd"] != requirement["periodEnd"]):
            return None
        sales, years = requirement["trailingSalesWon"], requirement["years"]
        op = reported["operating"]
        recent, prior = op["currentSalesWon"], op["priorSalesWon"]
        if not all(scenarios.integer(v, 1) for v in (sales, years, recent, prior)) or years > 10:
            return None
        owner, cash = basis["trailingAdjustedOwnerWon"], basis["trailingStressedCashWon"]
        # Apply the observed same-period sales ratio only as a conditional sensitivity.
        num, den = recent**years, prior**years
        terminal_sales = sales * num // den
        terminal_owner, terminal_cash = owner * num // den, cash * num // den
        observed_bps = round(Fraction((recent - prior) * 10000, prior))
        if (not scenarios.integer(terminal_sales, 1) or not scenarios.integer(terminal_owner) or
                not scenarios.integer(terminal_cash) or abs(observed_bps) > scenarios.MAX_SAFE):
            return None
        rows = []
        for r in requirement["rows"]:
            target, multiple = r["requiredTerminalBaseWon"], r["multiple"]
            if not scenarios.integer(target, 1) or not scenarios.integer(multiple, 1):
                return None
            required_owner_sales = ceildiv(target * sales, owner)
            required_cash_sales = ceildiv(target * sales, cash)
            row = {
                "multiple": multiple, "requiredTerminalBaseWon": target,
                "requiredAnnualOwnerGrowthBps": growth_bps(owner, target, years),
                "requiredAnnualCashGrowthBps": growth_bps(cash, target, years),
                "requiredSalesAtUnchangedTrailingOwnerConversionWon": required_owner_sales,
                "requiredSalesAtUnchangedTrailingCashConversionWon": required_cash_sales,
                "requiredSalesToCoverBothAtUnchangedTrailingConversionsWon": max(required_owner_sales, required_cash_sales),
                "requiredOwnerAndCashToSalesAtObservedGrowthBps": ceildiv(target * 10000, terminal_sales),
                "ownerShortfallAtObservedSalesAndConversionWon": max(0, target - terminal_owner),
                "cashShortfallAtObservedSalesAndConversionWon": max(0, target - terminal_cash),
            }
            if any(type(v) is not int or abs(v) > scenarios.MAX_SAFE for v in row.values()):
                return None
            rows.append(row)
        if not rows:
            return None
        return {
            "schema": 1, "basis": "reviewedOwnerAndStressedCashJointRequirement", "usedForValuation": False,
            "forecastVerified": False, "changesValuation": False, "sameSalesGrowthVerifiedInFuture": False,
            "scope": reported["scope"], "recentReceipt": reported["recentReceipt"], "priorReceipt": reported["priorReceipt"],
            "periodEnd": reported["periodEnd"], "trailingSalesWon": sales, "years": years,
            "reviewedComponents": basis, "limitingComponents": [k for k in BASIS_KEYS if basis[k] == min(basis.values())],
            "trailingOwnerToSalesBps": owner * 10000 // sales, "trailingCashToSalesBps": cash * 10000 // sales,
            "observedYtdSalesWon": recent, "priorYtdSalesWon": prior, "observedYtdSalesGrowthBps": observed_bps,
            "conditionalTerminalSalesWon": terminal_sales, "conditionalTerminalOwnerWon": terminal_owner,
            "conditionalTerminalStressedCashWon": terminal_cash, "rows": rows,
        }
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None


def build(requirement, reported, result):
    if result.get("status") != "calculated" or result.get("executionEligible") is not False:
        return None
    return calculate(requirement, reported, reviewed_basis(result))


def observed_cash_alignment(reported, trend):
    """A reported growth/cash comparison, available even for valuation holds."""
    try:
        if (reported["basis"] != "reportedYtdOperatingBridge" or reported["usedForValuation"] is not False or
                reported["organicGrowthVerified"] is not False or trend["basis"] != "matchedReportedInterimCash" or
                trend["usedForValuation"] is not False or trend["periodEnd"] != reported["periodEnd"] or
                trend["scope"] != reported["scope"]):
            return None
        op = reported["operating"]
        p, r = trend["periods"]["prior"], trend["periods"]["recent"]
        if (p["receipt"] != reported["priorReceipt"] or r["receipt"] != reported["recentReceipt"] or
                p["receipt"] >= r["receipt"]):
            return None
        sales = (op["priorSalesWon"], op["currentSalesWon"])
        profits = (op["priorOperatingWon"], op["currentOperatingWon"])
        residual = tuple(v["cashAfterInvestmentAndFinancingLeaseWon"] for v in (p, r))
        if (not all(scenarios.integer(v, 1) for v in sales) or
                not all(type(v) is int and abs(v) <= scenarios.MAX_SAFE for v in (*profits, *residual)) or
                any(v["cfoWon"] - v["investmentAndFinancingLeaseWon"] != net for v, net in zip((p, r), residual, strict=True))):
            return None
        change = residual[1] - residual[0]
        if change != trend["changesWon"]["cashAfterInvestmentAndFinancingLeaseWon"] or abs(change) > scenarios.MAX_SAFE:
            return None
        both = sales[1] > sales[0] and profits[1] > profits[0] > 0
        turnaround = sales[1] > sales[0] and profits[0] <= 0 < profits[1]
        state = ("turnaroundWithCashDeficit" if turnaround and residual[1] < 0 else
                 "turnaroundWithNonNegativeCash" if turnaround else
                 "notBothGrowingFromPositiveOperating" if not both else
                 "growthWithCashDeficit" if residual[1] < 0 else
                 "growthWithLowerResidualCash" if change < 0 else
                 "growthWithHigherResidualCash" if change > 0 else "growthWithUnchangedResidualCash")
        return {"schema": 1, "basis": "matchedReportedSalesOperatingAndPostInvestmentCash", "usedForValuation": False,
                "normalizedFutureCashVerified": False, "scope": trend["scope"], "periodEnd": trend["periodEnd"],
                "priorReceipt": p["receipt"], "recentReceipt": r["receipt"], "state": state,
                "priorSalesWon": sales[0], "recentSalesWon": sales[1],
                "priorOperatingWon": profits[0], "recentOperatingWon": profits[1],
                "priorCashToSalesBps": residual[0]*10000//sales[0], "recentCashToSalesBps": residual[1]*10000//sales[1],
                "cashChangeWon": change,
                "cfoChangeWon": r["cfoWon"]-p["cfoWon"],
                "investmentAndLeaseChangeWon": r["investmentAndFinancingLeaseWon"]-p["investmentAndFinancingLeaseWon"]}
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
