"""Check a published or staged research-only feed against its durable evidence."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import json
from pathlib import Path

import growth_entry_timing as timing
import growth_first_entry as entry
import growth_first_entry_ledger as ledger
from growth_review_health import hold_summary
import growth_joint_requirements as joint
import growth_fundamental_history as fundamental_history
import growth_shareholder_growth as shareholder
import growth_cash_drivers as cash_drivers
import growth_asset_efficiency as asset_efficiency
import growth_customer_exposure as customer_exposure
import growth_segment_profit as segment_profit
import growth_research_investment as research_investment
import growth_acquisition_evidence as acquisition
import growth_scope_roster as scope_roster
import growth_profit_bridge as profit_bridge
import growth_value_scenarios as value_scenarios


ROOT = Path(__file__).resolve().parents[2]
PRICE_FIELDS = ("reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon", "valuationBaseWon", "dilutedShares", "assumptions")
ACTIVE = {"unchangedBasis", "recalculated"}


def verify_business_requirement(row):
    requirement = (row.get("thesisReview") or {}).get("businessPriceRequirement")
    if requirement is None:
        return
    try:
        scenario = row["valuationScenarios"]
        sales, base = requirement["trailingSalesWon"], requirement["reviewedBaseWon"]
        if (row["status"] != "calculated" or requirement["basis"] != "reviewedBaseToTrailingSalesConditional" or
                requirement["schema"] != 1 or any(requirement.get(k) is not False for k in (
                    "usedForValuation", "forecastVerified", "terminalMultipleVerified", "changesValuation")) or
                not entry.positive(sales) or base != row["valuationBaseWon"] or not 0 < base <= sales or
                requirement["closeWon"] != row["closeWon"] or requirement["baseToSalesBps"] != base * 10000 // sales or
                requirement["years"] != scenario["years"] or requirement["returnBps"] != scenario["returnBps"]):
            raise ValueError("Invalid business requirement basis")
        expected = [{"multiple": r["multiple"], "requiredTerminalBaseWon": r["terminalBaseEarningsWon"],
                     "requiredTerminalSalesAtSameConversionWon": (r["terminalBaseEarningsWon"] * sales + base - 1) // base,
                     "requiredAnnualSalesGrowthBps": r["annualGrowthBps"],
                     "requiredConversionAtFlatSalesBps": (r["terminalBaseEarningsWon"] * 10000 + sales - 1) // sales}
                    for r in scenario["requiredGrowthAtClose"]]
        if not expected or requirement["rows"] != expected:
            raise ValueError("Business requirement differs from approved inverse values")
        if (combined := requirement.get("jointEarningsCashRequirement")) is not None:
            growth = row["thesisReview"]["reportedGrowthDrivers"]
            if (not isinstance(combined, dict) or
                    joint.calculate(requirement, growth, combined.get("reviewedComponents")) != combined):
                raise ValueError("Joint earnings and cash constraint differs from conditional requirements")
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        raise ValueError("Unverified business requirement") from None


def verify_business_feasibility(row):
    thesis = row.get("thesisReview") or {}
    assessment = thesis.get("growthFeasibility")
    report = thesis.get("businessFilingEvidence") or {}
    if assessment is None:
        return
    try:
        requirement = thesis.get("businessPriceRequirement")
        if any(assessment.get(k) is not False for k in ("usedForValuation", "forecastVerified", "annualSalesCoverageVerified")):
            raise ValueError("Unverified future sales coverage")
        if requirement is None:
            if assessment["state"] != "valuationBasisPending" or "requiredGrowthScenarios" in assessment:
                raise ValueError("Missing reviewed requirement")
        else:
            expected = [(r["multiple"], r["requiredAnnualSalesGrowthBps"], r["requiredTerminalSalesAtSameConversionWon"]-requirement["trailingSalesWon"])
                        for r in requirement["rows"]]
            actual = [(r["multiple"], r["requiredAnnualSalesGrowthBps"], r["requiredTerminalSalesIncreaseWon"])
                      for r in assessment["requiredGrowthScenarios"]]
            if row["status"] != "calculated" or assessment["state"] != "forwardRevenueEvidenceInsufficient" or actual != expected:
                raise ValueError("Inconsistent required business growth")
            for required, observed in zip(requirement["rows"], assessment["requiredGrowthScenarios"], strict=True):
                if (mix_requirement := observed.get("unchangedMixRequirement")) is not None:
                    mix = report["salesMix"]
                    primary = max(mix["parts"], key=lambda p:p["reportedSalesWon"])
                    total = mix["reportedTotalSalesWon"]
                    if (mix_requirement.get("futureMixVerified") is not False or mix_requirement["label"] != primary["label"] or
                            mix_requirement["requiredTerminalPrimarySalesWon"] != (required["requiredTerminalSalesAtSameConversionWon"]*primary["reportedSalesWon"]+total-1)//total):
                        raise ValueError("Unverified unchanged-mix requirement")
        if report.get("state") in {"observed", "noVerifiedQuantitativeEvidence", "businessSectionNotLocated"}:
            if any(report.get(k) is not False for k in ("usedForValuation", "forecastRevenueVerified", "businessMetricScopeVerified")):
                raise ValueError("Unverified business evidence used as forecast")
            orders = report.get("orders") or {}
            for o in orders.get("tables", []):
                if o.get("recognizedFutureRevenueVerified") is not False:
                    raise ValueError("Backlog treated as future sales")
                if o.get("basis") == "reportedBacklogRollforward":
                    if o.get("newFirmOrdersVerified") is not False or o["reportedOpeningBacklogWon"]+o["reportedNetAdditionsWon"]-o["reportedDeliveryReductionWon"] != o["reportedBacklogWon"]:
                        raise ValueError("Backlog rollforward mismatch")
                elif o["reportedOrderTotalWon"]-o["reportedDeliveredWon"] != o["reportedBacklogWon"]:
                    raise ValueError("Backlog mismatch")
            if any(c.get("salesCapacityVerified") is not False for c in report.get("capacity", [])):
                raise ValueError("Physical capacity treated as sales")
            if any(p.get("incrementalSalesVerified") is not False or p.get("completionVerified") is not False or
                   p["reportedTotalInvestmentWon"]-p["reportedInvestedWon"] != p["reportedRemainingInvestmentWon"] for p in report.get("investmentPlans", [])):
                raise ValueError("Unverified investment completion")
            mix = report.get("salesMix")
            if mix is not None and (mix.get("futureSalesVerified") is not False or
                                    sum(p["reportedSalesWon"] for p in mix["parts"]) != mix["reportedTotalSalesWon"] or
                                    abs(mix["reportedTotalSalesWon"]-mix["financialSalesWon"])*2 > mix["unitWon"]):
                raise ValueError("Sales mix mismatch")
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        raise ValueError("Unverified business feasibility evidence") from None


def verify_shareholder(row,as_of=None):
    thesis=row.get("thesisReview") or {}
    record=thesis.get("shareholderGrowth")
    if record is None:
        return
    try:
        reported=thesis.get("reportedGrowthDrivers")
        c,p=record["current"],record["prior"]
        if not shareholder.valid_report(c) or (p is not None and not shareholder.valid_report(p)):
            raise ValueError("Unverified original EPS")
        if as_of and (c["observedOn"]>as_of or p and p["observedOn"]>as_of):
            raise ValueError("Original observation after publication")
        if reported and (c["receipt"]!=reported["recentReceipt"] or c["scope"]!=reported["scope"] or
                         c["periodEnd"]!=reported["periodEnd"] or p and p["receipt"]!=reported["priorReceipt"]):
            raise ValueError("Unmatched statement receipt")
        expected=shareholder.compare(c,p,reported)
        flags={k:record[k] for k in ("currentOriginalRechecked","priorOriginalRechecked")}
        if not all(type(v) is bool for v in flags.values()) or flags["priorOriginalRechecked"] and not p or record!=expected|flags:
            raise ValueError("Inconsistent reported EPS comparison")
    except (KeyError,TypeError,ValueError):
        raise ValueError("Unverified shareholder growth comparison") from None


def verify_capital_sensitivity(row):
    s=row.get("valuationScenarios") or {}
    capital=s.get("capitalSensitivity")
    if capital is None:
        return
    try:
        result=row|{"issuedShares":capital["issuedShares"],"scenarioBranches":capital["branches"],"executionEligible":False}
        branches=value_scenarios.verified_branches(result)
        if not branches or value_scenarios.capital_sensitivity(result,branches)!=capital:
            raise ValueError("Capital assumptions do not reconcile")
    except (KeyError,TypeError,ValueError):
        raise ValueError("Unverified exit multiple and incremental share stress") from None


def verify_cash_drivers(row, as_of=None):
    thesis = row.get("thesisReview") or {}
    r = thesis.get("operatingCashDrivers")
    if r is None:
        return
    try:
        c, p = r["current"], r["prior"]
        if not cash_drivers.valid_report(c) or p is not None and not cash_drivers.valid_report(p):
            raise ValueError("Unverified cash statement")
        if as_of and (c["observedOn"] > as_of or p and p["observedOn"] > as_of):
            raise ValueError("Future cash statement")
        if (reported := thesis.get("reportedGrowthDrivers")) and (c["receipt"] != reported["recentReceipt"] or
                c["scope"] != reported["scope"] or c["periodEnd"] != reported["periodEnd"] or p and p["receipt"] != reported["priorReceipt"]):
            raise ValueError("Cash statement period mismatch")
        if type(r["currentOriginalRechecked"]) is not bool or r != cash_drivers.compare(c,p) | {"currentOriginalRechecked":r["currentOriginalRechecked"]}:
            raise ValueError("Cash bridge mismatch")
    except (KeyError, TypeError, ValueError):
        raise ValueError("Unverified operating cash drivers") from None


def verify_asset_efficiency(row, as_of=None):
    thesis = row.get("thesisReview") or {}
    r = thesis.get("assetEfficiency")
    state = thesis.get("assetEfficiencyStatus")
    try:
        if r is None:
            if state not in (None,"originalEvidencePending","newerPeriodicReportPending"):
                raise ValueError("Invalid pending asset evidence")
            return
        if state != "observed":
            raise ValueError("Invalid asset evidence state")
        c,p = r["current"],r["prior"]
        if not asset_efficiency.valid_report(c) or p is not None and not asset_efficiency.valid_report(p):
            raise ValueError("Unverified original balance statement")
        if as_of and (c["observedOn"]>as_of or p and p["observedOn"]>as_of):
            raise ValueError("Future original observation")
        if reported := thesis.get("reportedGrowthDrivers"):
            if (c["receipt"],c["scope"],c["periodEnd"]) != (reported["recentReceipt"],reported["scope"],reported["periodEnd"]) or p and p["receipt"]!=reported["priorReceipt"]:
                raise ValueError("Mismatched financial receipts")
            o = reported["operating"]
            facts = {"recent":{"salesWon":o["currentSalesWon"],"operatingWon":o["currentOperatingWon"]},
                     "prior":{"salesWon":o["priorSalesWon"],"operatingWon":o["priorOperatingWon"]}}
            if not asset_efficiency.matches_facts(c,facts,"current","recent") or not asset_efficiency.matches_facts(c,facts,"comparative","prior") or p and not asset_efficiency.matches_facts(p,facts,"current","prior"):
                raise ValueError("Unmatched operating amounts")
        if type(r["currentOriginalRechecked"]) is not bool or r != asset_efficiency.compare(c,p)|{"currentOriginalRechecked":r["currentOriginalRechecked"]}:
            raise ValueError("Asset bridge mismatch")
    except (KeyError,TypeError,ValueError):
        raise ValueError("Unverified asset efficiency") from None


def verify_customer_exposure(row, as_of=None):
    thesis=row.get("thesisReview") or {}
    r=thesis.get("customerExposure")
    state=thesis.get("customerExposureStatus")
    try:
        if r is None:
            if state not in (None,"originalEvidencePending","newerPeriodicReportPending"):
                raise ValueError("Invalid pending customer evidence")
            return
        c,p=r["current"],r["prior"]
        if state!="observed" or not customer_exposure.valid_report(c) or p is not None and not customer_exposure.valid_report(p):
            raise ValueError("Unverified customer note")
        if as_of and (c["observedOn"]>as_of or p and p["observedOn"]>as_of):
            raise ValueError("Future customer disclosure")
        if reported:=thesis.get("reportedGrowthDrivers"):
            if (c["receipt"],c["scope"],c["periodEnd"])!=(reported["recentReceipt"],reported["scope"],reported["periodEnd"]) or p and p["receipt"]!=reported["priorReceipt"]:
                raise ValueError("Mismatched reporting scope")
            for column,key in (("current","currentSalesWon"),("comparative","priorSalesWon")):
                if abs(customer_exposure.sales_amounts(c["income"],column)[1]-reported["operating"][key])*2>c["income"]["unitWon"]:
                    raise ValueError("Mismatched reported revenue")
            if p and abs(customer_exposure.sales_amounts(p["income"],"current")[1]-reported["operating"]["priorSalesWon"])*2>p["income"]["unitWon"]:
                raise ValueError("Mismatched direct prior revenue")
        if type(r["currentOriginalRechecked"]) is not bool or r!=customer_exposure.compare(c,p)|{"currentOriginalRechecked":r["currentOriginalRechecked"]}:
            raise ValueError("Customer concentration or sensitivity mismatch")
    except (KeyError,TypeError,ValueError):
        raise ValueError("Unverified customer exposure") from None


def verify_segment_profit(row,as_of=None):
    thesis=row.get("thesisReview") or {}
    r=thesis.get("segmentProfit");state=thesis.get("segmentProfitStatus")
    try:
        if r is None:
            if state not in (None,"originalEvidencePending","newerPeriodicReportPending"):
                raise ValueError("Invalid segment evidence state")
            return
        c,p=r["current"],r["prior"]
        if state!="observed" or not segment_profit.valid_report(c) or p is not None and not segment_profit.valid_report(p):
            raise ValueError("Unverified segment original")
        if as_of and (c["observedOn"]>as_of or p and p["observedOn"]>as_of):
            raise ValueError("Future segment original")
        if reported:=thesis.get("reportedGrowthDrivers"):
            if (c["receipt"],c["scope"],c["periodEnd"])!=(reported["recentReceipt"],reported["scope"],reported["periodEnd"]) or p and p["receipt"]!=reported["priorReceipt"]:
                raise ValueError("Unmatched reporting receipts")
            o=reported["operating"]
            facts={"recent":{"salesWon":o["currentSalesWon"],"operatingWon":o["currentOperatingWon"]},
                   "prior":{"salesWon":o["priorSalesWon"],"operatingWon":o["priorOperatingWon"]}}
            if not asset_efficiency.matches_facts(c,facts,"current","recent") or not asset_efficiency.matches_facts(c,facts,"comparative","prior") or p and not asset_efficiency.matches_facts(p,facts,"current","prior"):
                raise ValueError("Unmatched corporate income")
        if type(r["currentOriginalRechecked"]) is not bool or r!=segment_profit.compare(c,p)|{"currentOriginalRechecked":r["currentOriginalRechecked"]}:
            raise ValueError("Unmatched segment reconciliation")
    except (KeyError,TypeError,ValueError):
        raise ValueError("Unverified segment profit") from None


def verify_research_investment(row,as_of=None):
    thesis=row.get("thesisReview") or {}
    r=thesis.get("researchInvestment");state=thesis.get("researchInvestmentStatus")
    try:
        if r is None:
            if state not in (None,"originalEvidencePending","newerPeriodicReportPending"):
                raise ValueError("Invalid research evidence state")
            return
        c,p=r["current"],r["prior"]
        if state!="observed" or not research_investment.valid_report(c) or p is not None and not research_investment.valid_report(p):
            raise ValueError("Unverified original")
        if as_of and (c["observedOn"]>as_of or p and p["observedOn"]>as_of):
            raise ValueError("Future original")
        if reported:=thesis.get("reportedGrowthDrivers"):
            if (c["receipt"],c["scope"],c["periodEnd"])!=(reported["recentReceipt"],reported["scope"],reported["periodEnd"]) or p and p["receipt"]!=reported["priorReceipt"]:
                raise ValueError("Unmatched reporting receipts")
            o=reported["operating"]
            facts={"recent":{"salesWon":o["currentSalesWon"],"operatingWon":o["currentOperatingWon"]},
                   "prior":{"salesWon":o["priorSalesWon"],"operatingWon":o["priorOperatingWon"]}}
            if not asset_efficiency.matches_facts(c,facts,"current","recent") or not asset_efficiency.matches_facts(c,facts,"comparative","prior") or p and not asset_efficiency.matches_facts(p,facts,"current","prior"):
                raise ValueError("Unmatched corporate income")
        if type(r["currentOriginalRechecked"]) is not bool or r!=research_investment.compare(c,p)|{"currentOriginalRechecked":r["currentOriginalRechecked"]}:
            raise ValueError("Unmatched research reconciliation")
    except (KeyError,TypeError,ValueError):
        raise ValueError("Unverified research investment") from None


def verify_acquisition(row,as_of=None):
    thesis=row.get("thesisReview") or {}
    r=thesis.get("acquisitionEvidence");state=thesis.get("acquisitionEvidenceStatus")
    try:
        if r is None:
            if state not in (None,"originalEvidencePending","newerPeriodicReportPending"):
                raise ValueError("Invalid acquisition evidence state")
            return
        c=r["current"]
        if state!="observed" or type(r["currentOriginalRechecked"]) is not bool or not acquisition.valid_report({k:v for k,v in r.items() if k!="currentOriginalRechecked"}):
            raise ValueError("Unreconciled acquisition evidence")
        if as_of and c["observedOn"]>as_of:
            raise ValueError("Future original")
        if reported:=thesis.get("reportedGrowthDrivers"):
            if (c["receipt"],c["scope"],c["periodEnd"])!=(reported["recentReceipt"],reported["scope"],reported["periodEnd"]):
                raise ValueError("Unmatched report")
            o=reported["operating"]
            facts={"recent":{"salesWon":o["currentSalesWon"],"operatingWon":o["currentOperatingWon"]},
                   "prior":{"salesWon":o["priorSalesWon"],"operatingWon":o["priorOperatingWon"]}}
            if not asset_efficiency.matches_facts(c,facts,"current","recent") or not asset_efficiency.matches_facts(c,facts,"comparative","prior"):
                raise ValueError("Unmatched corporate income")
    except (KeyError,ValueError,TypeError):
        raise ValueError("Unverified acquisition evidence") from None


def verify_scope_roster(row,as_of=None):
    thesis=row.get("thesisReview") or {};r=thesis.get("scopeRoster")
    if r is None:return
    try:
        c,p=r["current"]["financial"],r["prior"]["financial"]
        if type(r["bothOriginalsRechecked"]) is not bool or r!=scope_roster.compare(r["current"],r["prior"])|{"bothOriginalsRechecked":r["bothOriginalsRechecked"]}:
            raise ValueError("Unmatched roster")
        if as_of and max(c["observedOn"],p["observedOn"])>as_of:raise ValueError("Future original")
        if g:=thesis.get("reportedGrowthDrivers"):
            if (c["receipt"],c["scope"],c["periodEnd"],p["receipt"])!=(g["recentReceipt"],g["scope"],g["periodEnd"],g["priorReceipt"]):raise ValueError("Unmatched receipts")
            o=g["operating"]
            f={"recent":{"salesWon":o["currentSalesWon"],"operatingWon":o["currentOperatingWon"]},
               "prior":{"salesWon":o["priorSalesWon"],"operatingWon":o["priorOperatingWon"]}}
            if not asset_efficiency.matches_facts(c,f,"current","recent") or not asset_efficiency.matches_facts(c,f,"comparative","prior") or not asset_efficiency.matches_facts(p,f,"current","prior"):raise ValueError("Unmatched income")
    except (KeyError,ValueError,TypeError,AttributeError):
        raise ValueError("Unverified consolidation roster") from None


def verify_profit_bridge(row,as_of=None):
    thesis=row.get("thesisReview") or {};r=thesis.get("profitBridge");state=thesis.get("profitBridgeStatus")
    try:
        if r is None:
            if state not in (None,"originalEvidencePending","newerPeriodicReportPending"):raise ValueError("Invalid earnings bridge state")
            return
        c=r["current"]["financial"];p=r["prior"]["financial"] if r["prior"] else None
        if state!="observed" or type(r["currentOriginalRechecked"]) is not bool or r!=profit_bridge.compare(r["current"],r["prior"])|{"currentOriginalRechecked":r["currentOriginalRechecked"]}:
            raise ValueError("Unmatched reported profit")
        if as_of and (c["observedOn"]>as_of or p and p["observedOn"]>as_of):raise ValueError("Future original")
        if g:=thesis.get("reportedGrowthDrivers"):
            if (c["receipt"],c["scope"],c["periodEnd"])!=(g["recentReceipt"],g["scope"],g["periodEnd"]) or p and p["receipt"]!=g["priorReceipt"]:
                raise ValueError("Unmatched receipts")
            o=g["operating"];f={"recent":{"salesWon":o["currentSalesWon"],"operatingWon":o["currentOperatingWon"]},
                                "prior":{"salesWon":o["priorSalesWon"],"operatingWon":o["priorOperatingWon"]}}
            if not asset_efficiency.matches_facts(c,f,"current","recent") or not asset_efficiency.matches_facts(c,f,"comparative","prior") or p and not asset_efficiency.matches_facts(p,f,"current","prior"):raise ValueError("Unmatched corporate income")
            owner=g.get("ownerBridge") or {}
            for period,prefix in (("current","current"),("comparative","prior")):
                d=r["periods"][period]
                for key,field in (("pretaxWon","PretaxWon"),("attributableNetWon","OwnerWon")):
                    if key in d and prefix+field in owner and not profit_bridge.close(d[key],owner[prefix+field],c["income"]["unitWon"],1):raise ValueError("Unmatched owner basis")
    except (KeyError,ValueError,TypeError,AttributeError):
        raise ValueError("Unverified profit bridge") from None


def verify_rows(section, label):
    if section.get("executionEnabled") is not False or not isinstance(section.get("companies"), dict):
        raise ValueError(f"{label}: missing read-only company data")
    counts = Counter()
    for code, row in section["companies"].items():
        if not entry.CODE.fullmatch(code) or not isinstance(row, dict) or row.get("status") not in {"held", "calculated"}:
            raise ValueError(f"{label}: invalid company record")
        counts[row["status"]] += 1
        verify_shareholder(row,section.get("asOf"))
        verify_cash_drivers(row,section.get("asOf"))
        verify_asset_efficiency(row,section.get("asOf"))
        verify_customer_exposure(row,section.get("asOf"))
        verify_segment_profit(row,section.get("asOf"))
        verify_research_investment(row,section.get("asOf"))
        verify_acquisition(row,section.get("asOf"))
        verify_scope_roster(row,section.get("asOf"))
        verify_profit_bridge(row,section.get("asOf"))
        audits = (((row.get("discovery") or {}).get("automaticReview") or {}),
                  (((row.get("filingEvidenceLedger") or {}).get("topics") or {}).get("cash") or {}))
        for audit in audits:
            trend = audit.get("cashTrend") or {}
            if (alignment := trend.get("growthAlignment")) is not None:
                reported = (row.get("thesisReview") or {}).get("reportedGrowthDrivers")
                # A newer periodic report can legitimately suppress the current
                # thesis; the dated historical cash comparison is then not current.
                if reported is not None and joint.observed_cash_alignment(reported, trend) != alignment:
                    raise ValueError("Unverified growth and cash alignment")
        if row["status"] == "held":
            if (any(k in row for k in ("reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon", "valuationScenarios")) or
                    (row.get("thesisReview") or {}).get("businessPriceRequirement") is not None):
                raise ValueError(f"{label}: held company contains an active price")
            verify_business_feasibility(row)
            continue
        if (not all(k in row for k in PRICE_FIELDS) or not all(entry.positive(row.get(k)) for k in
                ("closeWon", "reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon", "valuationBaseWon", "dilutedShares")) or
                not row["reviewCeilingWon"] <= row["rawReviewCeilingWon"] <= row["improvementScenarioWon"]):
            raise ValueError(f"{label}: calculated price basis invalid")
        s = row.get("valuationScenarios")
        if s is not None and (s.get("executionEnabled") is not False or s.get("changesValuation") is not False or
                              s.get("reviewCeilingWon") != row["reviewCeilingWon"] or s.get("closeWon") != row["closeWon"]):
            raise ValueError(f"{label}: conditional scenario differs from published price")
        verify_business_requirement(row)
        verify_capital_sensitivity(row)
        verify_business_feasibility(row)
    declared = section.get("counts")
    if (not isinstance(declared, dict) or any(k not in ("held", "calculated") or type(v) is not int or v < 0 for k,v in declared.items()) or
            dict(counts) != {k: v for k, v in declared.items() if v != 0}):
        raise ValueError(f"{label}: result counts mismatch")
    return dict(counts)


def verify_fundamentals(feed, previous):
    book = feed.get("fundamentalHistory")
    old = (previous or {}).get("fundamentalHistory")
    if book is None:
        if old is not None:
            raise ValueError("Fundamental evidence archive disappeared")
        return
    if not fundamental_history.valid_book(book) or book["asOf"] != feed["asOf"]:
        raise ValueError("Invalid fundamental evidence archive")
    if old is not None:
        if not fundamental_history.valid_book(old):
            raise ValueError("Unverified prior fundamental archive")
        for field in ("records","reportedCashRecords"):
            for corp, points in old.get(field,{}).items():
                if book.get(field,{}).get(corp,[])[:len(points)] != points:
                    raise ValueError("Fundamental period evidence changed or disappeared")
    primary = feed.get("companies") or {}
    extra = (feed.get("scanFollowup") or {}).get("companies") or {}
    watch = (feed.get("valuationWatch") or {}).get("records") or {}
    summaries = [(c,(r.get("thesisReview") or {}).get("fundamentalHistory")) for c,r in (primary|extra).items()]
    summaries.extend((c,r.get("fundamentalHistorySummary")) for c,r in watch.items())
    for code,s in summaries:
        if s is None:
            continue
        if not isinstance(s,dict) or type(s.get("currentBasisObserved")) is not bool:
            raise ValueError("Invalid fundamental history summary")
        # Same-session supplement can append observations. Keep the original
        # primary summary frozen at its particular archived basis if appended.
        corp = s.get("corp")
        packets = book["records"].get(corp) or []
        target = next((i for i,p in enumerate(packets) if p["basisId"] == s.get("basisId")),None)
        if target is None or s.get("code") != code:
            raise ValueError("Fundamental history missing its issuer basis")
        expected = fundamental_history.summarize(packets,code,corp,s.get("scope"),feed["asOf"],
                         current_basis=s["basisId"] if s["currentBasisObserved"] else None)
        if expected != s:
            # A follow-up is allowed to retain the immutable original summary.
            frozen = fundamental_history.summarize(packets[:target+1],code,corp,s.get("scope"),feed["asOf"],
                         current_basis=s["basisId"] if s["currentBasisObserved"] else None)
            if not feed.get("scanFollowup") or frozen != s:
                raise ValueError("Fundamental history summary differs from reviewed records")
    summaries = [(c,(r.get("thesisReview") or {}).get("annualCashHistory")) for c,r in (primary|extra).items()]
    summaries.extend((c,r.get("annualCashHistory")) for c,r in watch.items())
    for code,s in summaries:
        if s is None:
            continue
        if not isinstance(s,dict) or type(s.get("currentBasisObserved")) is not bool or s.get("code") != code:
            raise ValueError("Invalid annual cash history summary")
        corp = s.get("corp")
        packets = book.get("reportedCashRecords",{}).get(corp) or []
        target = next((i for i,p in enumerate(packets) if p["basisId"]==s.get("basisId")),None)
        if target is None:
            raise ValueError("Annual cash history missing its issuer basis")
        expected = fundamental_history.cash_summary(packets,code,corp,s.get("scope"),feed["asOf"],
                    current_basis=s["basisId"] if s["currentBasisObserved"] else None)
        if expected != s:
            frozen = fundamental_history.cash_summary(packets[:target+1],code,corp,s.get("scope"),feed["asOf"],
                         current_basis=s["basisId"] if s["currentBasisObserved"] else None)
            if not feed.get("scanFollowup") or frozen != s:
                raise ValueError("Annual cash history differs from original records")


def verify_watch(feed, previous, warnings):
    watch = feed.get("valuationWatch")
    old = (previous or {}).get("valuationWatch") or {}
    old_records = old.get("records") or {}
    if watch is None:
        if old_records:
            raise ValueError("Previously tracked issuers disappeared")
        warnings.append("valuationWatchNotPublishedYet")
        return {}
    if watch.get("schema") != 1 or watch.get("executionEnabled") is not False or watch.get("asOf") != feed["asOf"] or not isinstance(watch.get("records"), dict):
        raise ValueError("Invalid valuation watch publication")
    records = watch["records"]
    if set(old_records)-set(records):
        raise ValueError("Previously tracked issuers disappeared")
    if Counter(r.get("state") for r in records.values()) != Counter(watch.get("counts") or {}):
        raise ValueError("Valuation watch counts mismatch")
    for code, r in records.items():
        if r.get("code") != code:
            raise ValueError("Valuation watch issuer identity mismatch")
        prior = old_records.get(code) or {}
        for field in ("normalizedHistory", "valueRevisionHistory"):
            if field in prior:
                old_book = prior[field]
                new_book = r.get(field)
                old_points = old_book.get("observations") if isinstance(old_book, dict) else None
                new_points = new_book.get("observations") if isinstance(new_book, dict) else None
                if not isinstance(old_points, list):
                    if old_book != new_book:
                        raise ValueError(f"{code}: unverified archive was replaced")
                elif not isinstance(new_points, list) or new_points[:len(old_points)] != old_points:
                    raise ValueError(f"{code}: retained evidence was removed or changed")
        if r.get("state") in ACTIVE:
            approval = r.get("lastApproved") or {}
            if (r.get("lastMonitoredOn") != feed["asOf"] or not entry.positive(r.get("currentCloseWon")) or
                    not entry.positive(r.get("currentReviewCeilingWon")) or r.get("currentReviewCeilingWon") != approval.get("reviewCeilingWon") or
                    r.get("currentImprovementScenarioWon") != approval.get("improvementScenarioWon")):
                raise ValueError(f"{code}: active watch price differs from its approval")
            current_scenario=r.get("currentValuationScenarios") or {}
            if capital:=current_scenario.get("capitalSensitivity"):
                if approval.get("priceScenarioBranches") is not None and capital.get("branches")!=approval["priceScenarioBranches"]:
                    raise ValueError(f"{code}: watch capital branches differ from approval")
                verify_capital_sensitivity(approval|{"status":"calculated","closeWon":r["currentCloseWon"],
                                                     "valuationScenarios":current_scenario})
        elif any(k in r for k in ("currentReviewCeilingWon", "currentImprovementScenarioWon", "currentValuationScenarios")):
            raise ValueError(f"{code}: inactive watch retains a current price")
        verify_shareholder({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_cash_drivers({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_asset_efficiency({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_customer_exposure({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_segment_profit({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_research_investment({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_acquisition({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_scope_roster({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
        verify_profit_bridge({"thesisReview":r.get("latestThesis") or {}},feed["asOf"])
    return {"tracked": len(records), "states": watch["counts"]}


def verify_journal(feed, book, old_book, warnings):
    through, index = ledger.read(book)
    day = date.fromisoformat(feed["asOf"])
    if through and through > day:
        raise ValueError("First-entry ledger is newer than the publication")
    if through != day:
        warnings.append("firstEntryLedgerNotCurrent")
    if old_book:
        old_day, old_index = ledger.read(old_book)
        if old_day and (through is None or through < old_day):
            raise ValueError("First-entry ledger date moved backwards")
        if set(old_index)-set(index):
            raise ValueError("Frozen first-entry cases disappeared")
        retained = ledger.merge(old_index, {"schema": entry.SCHEMA, "asOf": through.isoformat(), "executionEnabled": False,
                                            "performanceMeasured": False, "cases": list(index.values())}) if through else {}
        if retained != index:
            raise ValueError("Frozen first-entry observations changed")
    journal = feed.get("firstEntryEvidence")
    if journal is not None:
        visible = journal.get("cases") or []
        journal_day = date.fromisoformat(journal["asOf"])
        if journal.get("executionEnabled") is not False or journal.get("performanceMeasured") is not False or journal_day > day or (through and journal_day > through):
            raise ValueError("Public first-entry preview date or execution state invalid")
        for r in visible:
            stored = index.get(ledger.case_key(r, journal_day))
            if stored != r and (not stored or journal_day == through or r["status"] != ledger.WAIT or
                                any(stored.get(k) != r.get(k) for k in (stored.keys() | r.keys())-ledger.RESOLUTION)):
                raise ValueError("Public first-entry preview differs from the ledger")
        if journal_day != day:
            warnings.append("firstEntryPreviewNotCurrent")
        if journal_day == through:
            expected = ledger.preview(journal, index)
            if visible != expected["cases"] or ("longTerm" in journal and journal["longTerm"] != expected["longTerm"]):
                raise ValueError("Public first-entry preview coverage differs from the ledger")
    else:
        warnings.append("firstEntryPreviewUnavailable")
    state = book.get("entryTimingComparison")
    pairs = timing.load(state, through, index)
    if old_book and old_book.get("entryTimingComparison"):
        old_through, old_index = ledger.read(old_book)
        old_pairs = timing.load(old_book["entryTimingComparison"], old_through, old_index)
        for key, old in old_pairs.items():
            if key not in pairs:
                raise ValueError("Fixed-ceiling comparison disappeared")
            for stamp, item in old["openings"].items():
                if item["status"] in timing.TERMINAL and pairs[key]["openings"].get(stamp) != item:
                    raise ValueError("Verified opening changed")
    public = feed.get("entryTimingComparison")
    health = feed.get("entryTimingHealth")
    if health is not None and (health.get("asOf") != feed["asOf"] or (state is not None and health.get("observationsAsOf") != state["asOf"])):
        raise ValueError("Entry comparison health date mismatch")
    if (public is not None and state is None) or (state is not None and public is None and health is not None):
        raise ValueError("Entry comparison preview/ledger presence mismatch")
    if state is None or public is None:
        warnings.append("entryTimingPreviewUnavailable")
    elif health is not None:
        if timing.preview(state) != public:
            raise ValueError("Entry comparison preview differs from the durable state")
    else:
        # Earlier publications predate the calendar detail fields.
        expected = timing.preview(state)
        if (public.get("asOf") != expected["asOf"] or public.get("total") != expected["total"] or
                [r.get("caseId") for r in public.get("recent", [])] != [r["caseId"] for r in expected["recent"]]):
            raise ValueError("Legacy entry comparison is not bound to the retained case")
        for a, b in zip(public["recent"], expected["recent"]):
            if (any(a.get(k) != b[k] for k in ("code", "ceilingWon", "signalDate", "waitThrough", "commonReviewOnOrAfter", "immediate")) or
                    a.get("waitForCeiling", {}).get("state") != b["waitForCeiling"]["state"]):
                raise ValueError("Legacy entry observation differs from the retained case")
    return {"through": through.isoformat() if through else None, "cases": len(index), "comparisonCases": len(pairs)}


def verify(feed, book, previous=None, old_book=None):
    warnings = []
    if (feed.get("schema") != 1 or feed.get("mode") != "dailyCollection" or feed.get("executionEnabled") is not False or
            datetime.fromisoformat(feed["observedAt"]).date().isoformat() != feed["asOf"] or
            datetime.fromisoformat(feed["observedAt"]).utcoffset() != timedelta(hours=9)):
        raise ValueError("Invalid daily review publication header")
    if previous and date.fromisoformat(previous["asOf"]) > date.fromisoformat(feed["asOf"]):
        raise ValueError("Daily publication moved backwards")
    if previous and previous["asOf"] == feed["asOf"] and previous.get("companies") != feed.get("companies"):
        raise ValueError("Same-session follow-up replaced primary company records")
    primary = verify_rows(feed, "primary")
    supplement = feed.get("scanFollowup")
    extra = {}
    if supplement is not None:
        if supplement.get("asOf") != feed["asOf"] or set(supplement.get("companies", {})) & set(feed["companies"]):
            raise ValueError("Follow-up replaces primary company records")
        extra = verify_rows(supplement, "follow-up")
    watches = verify_watch(feed, previous, warnings)
    verify_fundamentals(feed, previous)
    entries = verify_journal(feed, book, old_book, warnings)
    coverage = []
    for section in (feed, supplement or {}):
        h = section.get("reviewEvidenceHealth")
        if h is None:
            continue
        if h.get("schema") != 1 or h.get("executionEnabled") is not False or h.get("usedForValuation") is not False or h.get("asOf") != feed["asOf"]:
            raise ValueError("Invalid review evidence health header")
        full = h.get("fullApproved")
        counts = h.get("recordOutcomes") or {}
        if (not all(type(h.get(k)) is int and h[k] >= 0 for k in ("tracked", "monitored", "fullReviewRequested", "fullApproved")) or
                not 0 <= full <= min(h["monitored"], h["fullReviewRequested"]) or h["monitored"] > h["tracked"] or
                set(counts) != {"normalizedHistory", "valueRevision"} or any(not isinstance(v, dict) or
                    any(type(n) is not int or n < 0 for n in v.values()) or sum(v.values()) != full for v in counts.values())):
            raise ValueError("Review evidence health counts mismatch")
        if "holds" in h and h["holds"] != hold_summary(section["companies"]):
            raise ValueError("Review evidence hold counts mismatch")
        coverage.append(h)
        if h.get("status") == "incomplete":
            warnings.append("reviewEvidenceIncomplete")
        elif h.get("status") == "awaitingEvidence":
            warnings.append("reviewEvidenceAwaitingData")
    if not coverage:
        warnings.append("reviewEvidenceHealthNotPublishedYet")
    return {"schema": 1, "asOf": feed["asOf"], "executionEnabled": False, "integrity": "verified",
            "primary": primary, "followup": extra, "valuationWatch": watches, "firstEntry": entries,
            "holdCoverage": hold_summary(feed["companies"] | ((supplement or {}).get("companies") or {})),
            "evidenceHealth": coverage, "coverageWarnings": sorted(set(warnings))}


def read(path):
    return json.loads(path.read_bytes()) if path else None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--feed", type=Path, default=ROOT/"data/daily-valuation-review.json")
    p.add_argument("--ledger", type=Path, default=ROOT/"research/growth-first-entry-ledger.json")
    p.add_argument("--previous-feed", type=Path)
    p.add_argument("--previous-ledger", type=Path)
    args = p.parse_args()
    try:
        report = verify(read(args.feed), read(args.ledger), read(args.previous_feed), read(args.previous_ledger))
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
        print(json.dumps({"executionEnabled": False, "integrity": "invalid", "reason": str(exc)}, ensure_ascii=True))
        raise SystemExit(1) from None
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()
