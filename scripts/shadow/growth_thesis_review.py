"""Explain a growth hypothesis and reverse the existing valuation scenario without changing it."""

from decimal import Decimal, ROUND_CEILING
import re
from urllib.parse import parse_qs, urlsplit

import growth_momentum


RECEIPT = re.compile(r"\d{14}")
PERIODIC = re.compile(r"사업보고서|반기보고서|분기보고서")


def observed_branch(result):
    if result.get("status") != "calculated" or result.get("executionEligible") is not False:
        return None
    try:
        params = result["assumptions"]
        values = [params[k] for k in ("lowPER", "valueYears", "valueReturnBps", "assumedFeeBpsPerSide")]
        close, base, raw = (result[k] for k in ("closeWon", "valuationBaseWon", "rawReviewCeilingWon"))
        if not all(type(v) is int for v in (*values, close, base, raw)):
            return None
        per, years, return_bps, fee_bps = values
        if not (1 <= per <= 40 and 1 <= years <= 10 and 0 <= return_bps <= 10_000
                and 0 <= fee_bps < 10_000 and min(close, base, raw) > 0):
            return None
        scale = Decimal(10_000)
        hurdle, fee = 1 + Decimal(return_bps)/scale, Decimal(fee_bps)/scale
        computed = []
        # Solve the existing value equation for terminal earnings at today's close.
        for branch in result["scenarioBranches"]:
            shares, cash = branch["shares"], branch["grossCashStressWon"]
            if not all(type(v) is int for v in (shares, cash)) or shares <= 0 or cash < 0:
                return None
            required = (Decimal(close) * shares * (1+fee)/(1-fee) + cash) * hurdle**years / per
            computed.append((required, shares))
        total, shares = max(computed)
        eps = total / shares
        growth = ((total / base)**(Decimal(1)/years) - 1) * scale
        required_growth = int(growth.to_integral_value(rounding=ROUND_CEILING))
        required_eps = int(eps.to_integral_value(rounding=ROUND_CEILING))
        if not (0 < required_eps <= 2**53-1 and abs(required_growth) <= 2**53-1):
            return None
        return {"terminalEpsWon": required_eps, "annualGrowthBps": required_growth, "years": years,
                "multiple": per, "returnBps": return_bps}
    except (KeyError, ValueError, TypeError, ArithmeticError):
        return None


def source_matches(record, when, receipt, engine):
    if not isinstance(record, dict) or not isinstance(receipt, str) or not RECEIPT.fullmatch(receipt):
        return False
    if record.get("receipt") != receipt or receipt[:8] >= when.strftime("%Y%m%d"):
        return False
    source = record.get("source")
    if not engine.official(source):
        return False
    query = {k.lower(): v for k, v in parse_qs(urlsplit(source).query).items()}
    return (query.get("rcpno", query.get("acptno")) == [receipt]
            and all(isinstance(record.get(k), str) and record[k].strip()
                    for k in ("evidence", "counterpoint", "nextCheck", "section")))


def build(result, facts, record, when, engine):
    facts = facts or {}
    receipt = facts.get("recentReceipt")
    newer_report = any(
        isinstance(receipt, str) and e.get("receipt", "") > receipt and PERIODIC.search(e.get("title", ""))
        for e in (facts.get("eventFlags") or [])
    )
    if not newer_report and source_matches(record, when, receipt, engine):
        thesis = {"evidenceStatus": "observed", "businessEvidence": record["evidence"],
                  "counterpoint": record["counterpoint"], "nextCheck": record["nextCheck"],
                  "receipt": receipt, "source": record["source"], "section": record["section"]}
        checks = record.get("filingChecks")
        if isinstance(checks, list) and all(isinstance(check, str) and check.strip() for check in checks):
            thesis["filingChecks"] = checks
        event_proofs = record.get("growthEventReviews")
        if isinstance(event_proofs, dict):
            verified = {}
            for event, proof in event_proofs.items():
                if (not RECEIPT.fullmatch(event) or event[:8] >= when.strftime("%Y%m%d") or not isinstance(proof, dict) or
                        not engine.official(proof.get("source")) or not isinstance(proof.get("assessment"), str) or
                        not proof["assessment"].strip() or not isinstance(proof.get("documentSha256"), str) or
                        not re.fullmatch(r"[a-f0-9]{64}", proof["documentSha256"])):
                    continue
                query = {k.lower(): v for k, v in parse_qs(urlsplit(proof["source"]).query).items()}
                if query.get("rcpno", query.get("acptno")) == [event]:
                    verified[event] = proof["documentSha256"]
            if verified:
                thesis["checkedGrowthReceipts"] = sorted(verified)
                thesis["checkedGrowthDocumentHashes"] = verified
    else:
        thesis = {"evidenceStatus": "notCurrent" if record else "unverified"}
    recent, prior, direct = (facts.get(k) or {} for k in ("recent", "prior", "directPrior"))
    if (facts.get("hasInterim") is True and isinstance(receipt, str) and RECEIPT.fullmatch(receipt)
            and receipt[:8] < when.strftime("%Y%m%d")
            and all(type(row.get(k)) is int for row in (recent, prior, direct) for k in ("salesWon", "operatingWon"))
            and all(prior[k] == direct[k] for k in ("salesWon", "operatingWon"))
            and min(prior["salesWon"], recent["salesWon"]) > 0):
        sales = (Decimal(recent["salesWon"]) / prior["salesWon"] - 1) * 100
        margin = ((Decimal(recent["operatingWon"]) / recent["salesWon"])
                  - (Decimal(prior["operatingWon"]) / prior["salesWon"])) * 100
        thesis["reportedTrend"] = {"salesGrowthPct": float(round(sales, 1)),
                                    "operatingMarginChangePp": float(round(margin, 1))}
    if market := observed_branch(result):
        thesis["priceRequirement"] = market
    if not newer_report and (momentum := growth_momentum.reported_momentum(facts, when)):
        thesis["quarterMomentum"] = momentum
    return thesis
