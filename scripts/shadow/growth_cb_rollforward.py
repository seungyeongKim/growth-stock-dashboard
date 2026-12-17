"""Reconcile reported CB balances for research only, not for the valuation share basis."""

import base64
from datetime import date, timedelta
import json
import os
import re

import growth_filing_notes as notes


PAGE_SIZE = 100
MAX_PAGES = 3
MAX_AGE = 130
MAX_DOCUMENTS = 3
PARALLEL_WORKERS = 4
RECEIPT = re.compile(r"[0-9]{14}")
CORP = re.compile(r"[0-9]{8}")
SHA = re.compile(r"[0-9a-f]{64}")
BUYBACK = re.compile(r"전환사채\(해외전환사채(?:포함)?\)발행후만기전사채취득(?:\(제?([0-9]{1,8})회차?\))?")
CAPITAL_TITLE = re.compile(r"전환사채|전환청구|전환가액|전환권행사|전환증권|사채상환|채무증권.{0,8}(?:상환|취득)")
PERIODIC_TITLE = re.compile(r"(?:사업|반기|분기)보고서")
OPERATIONAL_ERRORS = (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError)


def day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}-|\.[0-9]{2}\.)[0-9]{2}", value):
        raise ValueError("invalid filing date")
    return date.fromisoformat(value.replace(".", "-"))


def receipt_day(receipt):
    return date(int(receipt[:4]), int(receipt[4:6]), int(receipt[6:8]))


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def integer(value, floor):
    return type(value) is int and value >= floor


def number(value):
    if not re.fullmatch(r"(?:[0-9]{1,19}|[0-9]{1,3}(?:,[0-9]{3}){1,6})", value):
        raise ValueError("invalid printed amount")
    return int(value.replace(",", ""))


def baselines(terms):
    rows = []
    for term in terms:
        if (term.get("issuerRelation") != "parent" or term.get("balanceScaleWon", 1) != 1 or not integer(term.get("series"), 1) or
                not integer(term.get("reportedOutstandingFaceWon"), 0) or
                not integer(term.get("reportedConversionPriceWon"), 1) or
                not matches(RECEIPT, term.get("receipt")) or not matches(SHA, term.get("documentSha256"))):
            continue
        issue, period = day(term["issueDate"]), day(term["periodEnd"])
        if issue <= period < receipt_day(term["receipt"]):
            rows.append({"series": term["series"], "issueDate": issue.isoformat(), "periodEnd": period.isoformat(),
                         "quarterEndFaceWon": term["reportedOutstandingFaceWon"],
                         "quarterEndConversionPriceWon": term["reportedConversionPriceWon"],
                         "receipt": term["receipt"], "source": notes.PUBLIC + term["receipt"],
                         "documentSha256": term["documentSha256"]})
    return rows


def notice_kind(title):
    compact = notes.compact(title)
    if BUYBACK.fullmatch(compact):
        return "buyback"
    if CAPITAL_TITLE.search(compact):
        return "correctionOrWithdrawal" if compact.startswith("[") or "철회" in compact else "unreconciledCapitalNotice"
    return None


