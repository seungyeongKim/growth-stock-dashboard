"""Convert OpenDART statements into traceable paper research inputs; never infer review approval."""

from datetime import date
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import growth_filing_notes as notes
import growth_funding_review as funding
import growth_note_progress as note_progress
import growth_value_adjustments as value


FORMS = {"11011": "12-31", "11013": "03-31", "11012": "06-30", "11014": "09-30"}
INCOME = ("IS", "CIS")
CONTINUITY_EVENTS = re.compile(
    r"전환사채|교환사채|신주인수권|전환청구|주식매수선택권|유상증자|무상증자|감자|주식분할|주식병합|"
    r"추가상장|자기주식|합병|분할|영업양수|영업양도|회계처리|횡령|감사의견|"
    r"전환가액|행사가액|증권\s*발행결과|타법인주식.*(?:취득|처분)|"
    r"조기상환|차환|차입금\s*증가|차입\s*결정|신용공여")
PERIODIC = re.compile(r"사업보고서|반기보고서|분기보고서")
BUSINESS_OUTLOOK = re.compile(r"단일판매.*공급계약|영업실적.*전망|신규시설투자|생산중단|생산재개|수주계약")

FIELDS = {
    "salesWon": (INCOME, {"ifrs-full_Revenue", "ifrs-full_RevenueFromContractsWithCustomers"},
                 {"매출액", "수익(매출액)", "영업수익"}),
    "operatingWon": (INCOME, {"dart_OperatingIncomeLoss"}, {"영업이익", "영업이익(손실)"}),
    "ownerWon": (INCOME, {"ifrs-full_ProfitLossAttributableToOwnersOfParent"},
                 {"지배기업의소유주에게귀속되는당기순이익(손실)", "지배기업소유주지분", "지배주주순이익"}),
    "separateNetWon": (INCOME, {"ifrs-full_ProfitLoss"}, {"당기순이익", "당기순이익(손실)", "분기순이익(손실)"}),
    "cfoWon": (("CF",), {"ifrs-full_CashFlowsFromUsedInOperatingActivities"}, {"영업활동현금흐름", "영업활동으로인한현금흐름"}),
    "tangibleSpendWon": (("CF",), {"ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"},
                         {"유형자산의취득", "유형자산취득", "투자활동으로분류된유형자산의취득"}),
    "intangibleSpendWon": (("CF",), {"ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"},
                           {"무형자산의취득", "무형자산취득", "투자활동으로분류된무형자산의취득"}),
    "leaseSpendWon": (("CF",), {"ifrs-full_PaymentsOfLeaseLiabilitiesClassifiedAsFinancingActivities",
                                "dart_PaymentsOfFinanceLeaseLiabilitiesClassifiedAsFinancingActivities"},
                      {"리스부채의상환", "리스부채상환", "리스부채의원금상환", "리스부채의지급", "금융리스부채의지급", "재무활동으로분류된리스부채의지급"}),
    "cashTaxPaidWon": (("CF",), {"ifrs-full_IncomeTaxesPaidRefundClassifiedAsOperatingActivities",
                                "ifrs-full_IncomeTaxesPaidClassifiedAsOperatingActivities"},
                      {"법인세납부", "법인세의납부", "법인세납부(환급)", "법인세의납부(환급)", "법인세납부액",
                       "법인세환급(납부)", "법인세의환급(납부)", "법인세납부,영업활동"}),
    "pretaxWon": (INCOME, {"ifrs-full_ProfitLossBeforeTax"},
                  {"법인세비용차감전순이익", "법인세비용차감전순이익(손실)", "법인세차감전순이익", "법인세차감전순이익(손실)",
                   "법인세비용차감전계속사업이익", "법인세비용차감전이익", "세전이익"}),
}
PUBLIC_DOC = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="


class Gap(ValueError):
    """An expected evidence gap that must not authorize an order."""

    def __init__(self, reason, details=None):
        super().__init__(reason)
        self.details = details or {}


def numeral(value):
    s = str(value).strip()
    if re.fullmatch(r"\(\d[\d,]*\)", s):
        s = "-" + s[1:-1]
    if not re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)", s):
        return None
    return int(s.replace(",", ""))


def labels(value):
    return "".join(str(value).split())


