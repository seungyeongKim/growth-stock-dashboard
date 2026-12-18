"""Compare observed same-quarter and earlier-period growth, without projecting future results."""

from decimal import Decimal
from datetime import date
import re


FIELDS = ("salesWon", "operatingWon")
RECEIPT = re.compile(r"[0-9]{14}")


def valid_period(row):
    return isinstance(row, dict) and all(type(row.get(k)) is int and abs(row[k]) < 2**53 for k in FIELDS) and row["salesWon"] > 0


def receipt_day(receipt):
    if not isinstance(receipt, str) or not RECEIPT.fullmatch(receipt):
        return None
    try:
        return date(int(receipt[:4]), int(receipt[4:6]), int(receipt[6:8]))
    except ValueError:
        return None


def pct(now, old):
    return float(round((Decimal(now) / Decimal(old) - 1) * 100, 2)) if old > 0 else None


def compare_period(current, prior):
    if not valid_period(current) or not valid_period(prior):
        return None
    sales, old_sales = current["salesWon"], prior["salesWon"]
    op, old_op = current["operatingWon"], prior["operatingWon"]
    margin = Decimal(op) / sales * 100
    old_margin = Decimal(old_op) / old_sales * 100
    if old_op <= 0 < op:
        state = "turnedProfitable"
    elif old_op > 0 >= op:
        state = "lostProfitability"
    elif old_op <= 0 and op <= 0:
        state = "nonPositiveImproved" if op > old_op else "nonPositiveWorsened" if op < old_op else "nonPositiveUnchanged"
    else:
        state = "profitIncreased" if op > old_op else "profitDecreased" if op < old_op else "profitUnchanged"
    return {"current": {k: current[k] for k in FIELDS}, "prior": {k: prior[k] for k in FIELDS},
            "salesGrowthPct": pct(sales, old_sales), "operatingProfitGrowthPct": pct(op, old_op),
            "operatingMarginPct": float(round(margin, 2)), "operatingMarginChangePp": float(round(margin-old_margin, 2)),
            "operatingState": state}


def direction(latest, base):
    if latest is None or base is None:
        return "notComparable"
    return "higher" if latest > base else "lower" if latest < base else "equalAtDisplayPrecision"


def compare_interim(current, prior, current_ytd, prior_ytd):
    """Earlier part excludes the latest quarter, and both use exactly the same YoY periods."""
    if not all(valid_period(v) for v in (current, prior, current_ytd, prior_ytd)):
        return None
    early = [{k: whole[k]-quarter[k] for k in FIELDS} for whole, quarter in ((current_ytd, current), (prior_ytd, prior))]
    latest, earlier, ytd = compare_period(current, prior), compare_period(*early), compare_period(current_ytd, prior_ytd)
    if not earlier:
        return None
    return {"latestQuarter": latest, "earlierYearToDateExcludingQuarter": earlier, "yearToDate": ytd,
            "salesGrowthDirection": direction(latest["salesGrowthPct"], earlier["salesGrowthPct"]),
            "operatingGrowthDirection": direction(latest["operatingProfitGrowthPct"], earlier["operatingProfitGrowthPct"]),
            "marginChangeDirection": direction(latest["operatingMarginChangePp"], earlier["operatingMarginChangePp"])}