def notice_index(fetch, corp, start, through, baseline_receipt):
    start, through = (d.strftime("%Y%m%d") for d in (start, through))
    notices, seen = [], set()
    expected = None
    for i in range(1, MAX_PAGES + 1):
        page = fetch({"corp_code": corp, "bgn_de": start, "end_de": through,
                      "page_no": i, "page_count": PAGE_SIZE, "last_reprt_at": "N"})
        count, pages = page.get("total_count"), page.get("total_page")
        if i == 1:
            expected = count, pages
        if (page.get("status") != "000" or not integer(count, 1) or not integer(pages, 1) or
                (count, pages) != expected or pages != (count + PAGE_SIZE - 1) // PAGE_SIZE or
                pages > MAX_PAGES or page.get("page_no") != i or not isinstance(page.get("list"), list)):
            raise ValueError("CB filing index incomplete")
        for row in page["list"]:
            receipt, title, filed = (row.get(k) for k in ("rcept_no", "report_nm", "rcept_dt"))
            if (row.get("corp_code") != corp or not matches(RECEIPT, receipt) or receipt in seen or
                    filed != receipt[:8] or not start <= filed <= through or not isinstance(title, str) or not title.strip()):
                raise ValueError("CB filing index issuer or date mismatch")
            seen.add(receipt)
            kind = notice_kind(title)
            if not kind and receipt > baseline_receipt and PERIODIC_TITLE.search(notes.compact(title)):
                kind = "newPeriodicReport"
            if kind:
                notices.append({"receipt": receipt, "title": title[:160], "source": notes.PUBLIC + receipt, "kind": kind})
        if len(seen) != min(count, i * PAGE_SIZE):
            raise ValueError("CB filing index incomplete")
        if i == pages:
            if baseline_receipt not in seen:
                raise ValueError("CB baseline receipt missing from issuer index")
            return sorted(notices, key=lambda r: r["receipt"])
    raise ValueError("CB filing index incomplete")


def buyback_fields(blocks):
    series = [row[1] for kind, row, _ in blocks if kind == "row" and len(row) == 3 and
              notes.compact(row[0]) == "전환사채(해외전환사채)" and notes.compact(row[2]) == "회차"]
    if len(series) != 1:
        raise ValueError("CB series missing or ambiguous")
    if any(re.search(r"(?:채권회수|취득|지급|상환)예정(?:일|금액)|지급할예정|취득할예정", notes.compact(cell))
           for _, cells, _ in blocks for cell in cells):
        raise ValueError("CB acquisition is planned, not reconciled")

    def field(label, *, won=False):
        rows = [row[1:] for kind, row, _ in blocks if kind == "row" and row and
                notes.compact(row[0]) == notes.compact(label)]
        if len(rows) != 1 or len(rows[0]) != (2 if won else 1):
            raise ValueError("CB filing field missing or ambiguous")
        if won and not re.fullmatch(r"KRW(?::South-KoreanWon)?", notes.compact(rows[0][1])):
            raise ValueError("CB filing currency is not explicit KRW")
        return rows[0][0]

    return {"series": number(series[0]), "issueDate": day(field("발행일자")).isoformat(),
            "effectiveDate": day(field("- 취득일자")).isoformat(),
            "conversionPriceWon": number(field("주당 전환가액(원)")),
            "acquiredFaceWon": number(field("- 취득한 사채의 권면(전자등록)총액 (통화단위)", won=True)),
            "remainingFaceWon": number(field("3. 취득후 사채의 권면(전자등록)총액 (통화단위)", won=True)),
            "reportedAcquisitionPaymentWon": number(field("2. 사채 취득금액 (통화단위)", won=True))}