def get_amount(rows, key, column):
    divisions, ids, names = FIELDS[key]
    candidates = [r for r in rows if r.get("sj_div") in divisions and r.get("account_detail") in (None, "", "-")
                  and (r.get("account_id") in ids or labels(r.get("account_nm")) in names)]
    values = [(r, numeral(r.get(column))) for r in candidates]
    numbers = {v for r, v in values if v is not None and r.get("currency") == "KRW"}
    if len(numbers) != 1 or any(v is not None and r.get("currency") != "KRW" for r, v in values):
        return None
    return numbers.pop()


def api_rows(payload, endpoint):
    if not isinstance(payload, dict) or payload.get("status") != "000" or not isinstance(payload.get("list"), list):
        raise Gap(f"{endpoint}Unavailable")
    return payload["list"]


def end_for(year, form):
    return f"{year}-{FORMS[form]}"


def statement(payload, corp, year, form, scope, receipt):
    rows = api_rows(payload, "statement")
    if not rows or any((r.get("corp_code"), str(r.get("bsns_year")), r.get("reprt_code"), r.get("rcept_no")) !=
                       (corp, str(year), form, receipt) or r.get("fs_div", scope) != scope for r in rows):
        raise Gap("statementReceiptOrBasisMismatch")
    cumulative = form not in {"11011", "11013"}
    current = "thstrm_add_amount" if cumulative else "thstrm_amount"
    prior = {"11011": "frmtrm_amount", "11013": "frmtrm_q_amount"}.get(form, "frmtrm_add_amount")

    def amounts(col, cf_col):
        m = {k: get_amount(rows, k, cf_col if FIELDS[k][0] == ("CF",) else col)
             for k in FIELDS if k != ("separateNetWon" if scope == "CFS" else "ownerWon")}
        if scope == "OFS":
            m["ownerWon"] = m.pop("separateNetWon")
        # Normalize investment outflows only. OpenDART's cash tax facts are already
        # positive for payments and negative for net refunds.
        for k in ("tangibleSpendWon", "intangibleSpendWon", "leaseSpendWon"):
            if m[k] is not None:
                m[k] = abs(m[k])
        m["postTangibleWon"] = difference(m["cfoWon"], m["tangibleSpendWon"])
        m["postInvestmentWon"] = difference(m["postTangibleWon"], m["intangibleSpendWon"], m["leaseSpendWon"])
        return m

    # For an interim CF statement thstrm/frmtrm_amount already cover the YTD columns.
    return amounts(current, "thstrm_amount"), amounts(prior, "frmtrm_amount")


def difference(head, *outflows):
    return None if head is None or any(v is None for v in outflows) else head - sum(outflows)


def same_quarter(recent_rows, prior_rows, recent, prior, direct_prior, form, scope, period_end, receipt, prior_receipt):
    """The full statement API already supplies both three-month and cumulative columns."""
    if form not in {"11012", "11014"} or not direct_prior:
        return None
    keys = ("salesWon", "operatingWon")
    current = {k: get_amount(recent_rows, k, "thstrm_amount") for k in keys}
    comparative = {k: get_amount(recent_rows, k, "frmtrm_q_amount") for k in keys}
    direct = {k: get_amount(prior_rows, k, "thstrm_amount") for k in keys}
    if (not all(type(row.get(k)) is int and abs(row[k]) < 2**53 for row in (current, comparative, direct, recent, prior, direct_prior) for k in keys) or
            any(comparative[k] != direct[k] or prior[k] != direct_prior[k] for k in keys) or
            not 0 < current["salesWon"] < recent["salesWon"] or not 0 < comparative["salesWon"] < prior["salesWon"]):
        return None
    return {"basis": "sameQuarterDirectAndComparativeApi", "form": form, "scope": scope, "periodEnd": period_end,
            "recentReceipt": receipt, "priorReceipt": prior_receipt, "current": current, "prior": comparative}


