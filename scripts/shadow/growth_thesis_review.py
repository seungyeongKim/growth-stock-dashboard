"""Explain a growth hypothesis and reverse the existing valuation scenario without changing it."""

from decimal import Decimal
import re
from urllib.parse import parse_qs, urlsplit

import growth_momentum
import growth_value_scenarios as value_scenarios
import growth_business_drivers as drivers
import growth_business_evidence as business
import growth_shareholder_growth as shareholder
import growth_cash_drivers as cash_drivers
import growth_asset_efficiency as asset_efficiency
import growth_customer_exposure as customer_exposure
import growth_segment_profit as segment_profit
import growth_research_investment as research_investment
import growth_acquisition_evidence as acquisition
import growth_scope_roster as scope_roster
import growth_profit_bridge as profit_bridge


RECEIPT = re.compile(r"\d{14}")
PERIODIC = re.compile(r"사업보고서|반기보고서|분기보고서")


def observed_branch(result):
    if result.get("status") != "calculated" or result.get("executionEligible") is not False:
        return None
    try:
        params = result["assumptions"]
        values = [params[k] for k in ("lowPER", "valueYears", "valueReturnBps", "assumedFeeBpsPerSide")]
        close, base, raw = (result[k] for k in ("closeWon", "valuationBaseWon", "rawReviewCeilingWon"))
        per, years, return_bps, fee_bps = values
        if type(raw) is not int or raw <= 0:
            return None
        required = value_scenarios.required_at_multiple(close, base, per, years, return_bps, fee_bps, result["scenarioBranches"])
        return {k: required[k] for k in ("terminalEpsWon", "annualGrowthBps", "years", "multiple", "returnBps")} if required else None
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


def build(result, facts, record, when, engine, *, raw=None, prior_business=None, prior_shareholder=None, prior_cash_drivers=None, prior_asset_efficiency=None, prior_customer_exposure=None, prior_segment_profit=None, prior_research_investment=None, prior_acquisition=None, prior_scope_roster=None, prior_profit_bridge=None):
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
    if not newer_report and (growth := drivers.reported(facts, when)):
        thesis["reportedGrowthDrivers"] = growth
    if not newer_report and (eps := shareholder.build(facts,raw,when,thesis.get("reportedGrowthDrivers"),prior_shareholder)):
        thesis["shareholderGrowth"]=eps
    if not newer_report and (cash := cash_drivers.build(facts, raw, when, prior_cash_drivers)):
        thesis["operatingCashDrivers"] = cash
    if not newer_report and (asset := asset_efficiency.build(facts,raw,when,prior_asset_efficiency)):
        thesis["assetEfficiency"] = asset
        thesis["assetEfficiencyStatus"] = "observed"
    elif facts.get("hasInterim") is True:
        thesis["assetEfficiencyStatus"] = "newerPeriodicReportPending" if newer_report else "originalEvidencePending"
    if not newer_report and (exposure := customer_exposure.build(facts,raw,when,prior_customer_exposure)):
        thesis["customerExposure"] = exposure
        thesis["customerExposureStatus"] = "observed"
    elif facts.get("hasInterim") is True:
        thesis["customerExposureStatus"] = "newerPeriodicReportPending" if newer_report else "originalEvidencePending"
    if not newer_report and (profit := segment_profit.build(facts,raw,when,prior_segment_profit)):
        thesis["segmentProfit"] = profit
        thesis["segmentProfitStatus"] = "observed"
    elif facts.get("hasInterim") is True:
        thesis["segmentProfitStatus"] = "newerPeriodicReportPending" if newer_report else "originalEvidencePending"
    if not newer_report and (research := research_investment.build(facts,raw,when,prior_research_investment)):
        thesis["researchInvestment"] = research
        thesis["researchInvestmentStatus"] = "observed"
    elif facts.get("hasInterim") is True:
        thesis["researchInvestmentStatus"] = "newerPeriodicReportPending" if newer_report else "originalEvidencePending"
    if not newer_report and (deal := acquisition.build(facts,raw,when,prior_acquisition)):
        thesis["acquisitionEvidence"] = deal
        thesis["acquisitionEvidenceStatus"] = "observed"
    elif facts.get("hasInterim") is True and facts.get("scope") == "CFS":
        thesis["acquisitionEvidenceStatus"] = "newerPeriodicReportPending" if newer_report else "originalEvidencePending"
    if not newer_report and (roster := scope_roster.build(facts,raw,when,prior_scope_roster)):
        thesis["scopeRoster"] = roster
    if not newer_report and (bridge := profit_bridge.build(facts,raw,when,prior_profit_bridge)):
        thesis["profitBridge"] = bridge
        thesis["profitBridgeStatus"] = "observed"
    elif facts.get("hasInterim") is True:
        thesis["profitBridgeStatus"] = "newerPeriodicReportPending" if newer_report else "originalEvidencePending"
    if not newer_report and (requirement := drivers.requirements(result, facts, when, engine)):
        thesis["businessPriceRequirement"] = requirement
    if not newer_report and isinstance(facts.get("eventFlags"), list):
        evidence = business.from_original(raw, receipt, facts.get("scope"), facts.get("periodEnd"), when.date().isoformat(),
                                          sales_won=(facts.get("recent") or {}).get("salesWon"))
        if comparison := business.compare_sales_mix(raw, facts, evidence, when.date().isoformat()):
            evidence["salesMixComparison"] = comparison
        evidence = business.retain(prior_business, evidence, facts, when.date().isoformat())
        if evidence:
            notices = facts.get("businessNotices")
            if isinstance(notices, list):
                evidence["recentBusinessNotices"] = [n | {"interpretationStatus": "sameDayTimingUnverified" if n["receipt"][:8] == when.strftime("%Y%m%d") else "originalTermsPending"}
                                                     for n in notices[-8:]]
            thesis["businessFilingEvidence"] = evidence
        thesis["growthFeasibility"] = business.assess(thesis, evidence)
    if not newer_report and (momentum := growth_momentum.reported_momentum(facts, when)):
        thesis["quarterMomentum"] = momentum
    return thesis