def read_original(item, receipt):
    if item.get("receipt") != receipt:
        raise ValueError("CB document receipt mismatch")
    encoded = item["zipBase64"]
    if not isinstance(encoded, str) or len(encoded) > 4 * ((notes.MAX_ZIP + 2) // 3):
        raise ValueError("CB archive size invalid")
    zipped = base64.b64decode(encoded, validate=True)
    if notes.sha(zipped) != item.get("archiveSha256"):
        raise ValueError("CB archive digest mismatch")
    xml = notes.unwrap(zipped, receipt)
    parser = notes.Blocks()
    parser.feed(notes.text_bytes(xml))
    parser.close()
    parser.flush()
    return buyback_fields(parser.blocks) | {"documentSha256": notes.sha(xml)}


def reconcile(base, notices, documents, start, through):
    by_bond = {(b["series"], b["issueDate"]): [] for b in base}
    if len(by_bond) != len(base):
        raise ValueError("duplicate CB baseline")
    unresolved = []
    for notice in notices:
        receipt, kind = notice["receipt"], notice["kind"]
        if kind != "buyback" or receipt not in documents:
            unresolved.append(notice | {"reason": kind if kind != "buyback" else "originalUnavailableOrNotComparable"})
            continue
        event = documents[receipt]
        key = event["series"], event["issueDate"]
        effective = day(event["effectiveDate"])
        title_series = BUYBACK.fullmatch(notes.compact(notice["title"]))[1]
        if (key not in by_bond or (title_series and int(title_series) != event["series"]) or
                not start <= effective <= through or effective > receipt_day(receipt)):
            unresolved.append(notice | {"reason": "instrumentOrEffectiveDateMismatch"})
        else:
            by_bond[key].append(notice | event)

    rows = []
    for b in base:
        remaining, strike = b["quarterEndFaceWon"], b["quarterEndConversionPriceWon"]
        events = sorted(by_bond[b["series"], b["issueDate"]], key=lambda r: r["effectiveDate"])
        verified = []
        for i, event in enumerate(events):
            if ((i + 1 < len(events) and events[i + 1]["effectiveDate"] == event["effectiveDate"]) or
                    event["conversionPriceWon"] != strike or not integer(event["acquiredFaceWon"], 1) or
                    event["acquiredFaceWon"] + event["remainingFaceWon"] != remaining):
                unresolved.append({k: event[k] for k in ("receipt", "title", "source")} | {"reason": "amountPriceOrSequenceMismatch"})
                break
            remaining = event["remainingFaceWon"]
            verified.append(event)
        rows.append(b | {"reconciledBuybacks": verified})

    state = "unresolvedNotices" if unresolved else "reportedBuybackReconciled" if notices else "noRelevantNoticeInWindow"
    for row in rows:
        last = row["reconciledBuybacks"][-1] if row["reconciledBuybacks"] and not unresolved else {}
        row.update(reportedFaceAfterLastBuybackWon=last.get("remainingFaceWon"),
                   reportedFaceEffectiveDate=last.get("effectiveDate"))
    return {"state": state, "bonds": rows, "unresolvedCount": len(unresolved), "unresolvedNotices": unresolved[:8]}


def capture(terms, corp, session, raw, scan, filings, key):
    base = baselines(terms)
    if not base:
        return None
    end = day(session)
    period = day(base[0]["periodEnd"])
    start, through = period + timedelta(days=1), end - timedelta(days=1)
    result = {"usedForValuation": False, "issuerCorpCode": corp if matches(CORP, corp) else None,
              "requestedFrom": start.isoformat(), "requestedThrough": through.isoformat(), "coverageThrough": None,
              "minimumConversionPriceWon": None, "fullFutureCashSettlementWon": None, "cancellationVerified": False,
              "bonds": base, "state": "coverageUnavailable"}
    if (not matches(CORP, corp) or not start <= through or (end - period).days > MAX_AGE or
            any(day(b["periodEnd"]) != period or b["receipt"] != base[0]["receipt"] or
                receipt_day(b["receipt"]) > through for b in base)):
        return result | {"reason": "issuerOrPeriodNotEligible"}

    def fetch(params):
        return json.loads(scan.fetch(f"{scan.DART}/list.json", {"crtfc_key": key} | params, attempts=1, timeout=10))

    try:
        notices = notice_index(fetch, corp, start, through, base[0]["receipt"])
    except OPERATIONAL_ERRORS:
        return result | {"reason": "filingIndexIncompleteOrUnavailable"}
    originals = (raw or {}).get("materialEventDocuments") or {}
    documents = {}
    native = filings.fetch_original_native if os.environ.get("GITHUB_ACTIONS") == "true" else None
    for notice in [n for n in notices if n["kind"] == "buyback"][:MAX_DOCUMENTS]:
        receipt = notice["receipt"]
        try:
            item = originals.get(receipt)
            if not isinstance(item, dict) or not item.get("zipBase64"):
                item = filings.fetch_original(receipt, end.strftime("%Y%m%d"), scan, key, fetcher=native)
            documents[receipt] = read_original(item, receipt)
        except OPERATIONAL_ERRORS:
            continue
    try:
        return result | {"coverageThrough": through.isoformat()} | reconcile(base, notices, documents, start, through)
    except (KeyError, TypeError, ValueError):
        return result | {"reason": "balanceOrDocumentIdentityAmbiguous"}