def share_floor(payload, corp, receipt, period_end):
    rows = api_rows(payload, "shareCount")
    if not rows or any(r.get("corp_code") != corp or r.get("rcept_no") != receipt
                       or str(r.get("stlm_dt")).replace(".", "-") != period_end for r in rows):
        raise Gap("shareCountReceiptOrPeriodMismatch")
    totals = [numeral(r.get("istc_totqy")) for r in rows if labels(r.get("se")) in {"합계", "계"}]
    commons = [numeral(r.get("istc_totqy")) for r in rows if labels(r.get("se")) in {"보통주", "보통주식"}]
    capital_rows = [numeral(r.get("istc_totqy")) for r in rows if labels(r.get("se")) not in {"합계", "계"}]
    if (len(commons) != 1 or commons[0] is None or commons[0] <= 0
        or any(v is None or v < 0 for v in capital_rows) or len(totals) > 1
        or totals and totals[0] != sum(capital_rows)):
        raise Gap("shareCountNotReconciled")
    return {"commonIssuedShares": commons[0], "allIssuedSharesFloor": sum(capital_rows), "asOf": period_end}


def event_coverage(pages, corp, through, receipt, *, all_titles=False):
    if not isinstance(pages, list) or not pages:
        raise Gap("filingWindowUnavailable")
    flagged, seen = [], set()
    expected = pages[0].get("total_page")
    count = pages[0].get("total_count")
    if type(expected) is not int or expected != len(pages) or type(count) is not int:
        raise Gap("filingWindowIncomplete")
    for i, page in enumerate(pages, 1):
        if page.get("page_no") != i or page.get("total_page") != expected or page.get("total_count") != count:
            raise Gap("filingWindowIncomplete")
        for row in api_rows(page, "filingWindow"):
            no, title, day = row.get("rcept_no"), row.get("report_nm"), row.get("rcept_dt")
            if (row.get("corp_code") != corp or not isinstance(no, str) or not re.fullmatch(r"\d{14}", no)
                or day != no[:8] or not receipt[:8] <= day <= through or not isinstance(title, str) or no in seen):
                raise Gap("filingWindowDateOrIssuerMismatch")
            seen.add(no)
            if all_titles or (no != receipt and no >= receipt and PERIODIC.search(title)) or CONTINUITY_EVENTS.search(title):
                flagged.append({"receipt": no, "title": title, "source": PUBLIC_DOC+no})
    if len(seen) != count or receipt not in seen:
        raise Gap("filingWindowIncomplete")
    return sorted(flagged, key=lambda row: row["receipt"])


def reconcile(row, bundle, period, observed):
    corp = row.get("dartCorpCode")
    if not isinstance(corp, str) or not re.fullmatch(r"\d{8}", corp):
        raise Gap("dartIssuerUnmapped")
    m = row["metrics"]
    scope, annual_receipt, recent_receipt = (m[k] for k in ("scope", "annualReceipt", "recentReceipt"))
    through = observed.strftime("%Y%m%d")
    if scope not in {"CFS", "OFS"} or not all(isinstance(x, str) and re.fullmatch(r"\d{14}", x)
                                             and x[:8] < through for x in (annual_receipt, recent_receipt)):
        raise Gap("unsafeReceiptCutoff")
    annual_year = period["annual"]
    interim = period["interim"]
    year, form = interim[:2] if interim else (annual_year, "11011")
    if interim and year != annual_year+1:
        raise Gap("annualAndInterimBaseNotConsecutive")
    period_end = end_for(year, form)
    annual, _ = statement(bundle["annual"], corp, annual_year, "11011", scope, annual_receipt)
    recent, prior = statement(bundle["recent"] if interim else bundle["annual"], corp, year, form, scope, recent_receipt)
    if not all(type(recent[k]) is int and recent[k] == m[q] for k, q in (("salesWon", "sales"), ("operatingWon", "op"))):
        raise Gap("publishedIncomeDoesNotReconcile")
    receipts = {annual_receipt, recent_receipt}
    direct_prior, prior_issue, prior_receipt = None, None, None
    quarter = None
    if interim:
        try:
            prior_rows = api_rows(bundle["prior"], "priorInterim")
            prior_receipt = prior_rows[0]["rcept_no"] if prior_rows else None
            if not isinstance(prior_receipt, str) or not re.fullmatch(r"\d{14}", prior_receipt) or prior_receipt[:8] >= through:
                raise Gap("priorInterimReceiptCutoff")
            direct_prior, _ = statement(bundle["prior"], corp, year-1, form, scope, prior_receipt)
            receipts.add(prior_receipt)
            quarter = same_quarter(api_rows(bundle["recent"], "statement"), prior_rows, recent, prior, direct_prior,
                                   form, scope, period_end, recent_receipt, prior_receipt)
        except Gap as ex:
            prior_issue = str(ex)
    differences = [k for k in annual if direct_prior is None or direct_prior[k] is None or prior[k] != direct_prior[k]] if interim else []
    ttm = {k: (annual[k] + recent[k] - prior[k]
               if k not in differences and all(p[k] is not None for p in (annual, recent, prior)) else None) if interim else annual[k]
           for k in annual}
    diagnostics = {}
    for field, compute in (("reportedShares", lambda: share_floor(bundle["shares"], corp, recent_receipt, period_end)),
                           ("eventFlags", lambda: event_coverage(bundle["events"], corp, through, recent_receipt))):
        try:
            diagnostics[field] = compute()
        except Gap as ex:
            diagnostics[field] = None
            diagnostics[field+"Issue"] = str(ex)
    if isinstance(diagnostics.get("eventFlags"), list):
        diagnostics["businessNotices"] = [r for r in event_coverage(bundle["events"], corp, through, recent_receipt, all_titles=True)
                                          if BUSINESS_OUTLOOK.search(re.sub(r"\s+", "", r["title"]))]
    return {"scope": scope, "annualReceipt": annual_receipt, "recentReceipt": recent_receipt,
            "periodEnd": period_end, "annual": annual, "recent": recent, "prior": prior, "directPrior": direct_prior,
            "priorPeriodReceipt": prior_receipt if direct_prior is not None else None,
            "priorInterimIssue": prior_issue, "priorInterimConflicts": differences, "ttm": ttm, "hasInterim": bool(interim),
            "sourceReceipts": sorted(receipts), "sources": sorted(PUBLIC_DOC+receipt for receipt in receipts)} | diagnostics | (
            {"quarterComparison": quarter} if quarter else {})


