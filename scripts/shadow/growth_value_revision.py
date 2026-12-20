"""Preserve changes to a fully reviewed value basis; market prices are not inputs."""

from growth_normalized_history import CORP, digest, integer


BASIS = "reviewedValueBasisHistory"
ASSUMPTION_KEYS = ("lowGrowthBps", "highGrowthBps", "lowPER", "highPER", "valueYears",
                   "valueReturnBps", "assumedFeeBpsPerSide", "cashTaxStressBps")


def capture(record, approval, corp, session, triggers):
    if not isinstance(corp, str) or not CORP.fullmatch(corp) or not isinstance(approval.get("priceScenarioBranches"), list):
        return "inputUnverified"
    try:
        point = {k: approval[k] for k in ("valuationBaseWon", "issuedShares", "dilutedShares", "reviewCeilingWon",
                                         "rawReviewCeilingWon", "improvementScenarioWon", "receiptBasis", "documentHashes", "priceScenarioBranches")}
        point["assumptions"] = {k: approval["assumptions"][k] for k in ASSUMPTION_KEYS}
        point["corp"] = corp
        if not all(integer(point[k], 1) for k in ("valuationBaseWon", "issuedShares", "dilutedShares", "reviewCeilingWon",
                                                  "rawReviewCeilingWon", "improvementScenarioWon")):
            return "inputUnverified"
    except (KeyError, TypeError, ValueError):
        return "inputUnverified"
    key = digest(point)
    history = record.get("valueRevisionHistory")
    if history is None:
        history = {"schema": 1, "basis": BASIS, "usedForValuation": False, "observations": []}
    if (not isinstance(history, dict) or history.get("schema") != 1 or history.get("basis") != BASIS or
            history.get("usedForValuation") is not False or not isinstance(history.get("observations"), list)):
        return "archiveUnverified"
    old = history["observations"]
    for p in old:
        if (not isinstance(p, dict) or not set(point).issubset(p) or p.get("corp") != corp or p.get("basisId") !=
                digest({k: v for k, v in p.items() if k not in ("basisId", "asOf", "triggers")})):
            return "archiveUnverified"
    if old and old[-1]["basisId"] == key:
        return "unchangedBasis"
    obs = point | {"basisId": key, "asOf": session, "triggers": sorted(set(triggers))}
    prior = old[-1] if old else None
    record["valueRevisionHistory"] = history | {"observations": [*old, obs]}
    summary = {"basis": BASIS, "usedForValuation": False, "asOf": session, "observations": len(old)+1,
               "currentCeilingWon": point["reviewCeilingWon"], "currentUpperWon": point["improvementScenarioWon"],
               "currentBaseWon": point["valuationBaseWon"], "changedComponents": []}
    if prior:
        changed = []
        for label, keys in (("earningsOrCashBase", ("valuationBaseWon",)), ("capital", ("issuedShares", "dilutedShares", "priceScenarioBranches")),
                            ("filingEvidence", ("receiptBasis", "documentHashes")), ("reviewPrice", ("reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon"))):
            if any(point[k] != prior[k] for k in keys):
                changed.append(label)
        for label, keys in (("growth", ("lowGrowthBps", "highGrowthBps")), ("multiple", ("lowPER", "highPER")),
                            ("returnAndCosts", ("valueYears", "valueReturnBps", "assumedFeeBpsPerSide")), ("cashTax", ("cashTaxStressBps",))):
            if any(point["assumptions"][k] != prior["assumptions"][k] for k in keys):
                changed.append(label)
        summary.update(previousAsOf=prior["asOf"], previousCeilingWon=prior["reviewCeilingWon"], previousUpperWon=prior["improvementScenarioWon"],
                       previousBaseWon=prior["valuationBaseWon"], changedComponents=changed)
    record["valueRevisionSummary"] = summary
    return "recorded"


def current_identity(record, corp):
    history = record.get("valueRevisionHistory")
    old = history.get("observations") if isinstance(history, dict) else None
    summary = record.get("valueRevisionSummary")
    record["valueRevisionIdentityVerified"] = bool(isinstance(corp, str) and CORP.fullmatch(corp) and isinstance(old, list) and old and
        history.get("schema") == 1 and history.get("basis") == BASIS and history.get("usedForValuation") is False and
        all(isinstance(p, dict) and p.get("corp") == corp and p.get("basisId") ==
            digest({k: v for k, v in p.items() if k not in ("basisId", "asOf", "triggers")}) for p in old) and
        isinstance(summary, dict) and summary.get("basis") == BASIS and summary.get("usedForValuation") is False and
        summary.get("observations") == len(old) and summary.get("asOf") == old[-1].get("asOf") and
        summary.get("currentCeilingWon") == old[-1].get("reviewCeilingWon") and summary.get("currentUpperWon") == old[-1].get("improvementScenarioWon") and
        summary.get("currentBaseWon") == old[-1].get("valuationBaseWon"))
