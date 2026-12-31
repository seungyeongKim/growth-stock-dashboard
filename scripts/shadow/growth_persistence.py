"""Prioritize checking growth hypotheses. Separate reported growth from price authorization."""
from collections import Counter
from datetime import date
import re

import growth_auto_review as review
import growth_momentum as momentum

NO_DATA = "notComparable"
CRITICAL = "recentReversal"
JOINT = "repeatCashConfirmed"
MAX_SIGNAL_AGE_DAYS = 45


def matched_cash(audit, facts):
    """Rebuild from both originals, not from a rounded headline or a sector substitute."""
    trend = review.cash_trend(audit)
    published = audit.get("cashTrend") or {}
    if not trend or not all(published.get(k) == v for k, v in trend.items()):
        return None
    alignment = published.get("growthAlignment") or {}
    if (alignment.get("usedForValuation") is not False or
            any(src.get(k) != facts[k] for src in (alignment, trend) for k in ("scope","periodEnd"))):
        return None
    residual = []
    for period in ("prior","recent"):
        x = trend["periods"][period]
        receipt = facts["receipts"][period]
        if (x["receipt"] != receipt or alignment.get(period+"Receipt") != receipt or
                not re.fullmatch("[0-9a-f]{64}", x["documentSha256"]) or
                not set(("cfoWon", *review.CASH_OUTFLOWS)).issubset(facts["directPriorMatchedFields"]) or
                any(type(facts["periods"][period].get(k)) is not int or
                    x[k]!=facts["periods"][period][k] for k in ("cfoWon",*review.CASH_OUTFLOWS)) or
                any(alignment.get(period+k[0].upper()+k[1:]) != facts["periods"][period][k] for k in momentum.FIELDS)):
            return None
        residual.append(x["cashAfterInvestmentAndFinancingLeaseWon"])
    return residual


def positive_growth(part):
    now, old = part["current"], part["prior"]
    return now["salesWon"] > old["salesWon"] and now["operatingWon"] > old["operatingWon"] > 0


def wider(part):
    now, old = part["current"], part["prior"]
    return now["operatingWon"]*old["salesWon"] > old["operatingWon"]*now["salesWon"]


def read_signal(row, day):
    facts = row["accountingFacts"]
    m = row["thesisReview"]["quarterMomentum"]
    period = date.fromisoformat(facts["periodEnd"])
    if (facts.get("basis") != "reportedDartStatementRows" or facts.get("observedOn") != day.isoformat()
            or facts.get("usedForValuation") is not False or facts.get("scope") not in {"CFS","OFS"}
            or m.get("basis") != "reconciledReportedQuarterAndCumulativeApi" or m.get("schema") != 1
            or m.get("usedForValuation") is not False or period.strftime("%m-%d") not in ("06-30","09-30")
            or not all(m.get(k) == facts[k] for k in ("scope","periodEnd"))
            or not set(momentum.FIELDS).issubset(facts["directPriorMatchedFields"])):
        return None
    recent, prior = (facts["receipts"][k] for k in ("recent","prior"))
    if not (m["recentReceipt"] == recent and m["priorReceipt"] == prior and prior < recent
            and period <= momentum.receipt_day(recent) < day
            and period.replace(year=period.year-1) <= momentum.receipt_day(prior) < period):
        return None
    current, old, direct = [facts["periods"][k] for k in ("recent","prior","directPrior")]
    if not all(momentum.valid_period(x) for x in (current,old,direct)) or any(old[k]!=direct[k] for k in momentum.FIELDS):
        return None
    q = m["latestQuarter"]
    check = momentum.compare_interim(q["current"],q["prior"],current,old)
    if not check or any(m.get(k)!=val for k,val in check.items()):
        return None
    return classify(row, facts, m)


def classify(row, facts, m, *, original_cash=None):
    q = m["latestQuarter"]
    recent, prior = m["recentReceipt"], m["priorReceipt"]
    current, old = (facts["periods"][k] for k in ("recent","prior"))
    early = m["earlierYearToDateExcludingQuarter"]
    # The earlier comparison excludes the latest quarter. YTD alone can mask a reversal.
    both = positive_growth(early) and positive_growth(q)
    margins = wider(early) and wider(q)
    if q["prior"]["operatingWon"] > 0 > q["current"]["operatingWon"]:
        state = CRITICAL
    elif not positive_growth(q):
        state = "turnaround" if q["prior"]["operatingWon"]<=0<q["current"]["operatingWon"] else "recentBreak"
    elif not positive_growth(early):
        state = "recentOnly"
    elif not margins:
        state = "marginCheck"
    else:
        state = "cashPending"
    audit = (row.get("discovery") or {}).get("automaticReview") or {}
    try:
        cash = matched_cash(audit, facts)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        cash = None
    if original_cash is not None:
        # A statement-only supplement cannot attest to event coverage or release a hold.
        cash = [original_cash["periods"][p]["cashAfterInvestmentAndFinancingLeaseWon"] for p in ("prior","recent")]
    if state == "cashPending" and cash is not None:
        a,b = cash
        if b <= 0:
            state = "cashDeficit"
        elif b <= a or b * old["salesWon"] <= a * current["salesWon"]:
            state = "cashLag"
        elif original_cash is None and row["discovery"].get("sourceEvidenceReady") is True and (
                audit.get("checks") or {}).get("events") is True:
            state = JOINT
        else:
            state = "documentPending"
    return {"state":state, "periodEnd":facts["periodEnd"],"scope":facts["scope"],
            "recentReceipt":recent,"priorReceipt":prior,"twoWindows":both,
            "marginExpandedTwice":margins,"ytdProfitUp":positive_growth(m["yearToDate"]),
            "priorCashWon":cash[0] if cash else None, "recentCashWon":cash[1] if cash else None,
            "slowdown":both and m["operatingGrowthDirection"]=="lower"}


def review_row(row, day):
    try:
        if not isinstance(row, dict) or not isinstance(row.get("accountingFacts"),dict):
            return {"state":NO_DATA}
        sig = read_signal(row, day)
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, ArithmeticError):
        sig = None
    return sig or {"state":NO_DATA}


def candidates(feed):
    """Include a supplemental packet only from the same trading day. Original rows win."""
    if (feed.get("mode")!="dailyCollection" or feed.get("executionEnabled") is not False
            or not isinstance(feed.get("companies"),dict)):
        return {}
    main = feed["companies"]
    late = feed.get("scanFollowup") or {}
    extra = late.get("companies")
    if (late.get("asOf") == feed.get("asOf") and late.get("executionEnabled") is False and
            isinstance(extra,dict) and len(extra)<=8 and not main.keys() & extra.keys()):
        return main | extra
    return main


def report(feed, book=None, **options):
    day = date.fromisoformat(feed["asOf"])
    rows = candidates(feed)
    if not rows:
        return None
    # Keep the report independent of a prior run of the queue or price model.
    items = {code:review_row(row,day) for code,row in rows.items()}
    proof = {"schema":1,"asOf":feed["asOf"],"observedAt":feed["observedAt"],
            "followupAt":(feed.get("scanFollowup")or{}).get("scanAt"),"items":items,
            "usedForValuation":False,"executionEnabled":False}
    if book is not None and book.get("usedForValuation") is False and book.get("executionEnabled") is False:
        import growth_interim_originals
        growth_interim_originals.supplement(book,feed,proof,**options)
    proof["summary"]=dict(Counter(x["state"] for x in items.values()))
    return proof


def priority(signal):
    # Only a tie-break between otherwise equally due routine research cases.
    return {CRITICAL:0, JOINT:1}.get((signal or {}).get("state"),2)