def promote(facts, review, observed, policy, engine):
    if review is None:
        raise Gap("normalizationScopeAndDilutionReviewMissing")
    if any(review.get(k) != facts[k] for k in ("scope", "annualReceipt", "recentReceipt", "periodEnd")):
        raise Gap("qualitativeReviewNotForCurrentReport")
    approved = engine.local(review["verifiedAt"])
    if approved > observed or any(r[:8] >= approved.strftime("%Y%m%d") for r in facts["sourceReceipts"]):
        raise Gap("qualitativeReviewOutsideCutoff")
    if not all(review.get(k) is True for k in ("scopeComparable", "earningsNormalized", "capitalChecked")):
        raise Gap("normalizationScopeOrDilutionNotApproved")
    if facts["eventFlags"] is None or facts["reportedShares"] is None:
        raise Gap(facts.get("eventFlagsIssue") or facts["reportedSharesIssue"])
    if any(k in facts["priorInterimConflicts"] for k in ("salesWon", "operatingWon", "ownerWon", "cfoWon")):
        raise Gap("priorComparableReportUnreconciled")
    checked = set(review["consideredEventReceipts"])
    if any(r["receipt"] not in checked or r["receipt"][:8] >= approved.strftime("%Y%m%d") for r in facts["eventFlags"]):
        raise Gap("newOrUncheckedCapitalScopeEvent")
    cash = facts["ttm"]["postInvestmentWon"]
    if cash is None or facts["recent"]["postInvestmentWon"] is None:
        raise Gap("cashAfterIntangibleAndLeasesUnverified")
    shares, norm = review["dilutedShares"], review["normalizedEarningsWon"]
    actual_net = [facts[p]["ownerWon"] for p in ("annual", "ttm")]
    if not engine.integer(shares, facts["reportedShares"]["allIssuedSharesFloor"]):
        raise Gap("fullyDilutedSharesBelowReportedFloor")
    if not engine.integer(norm, 1) or not all(x is not None and x >= norm for x in actual_net):
        raise Gap("normalizedEarningsNotSupportedByAttributedResults")
    if not all(type(review[k]) is int for k in ("lowPER", "highPER", "lowGrowthBps", "highGrowthBps")):
        raise Gap("valuationInputsMustBeIntegers")
    note_inputs = facts["originalNotes"]
    if note_inputs["status"] != "notesForReview":
        raise Gap("originalQualitativeNotesIncomplete")
    fingerprints = {doc["receipt"]: doc["documentSha256"] for doc in note_inputs["documents"]}
    if review.get("reviewedNoteDocuments") != fingerprints:
        raise Gap("qualitativeReviewNotBoundToOriginalNotes")
    event_notes = facts["materialEventOriginals"]
    if event_notes["gaps"] or event_notes["notOpened"] or any(d["truncatedActionable"] for d in event_notes["observed"]):
        raise Gap("materialEventOriginalsIncomplete")
    event_fingerprints = {doc["receipt"]: doc["documentSha256"] for doc in event_notes["observed"]}
    if review.get("reviewedEventDocuments", {}) != event_fingerprints:
        raise Gap("eventReviewNotBoundToOriginal")
    findings = note_inputs["findings"] + [r for doc in event_notes["observed"] for r in doc["findings"]]
    dispositions = review.get("noteResolutions", {})
    if not isinstance(dispositions, dict) or any(not resolved_note(dispositions.get(r["id"]), r, engine)
        for r in findings if r["requiresResolution"]):
        raise Gap("originalNoteFindingsUnresolved")
    try:
        earnings = value.earnings_bridge(facts, review, findings)
        if earnings["valuationBaseOwnerWon"] <= 0:
            raise Gap("noPositiveNormalizedOwnerEarnings", {"earnings": earnings})
        capital = value.capital_scenarios(facts, review, findings)
        valuation = value.bounds(review, earnings["valuationBaseOwnerWon"], capital, policy)
    except value.InputGap as ex:
        raise Gap(str(ex)) from ex
    low, high = valuation["entryCeilingWon"], valuation["upperValueWon"]
    instruments = review.get("capitalInstruments", {})
    bridge = {"earnings": earnings, "valuation": valuation, "reviewedInstruments": instruments,
              "settlementFunding": funding.funding_plan(review.get("settlementFundingReview"), facts, instruments, approved, engine)}
    if low <= 0:
        raise Gap("capitalStressExhaustsLowCase", bridge)
    links = sorted(set(review["sources"]) | set(facts["sources"]))
    if len(links) < 2 or not all(engine.official(url) for url in links):
        raise Gap("qualitativeSourcesNotOfficial")
    # The approval timestamp and the content remain stable on unchanged subsequent runs.
    return {k: review[k] for k in ("scope", "annualReceipt", "recentReceipt", "periodEnd", "verifiedAt", "scopeComparable",
                                  "earningsNormalized", "capitalChecked", "dilutedShares", "thesis", "finding")} | {
        "cashReconciled": True, "postInvestmentCashWon": min(cash, facts["recent"]["postInvestmentWon"]),
        "originalNoteDocuments": fingerprints, "materialEventDocuments": event_fingerprints,
        "valuationBridge": bridge,
        "entryCeilingWon": low, "upperValueWon": high, "sources": links}


