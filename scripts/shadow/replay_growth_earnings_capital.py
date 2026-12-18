"""Reinterpret already-captured DART sections; never fetch, approve a price, or infer missing evidence."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

import growth_earnings_capital_interpretation as analysis


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "research/growth-dart-earnings-capital-crosscheck-2026-12-15.json"
OUTSIDE = ROOT / "research/growth-filing-evidence-outside-sample-2026-12-16.json"


def source_ok(ref, receipt, cutoff):
    if not isinstance(ref, dict) or not isinstance(receipt, str) or not re.fullmatch(r"\d{14}", receipt) or receipt[:8] >= cutoff.replace("-", ""):
        return False
    url = urlsplit(ref.get("source") or "")
    digest = ref.get("sectionSha256") or ref.get("sha256")
    return (ref.get("receipt") == receipt and isinstance(digest, str) and bool(re.fullmatch(r"[a-f0-9]{64}", digest)) and
            url.scheme == "https" and url.netloc == "dart.fss.or.kr" and url.path == "/report/viewer.do" and
            parse_qs(url.query).get("rcpNo") == [receipt])


def amount(ref, receipt, cutoff, *, shares=False):
    if (not source_ok(ref, receipt, cutoff) or not analysis.count(ref.get("table"), 1) or not analysis.count(ref.get("row"), 1) or
            ref.get("scale") not in ({1} if shares else analysis.SCALES.values())):
        return None
    printed = analysis.number(ref.get("printed"))
    value = ref.get("value")
    if printed is None or type(value) is not int or printed * ref["scale"] != value or abs(value) >= 2**53 or (shares and value < 0):
        return None
    return value


def daily_basis(row, receipt, scope, end):
    audit = (row.get("discovery") or {}).get("automaticReview") or {}
    gaps, doc = audit.get("comparisonGaps") or {}, (audit.get("receiptBasis") or {}).get("recent") or {}
    if gaps.get("scope") != scope or gaps.get("periodEnd") != end or doc.get("receipt") != receipt:
        return None, None
    share = gaps.get("shareBasis") or {}
    listed = share.get("verifiedListed") if share.get("receipt") == receipt else None
    pretax = ((doc.get("cashRows") or {}).get("pretaxWon") or {}).get("won") if (doc.get("cashMatch") or {}).get("pretaxWon") is True else None
    return listed, pretax


def archived_earnings(row, cutoff, pretax):
    receipt = row["receipt"]
    data = row.get("earnings") or {}
    statement = amount(data.get("reportedPretaxYearToDate"), receipt, cutoff)
    if statement is not None:
        # Do not present a ratio if two separately captured pretax amounts disagree.
        pretax = statement if pretax is None or pretax == statement else None
    candidates = []
    for row_check in data.get("candidates", []):
        if row_check.get("normalizedOwnerEarningsAdjustmentWon") is not None:
            continue
        current = row_check.get("yearToDate")
        duration = "yearToDate"
        if not current and row_check.get("durationNotExplicitlyLabeled") is True:
            current, duration = row_check.get("reportedCurrentColumn"), "unverified"
        value = amount(current, receipt, cutoff)
        if value is None or not isinstance(row_check.get("caption"), str):
            continue
        candidates.append({"caption": row_check["caption"], "printedWon": value, "duration": duration,
                           "tableIdentity": f'{current["sectionSha256"]}:{current["table"]}', "sourceEvidence": current})
    return analysis.earnings_summary(candidates, pretax)


def archived_capital(row, end, cutoff, listed, listed_as_of):
    data, receipt, parent = row.get("capital") or {}, row["receipt"], analysis.name(row["name"])
    result = {}
    bridge = data.get("shareBridge") or {}
    if set(bridge) == {"opening", "converted", "optionsExercised", "closing"}:
        vals = [amount(bridge[k], receipt, cutoff, shares=True) for k in ("opening", "converted", "optionsExercised", "closing")]
        locations = {(v.get("sectionSha256"), v.get("table")) for v in bridge.values()}
        ordered = [bridge[k].get("row") for k in ("opening", "converted", "optionsExercised", "closing")]
        common = amount(data.get("quarterEndCommonShares"), receipt, cutoff, shares=True)
        converted = amount(data.get("commonSharesAlreadyIssued"), receipt, cutoff, shares=True)
        if (all(v is not None for v in vals) and common is not None and converted == vals[1] and len(locations) == 1 and
                ordered == list(range(ordered[0], ordered[0]+4)) and analysis.name(data.get("issuer")) == parent and
                end[:4] + "-01-01" <= (data.get("convertedOn") or "") <= end):
            if interpreted := analysis.share_bridge(*vals, common, listed):
                result["shareBridge"] = interpreted | {"periodEnd": end, "listedAsOf": listed_as_of if listed else None,
                                                       "sourceEvidence": bridge, "independentCommonBasis": data["quarterEndCommonShares"]}
    instruments = []
    for t in data.get("groupNoteInstruments", []):
        issuer = analysis.name(t.get("issuer"))
        if issuer and source_ok(t, receipt, cutoff):
            instruments.append({"issuer": issuer, "issuerRelation": "parent" if issuer == parent else "otherIssuer",
                                "reportedIssueFaceWon": t.get("originalFaceWon"), "reportedIssuePriceWon": t.get("reportedPriceWon"),
                                "reportedIssueShares": t.get("reportedConvertibleShares"), "receipt": receipt,
                                "source": t["source"], "sectionSha256": t["sectionSha256"], "includedInParentShareBasis": False})
    if exposure := analysis.instrument_exposure(instruments):
        result["instruments"] = exposure
    p, s = (data.get(k) for k in ("parentQuarterEndOptions", "subsidiaryQuarterEndOptions"))
    pval, sval = amount(p, receipt, cutoff, shares=True), amount(s, receipt, cutoff, shares=True)
    if (pval is not None and sval is not None and data.get("optionSettlementUnverified") is True and
            all(p.get(k) == s.get(k) for k in ("sectionSha256", "table", "row"))):
        result["options"] = {"state": "reportedPeriodEndOptions", "parentOptions": pval, "otherIssuerOptions": sval,
                             "settlementAndCurrentBalanceVerified": False, "usedForValuation": False,
                             "sourceEvidence": [p, s]}
    if (data.get("finding") == "issuerStatesNoDilutiveSecuritiesForReportedPeriod" and data.get("laterEventsVerified") is False and
            source_ok(data, receipt, cutoff)):
        result["periodStatement"] = {"state": "issuerReportsNoDilutiveSecuritiesForPeriod", "currentDilutionVerified": False,
                                     "usedForValuation": False, "sourceEvidence": data}
    # A subsidiary's reported acquisition of its own bonds is not parent equity and is not proof of cancellation.
    buybacks = []
    for item in data.get("subsidiaryBonds", []):
        q, n = item.get("quarterEnd") or {}, item.get("laterNotice") or {}
        issuer = analysis.name(q.get("issuer"))
        amounts = [q.get("outstandingFaceWon"), n.get("coveredFaceWon"), n.get("remainingFaceWon")]
        if (issuer and issuer != parent and source_ok(q, q.get("receipt"), cutoff) and source_ok(n, n.get("receipt"), cutoff) and
                all(analysis.count(v) for v in amounts) and amounts[0] == amounts[1] + amounts[2] and amounts[1] > 0 and
                analysis.count(q.get("series"), 1) and q["series"] == n.get("series") and
                q.get("issueDate", "").replace(".", "-") == n.get("issueDate") and
                analysis.count(q.get("reportedPriceWon"), 1) and q["reportedPriceWon"] == n.get("conversionPriceWon") and
                end < (n.get("acquisitionDate") or "") < cutoff and n.get("cancellationPlannedNotIndependentlyVerified") is True):
            buybacks.append({"issuer": issuer, "series": q["series"], "reportedRemainingFaceWon": amounts[2],
                             "state": "subsidiaryReportedAcquisition", "parentShareTreatment": "excludeOtherIssuer",
                             "cancellationVerified": False, "sourceEvidence": [q, n]})
    if buybacks:
        result["subsidiaryBuybacks"] = buybacks
    return result or None


def replay(section_archive, outside, daily):
    if (any(d.get("executionEnabled") is not False for d in (section_archive, outside, daily)) or
            any(d.get("usedForValuation") is not False for d in (section_archive, outside)) or
            section_archive.get("mode") != "readOnlyDartEarningsAndCapitalTrace" or
            outside.get("mode") != "readOnlyOutsideSampleFilingEvidence" or daily.get("schema") != 1 or daily.get("mode") != "dailyCollection"):
        raise ValueError("Read-only source records are required")
    cutoff, end = daily["asOf"], section_archive["periodEnd"]
    if (date.fromisoformat(section_archive["asOf"]) > date.fromisoformat(cutoff) or
            datetime.fromisoformat(outside["checkedAt"]).date() > date.fromisoformat(cutoff)):
        raise ValueError("Source archive postdates the review")
    result = {}
    for code, row in section_archive["companies"].items():
        listed, pretax = daily_basis(daily["companies"].get(code, {}), row["receipt"], row["scope"], end)
        earnings = archived_earnings(row, cutoff, pretax)
        capital = archived_capital(row, end, cutoff, listed, cutoff)
        if earnings or capital:
            result[code] = {"name": row["name"], "scope": row["scope"], "sourceReceipt": row["receipt"], "archivedReviewStatus": row["valuationStatusUnchanged"],
                            "earnings": earnings, "dilution": capital}
    for code, row in outside["companies"].items():
        if not source_ok(row, row.get("receipt"), cutoff):
            continue
        terms = [t | {"receipt": row["receipt"], "source": row["source"], "sectionSha256": row["sha256"]} for t in row.get("terms", []) if
                 t.get("periodEnd") == end and analysis.name(t.get("issuer")) == analysis.name(row["name"]) and t.get("issuerRelation") == "parent"]
        if exposure := analysis.instrument_exposure(terms):
            result.setdefault(code, {"name": row["name"], "sourceReceipt": row["receipt"],
                                    "archivedReviewStatus": "notReassessed", "earnings": None, "dilution": {}})
            if result[code]["dilution"] is None:
                result[code]["dilution"] = {}
            result[code]["dilution"]["periodEndInstruments"] = exposure
    return {"schema": 1, "mode": "archivedEarningsCapitalInterpretationOnly", "asOf": cutoff, "periodEnd": end,
            "executionEnabled": False, "changesValuation": False,
            "earningsCompanyCount": sum(bool(row["earnings"]) for row in result.values()),
            "dilutionCompanyCount": sum(bool(row["dilution"]) for row in result.values()), "companies": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data/daily-valuation-review.json")
    args = parser.parse_args()
    print(json.dumps(replay(*(json.loads(p.read_bytes()) for p in (ARCHIVE, OUTSIDE, args.input))), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
