"""Triage existing review holds without changing screening or the pricing decision."""

import growth_auto_review as auto
import growth_review_prices as prices


COLLECTION = {"sameDayCloseUnverified", "marketCaptureIncomplete"}
FILE_ERRORS = {"openDartRequestFailed", "originalDocumentDownloadOrArchiveFailed", "originalDocumentMissing",
               "originalDocumentUnreadable", "statementUnavailable", "priorInterimUnavailable",
               "annualStatementUnavailable", "filingWindowUnavailable", "filingWindowIncomplete",
               "originalDocumentHttpFailed", "originalDocumentTransportFailed", "originalDocumentApiRejected",
               "documentArchiveUnreadable", "documentArchiveSizeInvalid", "receiptDocumentUnavailableOrAmbiguous"}
DIRECT_CASH = ("cfoWon", "tangibleSpendWon", "intangibleSpendWon", "leaseSpendWon")
NEXT = {
    "originalFetchFailed": "원문 누락·다운로드 실패 접수번호를 다시 수집. 수집되기 전까지 미공개와 수집 실패를 구분.",
    "filingFetchFailed": "정밀 재무 요청 또는 후속 공시 목록 조회를 다시 실행하고 같은 접수번호·기간을 확인.",
    "reportedPostInvestmentCashNegative": "현금 부족이 일시적인 설비 증설 때문인지, 본업 현금 회수가 약해졌기 때문인지 확인.",
    "discoveryOriginalsIncomplete": "공시 접수번호별 원문 확보 여부와 주석 표·정정본을 대조.",
    "discoveryUnresolvedNotes": "검출된 일회성 손익·연결 범위·잠재주식의 기간별 금액과 처리 근거를 확인.",
    "discoveryUnresolvedEvents": "후속 공시의 발행·전환·상환·정정 효력이 실제로 발생했는지 확인.",
    "discoveryStatementsUnreconciled": "수집된 연간·당기·전년 동기 재무제표의 범위와 금액을 대조.",
    "discoveryScreenNotCurrent": "최근 누적 실적으로 후보 선별 조건을 다시 확인.",
    "discoveryEventWindowMissing": "최근 정기보고서 이후 공시 목록의 전체 페이지를 대조.",
}


def categorize(result, facts, raw, audit):
    if result.get("status") != "held":
        return None
    facts, raw, audit = facts or {}, raw or {}, audit or {}
    groups = {"collectionFailure": [], "interpretationNeeded": [], "confirmedWeakness": []}

    def add(group, code, **proof):
        item = {"code": code, "nextCheck": NEXT.get(code) or auto.CHECKS.get(code) or prices.NEXT.get(code)}
        if not item["nextCheck"]:
            return
        if code=="autoCashReconciliationPending" and code in audit.get("reasonCodes",[]):
            import growth_cash_handoff
            item["nextCheck"]=growth_cash_handoff.pending_text(audit.get("comparisonGaps",{}))
        if code=="periodFinancialsUnreconciled":
            item["nextCheck"]=next((s for s in result.get("nextChecks",[]) if s.startswith("최근 12개월 재구성:")),item["nextCheck"])
        groups[group].append(item | proof)

    documents = (raw.get("originalDocuments") or {}) | (raw.get("materialEventDocuments") or {})
    original_failure = any(d.get("issue") in FILE_ERRORS for d in documents.values()) or any(
        d.get("issue") == "originalMissingOrUnreadable" and
        documents.get(d.get("receipt"), {}).get("issue") != "originalDocumentOutsideCutoff"
        for d in audit.get("receiptBasis", {}).values())
    statement_failure = any(facts.get(k) in FILE_ERRORS for k in ("status", "priorInterimIssue", "eventFlagsIssue")) or raw.get("issue") in FILE_ERRORS
    if original_failure:
        add("collectionFailure", "originalFetchFailed")
    if statement_failure:
        add("collectionFailure", "filingFetchFailed")

    recent = audit.get("receiptBasis", {}).get("recent") or {}
    values = facts.get("recent") or {}
    if (recent.get("source") and recent.get("receipt") == facts.get("recentReceipt")
            and all((recent.get("cashMatch") or {}).get(k) is True and type(values.get(k)) is int for k in DIRECT_CASH)):
        after_investment = values["cfoWon"] - sum(values[k] for k in DIRECT_CASH[1:])
        if after_investment < 0:
            add("confirmedWeakness", "reportedPostInvestmentCashNegative", valueWon=after_investment,
                source=recent["source"], receipt=recent["receipt"], periodEnd=facts["periodEnd"])
    for code in result["reasonCodes"]:
        if code in COLLECTION:
            add("collectionFailure", code)
        elif ((original_failure and code in {"discoveryOriginalsIncomplete", "autoStatementProofMissing"}) or
              (statement_failure and code in {"filingFactsMissing", "discoveryStatementsUnreconciled", "discoveryEventWindowMissing"})):
            continue
        else:
            # A tax stress, unresolved security or absence of documents is not verified fundamental weakness.
            add("interpretationNeeded", code)
    return groups