def resolved_note(entry, finding, engine):
    dispositions = {"scope": {"comparableAfterAdjustment", "noMaterialChange"},
                    "earnings": {"removedFromNormalizedEarnings", "alreadyExcluded", "notRecognized", "notMaterial"},
                    "dilution": {"includedInShareBasis", "notOutstanding", "notMaterial"}}
    return (isinstance(entry, dict) and entry.get("treatment") in dispositions[finding["category"]]
            and isinstance(entry.get("reason"), str) and bool(entry["reason"].strip())
            and entry.get("source") == finding["source"] and engine.official(entry["source"]))


def select(rows, previous, policy):
    book = (previous or {}).get("book", {})
    held = [book[k]["code"] for k in ("position", "pending") if book.get(k) and book[k]["code"] in rows]
    prior = (previous or {}).get("report", {}).get("filingAudit", {}).get("lastAttempted", {})
    possible = [(c,r) for c,r in rows.items() if r.get("track") in policy["entryTracks"]
                and r.get("financialStatus") == "financialPass" and r.get("metrics")]
    candidates = [c for c,_ in sorted(possible, key=lambda pair: (prior.get(pair[0], ""), -(pair[1].get("score") or 0), pair[0]))]
    return list(dict.fromkeys(held + candidates))[:policy["filingBatchSize"]], prior


class OriginalDownloadNoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_original_native(url, params, *, attempts, timeout):
    allowed = {"https://opendart.fss.or.kr/api/document.xml", "https://engopendart.fss.or.kr/engapi/document.xml"}
    if url not in allowed or attempts != 1:
        raise ValueError("Unexpected native OpenDART original request")
    try:
        request = Request(f"{url}?{urlencode(params)}", headers={"User-Agent": "growth-stock-dashboard/1.0"})
        with build_opener(OriginalDownloadNoRedirects()).open(request, timeout=timeout) as response:
            return response.read(notes.MAX_ZIP + 1)
    except HTTPError as error:
        error.close()
        raise RuntimeError(f"{urlsplit(url).path}: HTTP {error.code}") from None
    except OSError:
        raise OSError("OpenDART native original transport failed") from None


def fetch_original(receipt, through, scan, key, *, fetcher=None):
    if not re.fullmatch(r"\d{14}", receipt) or receipt[:8] >= through:
        return {"receipt": receipt, "issue": "originalDocumentOutsideCutoff"}
    fetch = fetcher or scan.fetch
    attempts = []
    endpoints = [("ko", scan.DART), ("en", scan.DART_ENGLISH)]
    for locale, endpoint in endpoints:
        attempt = {"endpoint": locale}
        attempts.append(attempt)
        try:
            raw = fetch(f"{endpoint}/document.xml", {"crtfc_key": key, "rcept_no": receipt}, attempts=1, timeout=15)
        except (OSError, RuntimeError, TimeoutError) as exc:
            http = re.fullmatch(r"/[^\s]+: HTTP ([1-5]\d{2})", str(exc))
            attempt["issue"] = "originalDocumentHttpFailed" if http else "originalDocumentTransportFailed"
            if http:
                attempt["httpStatus"] = int(http[1])
                if attempt["httpStatus"] in {400, 401, 403, 429}:
                    break
            continue
        status = re.search(rb"<status>\s*([0-9]{3})\s*</status>", raw[:4096]) if not raw.startswith(b"PK") else None
        if status:
            attempt.update(issue="originalDocumentApiRejected", dartStatus=status[1].decode("ascii"))
            if attempt["dartStatus"] not in {"013", "014", "800", "900"}:
                break
            continue
        try:
            archive = notes.archive_item(raw, receipt)
        except ValueError as exc:
            attempt["issue"] = str(exc)
            # Another endpoint cannot make an oversized original safe to process.
            if attempt["issue"] == "documentArchiveSizeInvalid" and len(raw) > notes.MAX_ZIP:
                break
        else:
            attempt["result"] = "verifiedArchive"
            return archive | {"sourceAttempts": attempts}
    return {"receipt": receipt, "issue": attempts[-1]["issue"], "sourceAttempts": attempts}


