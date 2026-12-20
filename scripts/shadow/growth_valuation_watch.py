"""Keep priced research candidates under review independently of the current shortlist."""

from collections import Counter
from datetime import date, timedelta
import json
import re

import growth_first_entry as entry
import growth_filing_notes as notes
import growth_review_prices as prices
import growth_value_scenarios as value_scenarios
import growth_normalized_history as normalized_history
import growth_value_revision as value_revision


SCHEMA = 1
LIGHT_LIMIT = 24
DEEP_LIMIT = 2
DEEP_AGE = 7
BUSINESS_ORIGINAL_LIMIT = 2
NOTICE_DAYS = 31
NOTICE_PAGES = 3
BUSINESS = re.compile(r"단일판매|공급계약|수주|영업실적|잠정실적|생산중단|생산재개|신규시설투자|"
                      r"투자판단관련주요경영사항|기술이전|라이선스|영업정지|공급중단|품목허가|임상시험|"
                      r"매출액또는손익구조|판매계약|계약해지|재해발생")
PRICE_FIELDS = ("reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon", "valuationBaseWon",
                "dilutedShares", "assumptions", "sources")


def day(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def identity(code, row):
    return isinstance(code, str) and entry.CODE.fullmatch(code) and isinstance(row, dict) and isinstance(row.get("name"), str) and row["name"].strip()


def seed(code, name, session, row):
    historic = {k: row[k] for k in PRICE_FIELDS if k in row} | {"asOf": session}
    return {"code": code, "name": name, "registeredOn": session, "lastApproved": historic,
            "lastDetailedAttempt": None, "lastMonitoredOn": None, "noticeThrough": None,
            "lastFullReviewOn": None, "pendingNotices": {}, "state": "initialVerificationRequired"}


def load(previous, archive=None):
    previous = previous or {}
    old = previous.get("valuationWatch")
    records = {}
    if old is not None:
        if (not isinstance(old, dict) or old.get("schema") != SCHEMA or old.get("executionEnabled") is not False or
                not isinstance(old.get("records"), dict) or (previous.get("asOf") and old.get("asOf") != previous["asOf"])):
            raise ValueError("Cannot preserve the existing valuation watch ledger")
        for c, r in old["records"].items():
            if not identity(c, r) or r.get("code") != c or not day(r.get("registeredOn")) or not isinstance(r.get("pendingNotices"), dict):
                raise ValueError("Invalid tracked valuation record")
            records[c] = r | {"pendingNotices": {k: v.copy() for k, v in r["pendingNotices"].items()}}
    if previous.get("executionEnabled") is False and previous.get("mode") == "dailyCollection":
        session = previous["asOf"]
        dated = previous.get("companies", {}) | (previous.get("scanFollowup") or {}).get("companies", {})
        for code, row in dated.items():
            if (code not in records and identity(code, row) and row.get("status") == "calculated" and
                    entry.positive(row.get("reviewCeilingWon"))):
                records[code] = seed(code, row["name"], session, row)
    # Recover known signals from the durable journal even if they disappeared from the last public shortlist.
    for case in sorted((archive or {}).values(), key=lambda r: r["signalDate"], reverse=True):
        code = case["code"]
        if code not in records and identity(code, case) and entry.positive(case["reviewBasis"].get("reviewCeilingWon")):
            records[code] = seed(code, case["name"], case["signalDate"], case["reviewBasis"])
    return records


def light_codes(records, standard_codes):
    outside = sorted(records.keys() - set(standard_codes),
                     key=lambda c: (records[c].get("lastMonitoredOn") or "", c))
    return (set(records) & set(standard_codes)) | set(outside[:LIGHT_LIMIT])


def kind(title, filings):
    title = re.sub(r"\s+", "", title)
    if filings.PERIODIC.search(title):
        return "report"
    if filings.CONTINUITY_EVENTS.search(title):
        return "capitalOrScope"
    if BUSINESS.search(title):
        return "business"
    return None


def notice_index(record, corp, session, filings, scan, key):
    end = day(session) - timedelta(days=1)
    covered = day(record.get("noticeThrough"))
    if covered and covered > end:
        return None
    begin = covered + timedelta(days=1) if covered else day(record["registeredOn"])
    if not re.fullmatch(r"\d{8}", corp or ""):
        return None
    if begin > end:
        return {"through": end.isoformat(), "notices": {}}
    stop = min(end, begin + timedelta(days=NOTICE_DAYS-1))
    notices, seen, expected = {}, set(), None
    for i in range(1, NOTICE_PAGES+1):
        params = {"crtfc_key": key, "corp_code": corp, "bgn_de": begin.strftime("%Y%m%d"),
                  "end_de": stop.strftime("%Y%m%d"), "page_count": 100, "page_no": i, "last_reprt_at": "N"}
        try:
            page = json.loads(scan.fetch(f"{scan.DART}/list.json", params, attempts=1, timeout=6))
            if i == 1 and page.get("status") == "013":
                return {"through": stop.isoformat(), "notices": {}}
            count, pages = page["total_count"], page["total_page"]
            if i == 1:
                expected = count, pages
            if (page["status"] != "000" or page["page_no"] != i or type(count) is not int or count < 1 or
                    type(pages) is not int or pages != (count+99)//100 or pages > NOTICE_PAGES or
                    expected != (count, pages) or not isinstance(page["list"], list)):
                return None
            for row in page["list"]:
                receipt, filed, title = (row[k] for k in ("rcept_no", "rcept_dt", "report_nm"))
                if (row["corp_code"] != corp or not prices.RECEIPT.fullmatch(receipt) or
                        receipt[:8] != filed or not params["bgn_de"] <= filed <= params["end_de"] or
                        receipt in seen or not isinstance(title, str) or not title.strip()):
                    return None
                seen.add(receipt)
                if label := kind(title, filings):
                    notices[receipt] = {"receipt": receipt, "title": title[:160], "kind": label}
            if len(seen) != min(count, i*100):
                return None
            if i == pages:
                return {"through": stop.isoformat(), "notices": notices}
        except (KeyError, OSError, TypeError, ValueError, RuntimeError):
            return None
    return None


def metrics(row):
    m = (row or {}).get("metrics") or {}
    if (m.get("scope") not in {"CFS", "OFS"} or
            not all(prices.RECEIPT.fullmatch(m.get(k) or "") for k in ("annualReceipt", "recentReceipt")) or
            not all(isinstance(m.get(k), (int, float)) and type(m.get(k)) is not bool and
                    abs(m[k]) < 2**53 and int(m[k]) == m[k] for k in ("sales", "op"))):
        return None
    return {k: m.get(k) for k in ("scope", "annualReceipt", "recentReceipt", "sales", "op",
                                  "net", "recentGrowth", "operatingMargin")}


def monitor(record, row, quote, notice, session, tracks):
    record["lastMonitoredOn"] = session
    record["currentCloseWon"] = quote.get("priceWon") if entry.positive(quote.get("priceWon")) else None
    record["currentShareCount"] = quote.get("listedSharesAtClose") if entry.positive(quote.get("listedSharesAtClose")) else None
    record["currentFinancials"] = metrics(row)
    record["financialStatus"] = (row or {}).get("financialStatus")
    record["currentTrack"] = (row or {}).get("track")
    clear_current(record)
    if notice is not None:
        record["noticeThrough"] = notice["through"]
        record["pendingNotices"].update(notice["notices"])
    reasons = []
    if record["currentCloseWon"] is None or record["currentShareCount"] is None:
        reasons.append("quoteUnverified")
    if record["currentFinancials"] is None:
        reasons.append("financialsUnverified")
    elif record["financialStatus"] != "financialPass" or record["currentTrack"] not in tracks or row.get("excluded"):
        reasons.append("growthScreenChanged")
    if notice is None or record.get("noticeThrough") != (day(session)-timedelta(days=1)).isoformat():
        reasons.append("noticeCoverageIncomplete")
    if record["pendingNotices"]:
        reasons.append("newMaterialFilings")
    old = record.get("lastApproved") or {}
    if not old.get("financialBasis"):
        reasons.append("initialVerificationRequired")
    elif record["currentFinancials"] != old["financialBasis"]:
        reasons.append("financialBasisChanged")
    if record["currentShareCount"] is not None and record["currentShareCount"] != old.get("issuedShares"):
        reasons.append("shareBasisChanged")
    approved = day(record.get("lastFullReviewOn"))
    if approved is None or (day(session) - approved).days >= DEEP_AGE:
        reasons.append("periodicRefreshDue")
    # Once invalidated by a detailed review, unchanged basic fields alone cannot restore approval.
    if record.get("detailedReviewRequired"):
        reasons.append("previousReviewUnresolved")
    record["reasons"] = reasons
    record["state"] = "recheckRequired" if reasons else "unchangedBasis"
    if not reasons:
        set_current(record)
    return record


def set_current(record):
    record.pop("currentValuationScenarios", None)
    historical = record.get("lastApproved") or {}
    limit = historical.get("reviewCeilingWon")
    if not entry.positive(limit) or not entry.positive(record.get("currentCloseWon")):
        return
    record["currentReviewCeilingWon"] = limit
    if entry.positive(historical.get("improvementScenarioWon")):
        record["currentImprovementScenarioWon"] = historical["improvementScenarioWon"]
    record["pricePosition"] = "withinCeiling" if record["currentCloseWon"] <= limit else "aboveCeiling"
    if scenarios := value_scenarios.build(historical | {"status": "calculated", "executionEligible": False,
                               "closeWon": record["currentCloseWon"], "scenarioBranches": historical.get("priceScenarioBranches")},
                               as_of=record.get("lastMonitoredOn")):
        record["currentValuationScenarios"] = scenarios


def clear_current(record):
    for key in ("currentReviewCeilingWon", "pricePosition", "currentImprovementScenarioWon", "currentValuationScenarios"):
        record.pop(key, None)


def detailed_codes(records, monitored, standard):
    eligible = [c for c in monitored - set(standard) if records[c].get("reasons") and
                records[c].get("currentFinancials") and records[c].get("currentCloseWon") and
                records[c].get("currentShareCount") and
                "growthScreenChanged" not in records[c]["reasons"]]
    return sorted(eligible, key=lambda c: (records[c].get("lastDetailedAttempt") or "",
                                          "newMaterialFilings" not in records[c]["reasons"], c))[:DEEP_LIMIT]


def business_pending(record, session):
    return [n for n in record["pendingNotices"].values() if n["kind"] == "business" and
            not n.get("documentSha256") and n.get("lastOriginalAttempt") != session] if record.get("currentFinancials") else []


def business_codes(records, candidates, session):
    priority = {c: min((n.get("lastOriginalAttempt") or "", n["receipt"]) for n in events)
                for c in set(candidates) & records.keys() if (events := business_pending(records[c], session))}
    return sorted(priority, key=lambda c: (priority[c], c))[:BUSINESS_ORIGINAL_LIMIT]


def capture_business_notice(record, session, fetch):
    pending = business_pending(record, session)
    if not pending:
        return
    event = min(pending, key=lambda n: (n.get("lastOriginalAttempt") or "", n["receipt"]))
    receipt = event["receipt"]
    event["lastOriginalAttempt"] = session
    try:
        captured = notes.inspect_item({receipt: fetch(receipt)}, receipt, record["currentFinancials"]["scope"])
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        event["originalStatus"] = "unavailable"
        return
    event.update(originalStatus="capturedForInterpretation", documentSha256=captured["documentSha256"])


def clear_notices(record, facts, review, result):
    end = day((facts or {}).get("periodEnd"))
    if end is None:
        return
    bound_receipts = {facts.get(k) for k in prices.BINDING if k.endswith("Receipt")}
    reviewed_events = set((review or {}).get("checkedEventReceipts") or [])
    for receipt, n in list(record["pendingNotices"].items()):
        filed = date(int(receipt[:4]), int(receipt[4:6]), int(receipt[6:8]))
        if n["kind"] == "report":
            cleared = receipt in bound_receipts or (not n["title"].startswith("[") and filed <= end)
        elif n["kind"] == "capitalOrScope":
            cleared = receipt in reviewed_events or filed <= end
        else:
            current_thesis = result.get("thesisReview") or {}
            cleared = (current_thesis.get("evidenceStatus") == "observed" and
                       receipt in (current_thesis.get("checkedGrowthReceipts") or []) and
                       bool(n.get("documentSha256")) and
                       (current_thesis.get("checkedGrowthDocumentHashes") or {}).get(receipt) == n["documentSha256"])
        if cleared:
            del record["pendingNotices"][receipt]


def finish(record, result, facts, review, session, *, full_review=False, full_hashes=None, corp=None):
    if full_review:
        record["lastDetailedAttempt"] = session
    record["latestDetailedReasons"] = (result or {}).get("reasonCodes", [])
    record["latestNextChecks"] = (result or {}).get("nextChecks", [])
    record["latestThesis"] = (result or {}).get("thesisReview")
    if momentum := (record["latestThesis"] or {}).get("quarterMomentum"):
        record["latestQuarterMomentum"] = {"asOf": session} | momentum
    if not result or result.get("status") != "calculated" or result.get("executionEligible") is not False:
        record["detailedReviewRequired"] = True
        record["state"] = "detailedReviewHeld"
        clear_current(record)
        return
    if full_review:
        needed = {value for k in prices.BINDING if k.endswith("Receipt") and (value := (facts or {}).get(k))}
        if not needed or not isinstance(full_hashes, dict) or not needed <= full_hashes.keys() or any(
                not re.fullmatch(r"[a-f0-9]{64}", full_hashes[k] or "") for k in needed):
            record["detailedReviewRequired"] = True
            record["state"] = "detailedReviewHeld"
            record["reasons"] = sorted(set(record.get("reasons", [])) | {"originalProofUnavailable"})
            clear_current(record)
            return
    blockers = {"quoteUnverified", "financialsUnverified", "growthScreenChanged", "noticeCoverageIncomplete"}
    changed = {"initialVerificationRequired", "financialBasisChanged", "shareBasisChanged", "periodicRefreshDue",
               "previousReviewUnresolved", "newMaterialFilings"}
    if not full_review and (set(record.get("reasons", [])) & changed):
        record["state"] = "recheckRequired"
        clear_current(record)
        return
    current = record.get("currentFinancials") or {}
    fact = facts or {}
    reported = fact.get("recent") or fact.get("annual") or {}
    if (not current or any(fact.get(k) != current.get(k) for k in ("scope", "annualReceipt", "recentReceipt")) or
            reported.get("salesWon") != current.get("sales") or reported.get("operatingWon") != current.get("op") or
            result.get("closeWon") != record.get("currentCloseWon") or
            result.get("issuedShares") != record.get("currentShareCount") or
            not all(k in result for k in PRICE_FIELDS)):
        record["detailedReviewRequired"] = True
        record["state"] = "detailedReviewHeld"
        record["reasons"] = sorted(set(record.get("reasons", [])) | {"currentBasisMismatch"})
        clear_current(record)
        return
    if full_review:
        clear_notices(record, facts, review, result)
    if set(record.get("reasons", [])) & blockers or record["pendingNotices"]:
        record["detailedReviewRequired"] = True
        record["state"] = "detailedReviewHeld"
        clear_current(record)
        return
    if not full_review:
        # A quote-only refresh may compare against an approved basis, not replace it.
        old = record.get("lastApproved") or {}
        if (any(old.get(k) != result.get(k) for k in PRICE_FIELDS if k != "sources") or
                (old.get("priceScenarioBranches") is not None and old["priceScenarioBranches"] != value_scenarios.verified_branches(result))):
            record["detailedReviewRequired"] = True
            record["state"] = "detailedReviewHeld"
            record["reasons"] = ["currentBasisMismatch"]
            clear_current(record)
        return
    previous = record.get("lastApproved") or {}
    if previous.get("reviewCeilingWon") != result["reviewCeilingWon"]:
        record["lastValueChange"] = {"asOf": session, "previousAsOf": previous.get("asOf"),
                                     "previousCeilingWon": previous.get("reviewCeilingWon"),
                                     "newCeilingWon": result["reviewCeilingWon"],
                                     "triggers": list(record.get("reasons", []))}
    record["detailedReviewRequired"] = False
    record["lastApproved"] = {k: result[k] for k in PRICE_FIELDS} | {
        "asOf": session, "financialBasis": record["currentFinancials"], "issuedShares": record["currentShareCount"],
        "receiptBasis": {k: (facts or {}).get(k) for k in prices.BINDING if k.endswith("Receipt")},
        "documentHashes": full_hashes}
    if branches := value_scenarios.verified_branches(result):
        record["lastApproved"]["priceScenarioBranches"] = branches
    if full_review:
        record["lastFullReviewOn"] = session
        record["latestReviewedEvidenceCheck"] = {
            "asOf": session, "usedForValuation": False,
            "normalizedHistory": normalized_history.retain(record, result, facts, review, corp, session, full_hashes),
            "valueRevision": value_revision.capture(record, record["lastApproved"], corp, session, record.get("reasons", []))}
    record["state"] = "recalculated"
    record["reasons"] = []
    set_current(record)


def observation_rows(records):
    rows = {}
    for c, r in records.items():
        if r.get("state") not in {"unchangedBasis", "recalculated"} or not entry.positive(r.get("currentReviewCeilingWon")):
            continue
        history = r["lastApproved"]
        if not all(k in history for k in PRICE_FIELDS):
            continue
        rows[c] = {"name": r["name"], "status": "calculated", "closeWon": r["currentCloseWon"],
                   **{k: history[k] for k in PRICE_FIELDS},
                   "reasonCodes": ["regularPriceWithinCeiling" if r["pricePosition"] == "withinCeiling" else "regularPriceAboveCeiling"]}
    return rows


def publish(records, session):
    for row in records.values():
        if row.get("lastMonitoredOn") != session:
            row["state"] = "notMonitoredThisSession"
            for key in ("currentReviewCeilingWon", "currentImprovementScenarioWon", "currentValuationScenarios", "pricePosition", "currentCloseWon",
                        "currentShareCount", "currentFinancials", "financialStatus", "currentTrack"):
                row.pop(key, None)
    return {"schema": SCHEMA, "asOf": session, "executionEnabled": False,
            "counts": dict(Counter(r["state"] for r in records.values())), "records": records}