def reported_momentum(facts, when):
    q = facts.get("quarterComparison") or {}
    if (q.get("basis") != "sameQuarterDirectAndComparativeApi" or facts.get("hasInterim") is not True or
            not isinstance(facts.get("eventFlags"), list) or
            facts.get("scope") not in {"CFS", "OFS"} or q.get("form") not in {"11012", "11014"} or
            q.get("scope") != facts.get("scope") or q.get("periodEnd") != facts.get("periodEnd") or
            q.get("recentReceipt") != facts.get("recentReceipt") or q.get("priorReceipt") != facts.get("priorPeriodReceipt") or
            not all(isinstance(q.get(k), str) and RECEIPT.fullmatch(q[k]) and q[k][:8] < when.strftime("%Y%m%d") for k in ("recentReceipt", "priorReceipt")) or
            q["priorReceipt"] >= q["recentReceipt"]):
        return None
    try:
        end = date.fromisoformat(q["periodEnd"])
        prior_end = end.replace(year=end.year-1)
    except (TypeError, ValueError):
        return None
    if ((end.month, end.day) != ((9, 30) if q["form"] == "11014" else (6, 30)) or
            not all(receipt_day(q[k]) and receipt_day(q[k]) >= bound for k, bound in (("recentReceipt", end), ("priorReceipt", prior_end)))):
        return None
    recent, prior, direct = (facts.get(k) or {} for k in ("recent", "prior", "directPrior"))
    if not all(valid_period(v) for v in (recent, prior, direct)) or any(prior[k] != direct[k] for k in FIELDS):
        return None
    momentum = compare_interim(q.get("current"), q.get("prior"), recent, prior)
    if not momentum:
        return None
    return {"schema": 1, "basis": "reconciledReportedQuarterAndCumulativeApi", "usedForValuation": False,
            "scope": q["scope"], "periodEnd": q["periodEnd"], "recentReceipt": q["recentReceipt"], "priorReceipt": q["priorReceipt"]} | momentum


def snapshot_quarter(row, scan, snapshot_as_of, scan_as_of):
    """Use only a stored quarter and its matching direct prior report and current scan receipt."""
    if row.get("status") != "ok" or row.get("code") != scan.get("code"):
        return None
    recent, prior = row.get("latestInterim") or {}, row.get("priorInterim") or {}
    comparison = recent.get("priorComparable") or {}
    form = recent.get("reportCode")
    if (form not in {"11012", "11014"} or form != prior.get("reportCode") or recent.get("fsDiv") not in {"CFS", "OFS"} or
            recent.get("fsDiv") != prior.get("fsDiv") or recent.get("fsDiv") != scan.get("scope") or
            type(recent.get("year")) is not int or recent["year"]-1 != prior.get("year") or
            not all(isinstance(v.get("receipt"), str) and RECEIPT.fullmatch(v["receipt"]) and
                    v["receipt"][:8] < snapshot_as_of.replace("-", "") for v in (recent, prior)) or
            recent["receipt"] != scan.get("recentReceipt") or prior["receipt"] >= recent["receipt"] or
            date.fromisoformat(snapshot_as_of) > date.fromisoformat(scan_as_of)):
        return None
    month, day = (9, 30) if form == "11014" else (6, 30)
    receipts = (receipt_day(recent["receipt"]), receipt_day(prior["receipt"]))
    if not all(receipts) or not all(date(v["year"], month, day) <= filed < date.fromisoformat(snapshot_as_of)
                                    for v, filed in zip((recent, prior), receipts, strict=True)):
        return None
    def amounts(v):
        return {"salesWon": v.get("revenue"), "operatingWon": v.get("operatingProfit")}
    current, old, direct = amounts(recent), amounts(comparison), amounts(prior)
    if not all(valid_period(v) for v in (current, old, direct)) or old != direct:
        return None
    quarter = compare_period(current, old)
    # The stored snapshot does not contain both YTD sales/profit amounts. Compare the
    # separately reported rates, never reconstruct an earlier period from rounded percentages.
    rates = {"salesGrowthPct": scan.get("recentGrowth"), "operatingProfitGrowthPct": scan.get("recentOperatingGrowth")}
    for k, v in rates.items():
        if type(v) not in (int, float) or not -1e9 < v < 1e9:
            rates[k] = None
    return {"schema": 1, "basis": "archivedQuarterAndScanCumulativeRates", "usedForValuation": False,
            "scope": scan["scope"], "periodEnd": f'{recent["year"]}-{"09-30" if form == "11014" else "06-30"}',
            "recentReceipt": recent["receipt"], "priorReceipt": prior["receipt"], "snapshotAsOf": snapshot_as_of,
            "scanAsOf": scan_as_of, "latestQuarter": quarter, "reportedYtdRates": rates,
            "quarterVsYtdSalesGrowth": direction(quarter["salesGrowthPct"], rates["salesGrowthPct"]),
            "quarterVsYtdOperatingGrowth": direction(quarter["operatingProfitGrowthPct"], rates["operatingProfitGrowthPct"])}