def collect_raw(rows, codes, period, observed, scan, key, *, source_documents=True, event_progress=None):
    through = observed.strftime("%Y%m%d")
    original_fetcher = fetch_original_native if os.environ.get("GITHUB_ACTIONS") == "true" else None

    def document(receipt):
        return fetch_original(receipt, through, scan, key, fetcher=original_fetcher)

    def get(path, params):
        result = json.loads(scan.fetch(f"{scan.DART}/{path}.json", {"crtfc_key": key, **params}))
        return {k: result[k] for k in ("status", "list", "total_page", "total_count", "page_no") if k in result}

    def company(code):
        row = rows[code]
        corp = row.get("dartCorpCode")
        if not corp or not row.get("metrics"):
            return code, {"issue": "dartIssuerOrComparableReportMissing"}
        m, fy = row["metrics"], period["annual"]
        year, form = period["interim"][:2] if period["interim"] else (fy, "11011")
        params = {"corp_code": corp, "bsns_year": year, "reprt_code": form}
        try:
            annual = get("fnlttSinglAcntAll", params | {"bsns_year": fy, "reprt_code": "11011", "fs_div": m["scope"]})
            recent = get("fnlttSinglAcntAll", params | {"fs_div": m["scope"]}) if period["interim"] else None
            prior = get("fnlttSinglAcntAll", params | {"bsns_year": year-1, "fs_div": m["scope"]}) if period["interim"] else None
            shares = get("stockTotqySttus", params)
            request = {"corp_code": corp, "bgn_de": m["recentReceipt"][:8], "end_de": through, "page_count": 100}
            first = get("list", request | {"page_no": 1})
            remaining = first.get("total_page", 1)
            if type(remaining) is not int or not 0 <= remaining <= 10:
                return code, {"issue": "filingWindowExceedsSafetyLimit"}
            pages = [first, *(get("list", request | {"page_no": i}) for i in range(2, remaining+1))]
            result = {"annual": annual, "recent": recent, "prior": prior, "shares": shares, "events": pages}
            if not source_documents:
                return code, result
            requested_receipts = {m["annualReceipt"], m["recentReceipt"]}
            if isinstance(prior, dict) and prior["status"] == "000" and prior.get("list"):
                prior_receipt = prior["list"][0].get("rcept_no")
                if isinstance(prior_receipt, str) and re.fullmatch(r"\d{14}", prior_receipt):
                    requested_receipts.add(prior_receipt)
            documents = {receipt: document(receipt) for receipt in sorted(requested_receipts)}
            try:
                flagged = event_coverage(pages, corp, through, m["recentReceipt"])
            except Gap:
                flagged = []
            eligible = [r["receipt"] for r in flagged if r["receipt"][:8] < through]
            event_receipts = (note_progress.event_requests(eligible, event_progress.get(code))
                              if event_progress is not None else eligible[-2:])
            return code, result | {"originalDocuments": documents,
                                   "materialEventDocuments": {r: document(r) for r in event_receipts}}
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, TimeoutError):
            # Do not log request URLs or credentials from external-client exceptions.
            return code, {"issue": "openDartRequestFailed"}

    return dict(scan.parallel(company, codes, workers=4)) if codes else {}


def build(envelope, families, requested, raw, previous, policy, engine):
    observed, ready, rows = engine.index_capture(envelope)
    requested_now, last = select(rows, previous, policy)
    if requested != (requested_now if ready else []) or set(raw) != set(requested):
        raise ValueError("raw filing batch does not match reproducible daily queue")
    facts, issued = {}, {}
    for code in requested:
        record = raw[code]
        reason = record.get("issue")
        if reason:
            facts[code] = {"status": reason}
            continue
        m = rows[code].get("metrics") or {}
        receipts = [m[k] for k in ("annualReceipt", "recentReceipt") if re.fullmatch(r"\d{14}", m.get(k) or "")]
        original = (notes.read_notes(record.get("originalDocuments"), receipts, m["scope"]) if receipts and m.get("scope") in {"OFS", "CFS"}
                    else {"status": "sourceNotesIncomplete", "findings": [], "gaps": {"receipt": "sourceReceiptMissing"}})
        try:
            row = reconcile(rows[code], record, envelope["payload"]["period"], observed)
        except Gap as ex:
            facts[code] = {"status": str(ex), "originalNotes": original}
            continue
        except (TypeError, KeyError, ValueError, AttributeError):
            facts[code] = {"status": "filingDataShapeNotReconciled", "originalNotes": original}
            continue
        row["originalNotes"] = original
        row["materialEventOriginals"] = notes.new_events(record.get("materialEventDocuments"),
                                                        row["eventFlags"] or [], m["scope"], observed.strftime("%Y%m%d"))
        try:
            issued[code] = promote(row, families.get(code), observed, policy, engine)
        except Gap as ex:
            facts[code] = row | {"status": str(ex), **({"blockedValuationBridge": ex.details} if ex.details else {})}
        except (TypeError, KeyError, ValueError, AttributeError):
            facts[code] = row | {"status": "qualitativeReviewShapeNotReconciled"}
        else:
            facts[code] = row | {"status": "reviewedPaperInputsReady", "valuationBridge": issued[code]["valuationBridge"]}
    report = {"attempted": requested, "lastAttempted": last | dict.fromkeys(requested, observed.date().isoformat()),
              "deferredCount": sum(r.get("track") in policy["entryTracks"] for r in rows.values() if r["code"] not in requested),
              "issuerFacts": facts, "qualified": sorted(issued)}
    return {"schema": 1, "issuers": issued}, report
