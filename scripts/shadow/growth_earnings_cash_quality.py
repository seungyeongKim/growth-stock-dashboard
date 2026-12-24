"""Read-only profit attribution and conversion, without forecasting recurring amounts."""

from fractions import Fraction

import growth_fundamental_history as history


def attribution(period, scope):
    """Validate signed tax and attribution from the retained earnings reconciliation."""
    keys = ("operatingWon", "pretaxWon", "taxExpenseWon", "discontinuedWon", "minorityWon", "ownerWon")
    if scope not in {"CFS", "OFS"} or not all(history.signed(period.get(k)) for k in keys):
        return None
    op, pretax, tax, discontinued, minority, owner = (period[k] for k in keys)
    net = pretax-tax+discontinued
    if (scope == "OFS" and minority != 0 or net-minority != owner or
            not all(history.signed(v) for v in (net, pretax-op, owner-op))):
        return None
    return {k: period[k] for k in keys} | {"nonOperatingNetWon": pretax-op, "wholeNetWon": net,
            "ownerLessOperatingWon": owner-op}


def agrees(period, values):
    fields = {"salesWon", "operatingWon", "pretaxWon", "ownerWon", "cfoWon", "tangibleSpendWon"}
    return all(period[k] == values[k] for k in fields.intersection(period, values))


def original_net(period, scope):
    """Never infer a minority amount from a missing parent line or invent a tax line."""
    required = ("totalNetWon", "attributableNetWon", "pretaxWon", "operatingWon", "taxExpenseWon")
    if not all(history.signed(period.get(k)) for k in required):
        return None
    total, owner, pre, op, tax = (period[k] for k in required)
    if pre-tax != total or period.get("discontinuedNetWon", 0) != 0:
        return None
    return attribution({"operatingWon": op, "pretaxWon": pre, "ownerWon": owner,
                        "taxExpenseWon": tax, "minorityWon": total-owner, "discontinuedWon": 0}, scope)


def cash_check(row, reported, cash):
    """Compare like-for-like cumulative amounts. Never treat a partial bound as cash."""
    def get(key):
        return row.get(key, {}).get("value", {})

    kind = get("kindReview")
    periods = kind.get("periods", {})
    a, p = periods.get("recent", {}), periods.get("priorFiled", {})
    fields = ("operatingWon", "cfoWon", "salesWon")
    basis = "asFiledCumulativeKind"
    if not kind:
        # Daily candidate packets can participate even without a local KIND backfill.
        api = get("reportedApi")
        if (api.get("basis") != "reportedDartStatementRows" or api.get("usedForValuation") is not False or
                api.get("receipts", {}).get("recent") != row["recentReceipt"] or
                not row.get("periodEnd") or api.get("periodEnd") != row["periodEnd"] or api.get("scope") != row["scope"]):
            return None
        a = api.get("periods", {}).get("recent", {})
        p = api.get("periods", {}).get("prior", {}) if set(fields) <= set(api.get("directPriorMatchedFields", [])) else {}
        basis = "reportedDartRows"
    elif kind.get("usedForValuation") is not False or not kind.get("kindSources", {}).get("quarter"):
        return None
    if not all(history.signed(a.get(k)) for k in fields):
        return None
    current, old = cash["recent"], cash["prior"]
    if (not agrees(a, reported["recent"]) or any(not agrees(a, current[k]) for k in
            ("matchedAmounts", "apiAmounts", "originalReplayAmounts")) or
            current.get("reportedOriginalCfoWon") not in (None, a["cfoWon"])):
        return None
    out = {"basis": basis, "usedForValuation": False, "normalizedVerified": False,
           "operatingWon": a["operatingWon"], "cfoWon": a["cfoWon"], "salesWon": a["salesWon"],
           "cfoLessOperatingWon": a["cfoWon"]-a["operatingWon"]}
    if not history.signed(out["cfoLessOperatingWon"]):
        return None
    gaps = get("cashGaps").get("prior", [])
    comparable = (all(history.signed(p.get(k)) for k in fields)
                  and not any(g.get("field") == "cfoWon" and g.get("state") == "amountMismatch" for g in gaps)
                  and agrees(p, reported["priorDirect"]) and all(agrees(p, old[k]) for k in ("matchedAmounts", "apiAmounts"))
                  and get("profitBridge").get("comparisonState") != "directMismatch")
    if comparable:
        changes = {k:a[k]-p[k] for k in ("operatingWon", "cfoWon", "salesWon")}
        if all(history.signed(v) for v in changes.values()):
            out["changeWon"] = changes
            out["operatingUpCashDown"] = changes["operatingWon"] > 0 > changes["cfoWon"]
    out["comparison"] = ("currentFilingComparative" if kind else "directPriorApi") if "changeWon" in out else "reconcilePrior"
    driver = get("cashDrivers")
    changes = driver.get("changeWon", {})
    wc, rest = (changes.get(k) for k in ("assetLiabilityEffectWon","cfoExcludingAssetLiabilityEffectWon"))
    if (driver.get("comparisonState") == "directMatched" and driver.get("receipt") == row["recentReceipt"]
            and driver.get("scope") == row["scope"] and driver.get("periodEnd") == row["periodEnd"]
            and driver.get("currentAmounts", {}).get("cfoWon") == a["cfoWon"] and driver.get("comparativeAmounts", {}).get("cfoWon") == p.get("cfoWon")
            and history.signed(wc) and history.signed(rest) and wc+rest == changes.get("cfoWon") == out.get("changeWon", {}).get("cfoWon")):
        out["operatingCashDriversWon"] = {"assetLiabilityEffectWon":wc, "remainingCashChangeWon":rest}
    original = get("profitBridge").get("periods", {}).get("current", {})
    b = attribution(a, row["scope"]) if kind else original_net(original, row["scope"])
    if (not b or current["matchedAmounts"].get("pretaxWon", b["pretaxWon"]) != b["pretaxWon"] or
            not agrees(b, reported["recent"]) or b["operatingWon"] != a["operatingWon"] or
            any(original.get(k, None) not in (None, b[field]) for k, field in (
                ("taxExpenseWon","taxExpenseWon"), ("totalNetWon","wholeNetWon"), ("attributableNetWon","ownerWon")))):
        return out
    out["afterTax"] = b
    # Group CFO must be compared with total group net, not parent-attributed earnings.
    if b["wholeNetWon"] > 0:
        out["operatingCashToNetBps"] = round(Fraction(a["cfoWon"]*10000, b["wholeNetWon"]))
        for field, grade in (("matchedPostInvestmentWon", "originalAndApi"), ("originalReplayPostInvestmentWon", "original"),
                             ("apiPostInvestmentWon", "apiOnly")):
            if history.signed(current.get(field)):
                out["postCashToNetBps"] = round(Fraction(current[field]*10000, b["wholeNetWon"]))
                out["postCashBasis"] = grade
                break
    if kind and "changeWon" in out and (old_net := attribution(p, row["scope"])):
        out["ownerChangeWon"] = b["ownerWon"]-old_net["ownerWon"]
        out["ownerChangeDriversWon"] = {k: (b[k]-old_net[k])*sign for k, sign in (
            ("operatingWon", 1), ("nonOperatingNetWon", 1), ("taxExpenseWon", -1),
            ("discontinuedWon", 1), ("minorityWon", -1))}
    return out
