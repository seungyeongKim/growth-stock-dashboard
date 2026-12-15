"""Queue new screen candidates and keep document observations separate from approvals."""

from datetime import date

import growth_review_prices as review


DAILY_LIMIT = 8
MAX_SCAN_DAYS = 10
MAX_FEED_ROWS = 20
TOPICS = {
    "earnings": "일회성 매출·처분·평가손익의 금액, 귀속 기간과 세후 주주 귀속 효과를 원문과 대조.",
    "scope": "합병·인수·연결 범위 변동 전후의 비교 손익과 현금을 대조.",
    "dilution": "미행사 옵션·전환증권의 기말 잔액, 최저 전환가와 현금 상환액을 원문과 대조.",
}


def plan(scan, history, pinned, when, policy, engine):
    result = {"status": "scanUnavailable", "screenedAt": None, "eligible": 0,
              "selected": {}, "available": {}, "deferred": 0, "lastAttempted": {}}
    try:
        checked = engine.local(scan["updatedAt"])
        result["screenedAt"] = checked.isoformat()
        if checked > when or (when.date() - checked.date()).days > MAX_SCAN_DAYS:
            return result | {"status": "scanNotCurrent"}
        tracks = scan["tracks"]
        lookup = {}
        for priority, track in enumerate(policy["entryTracks"]):
            items = tracks[track]["items"]
            if not isinstance(items, list) or len(items) > 20:
                return result
            for row in items:
                code, name, rank = (row[k] for k in ("code", "name", "rank"))
                if (not engine.CODE.fullmatch(code) or not isinstance(name, str) or not name.strip()
                    or row.get("track") != track or not engine.integer(rank, 1) or rank > 20
                    or row.get("market") not in {"KOSPI", "KOSDAQ"}):
                    return result
                if code in pinned:
                    continue
                record = {"name": name, "track": track, "rank": rank, "newInTop": row.get("newInTop") is True}
                earlier = lookup.get(code)
                if not earlier or (rank, priority) < (earlier[0]["rank"], earlier[1]):
                    lookup[code] = record | {"newInTop": record["newInTop"] or bool(earlier and earlier[0]["newInTop"])}, priority
                elif record["newInTop"]:
                    earlier[0]["newInTop"] = True
        last = {}
        if isinstance(history, dict):
            for code in lookup.keys() & history.keys():
                try:
                    tried = date.fromisoformat(history[code])
                except (ValueError, TypeError):
                    continue
                if tried <= when.date():
                    last[code] = tried.isoformat()
        limit = min(DAILY_LIMIT, max(0, MAX_FEED_ROWS - len(pinned)))
        order = sorted(lookup, key=lambda c: (0 if lookup[c][0]["newInTop"] and c not in last else 1,
                                            last.get(c, ""), lookup[c][0]["rank"], lookup[c][1], c))
        return {"status": "ready", "screenedAt": result["screenedAt"], "eligible": len(lookup),
                "selected": {c: lookup[c][0] for c in order[:limit]}, "available": {c: lookup[c][0] for c in order},
                "deferred": max(0, len(lookup) - limit),
                "lastAttempted": last}
    except (KeyError, TypeError, ValueError, AttributeError):
        return result


def filing_draft(row, facts, raw, when, filings):
    """Publish source receipts and observed gaps, not conclusions inferred from silence."""
    metrics = row.get("metrics") or {}
    receipts = sorted({metrics[k] for k in ("annualReceipt", "recentReceipt")
                       if review.RECEIPT.fullmatch(metrics.get(k) or "")})
    event_rows = (facts or {}).get("eventFlags")
    originals, events = {}, {}
    if raw and not raw.get("issue") and receipts and metrics.get("scope") in {"CFS", "OFS"}:
        originals = filings.notes.read_notes(raw.get("originalDocuments"), receipts, metrics["scope"])
        events = filings.notes.new_events(raw.get("materialEventDocuments"), event_rows or [],
                                         metrics["scope"], when.strftime("%Y%m%d"))
    captured = originals.get("documents", []) + events.get("observed", [])
    findings = originals.get("findings", []) + [f for doc in events.get("observed", []) for f in doc["findings"]]
    topics = sorted({f["category"] for f in findings if f["requiresResolution"] and f["category"] in TOPICS})
    gaps = originals.get("gaps", {}) | events.get("gaps", {})
    deferred = {r: "originalDocumentOutsideCutoff" if r[:8] >= when.strftime("%Y%m%d") else "eventReviewLimit"
                for r in events.get("notOpened", [])}
    deferred.update({r: issue for r, issue in gaps.items() if issue == "originalDocumentOutsideCutoff"})
    missing = sorted(gaps.keys() - deferred.keys())
    archives = ((raw or {}).get("originalDocuments") or {}) | ((raw or {}).get("materialEventDocuments") or {})
    diagnostics = {r: {"issue": issue, "sourceAttempts": archives.get(r, {}).get("sourceAttempts", [])}
                   for r, issue in sorted(gaps.items()) if r not in deferred}
    diagnostics.update({r: {"issue": issue} for r, issue in sorted(deferred.items())})
    diagnostics.update({r: {"status": "recoveredViaAlternate", "sourceAttempts": item["sourceAttempts"]}
                        for r, item in archives.items() if r not in diagnostics and len(item.get("sourceAttempts", [])) > 1})
    truncated = {d["receipt"]: d["truncatedActionable"] for d in captured if d["truncatedActionable"]}
    for receipt, topics_limited in truncated.items():
        diagnostics.setdefault(receipt, {})["reviewLimitTopics"] = topics_limited
    reasons, checks = [], []
    if row.get("financialStatus") == "financialPass":
        if not facts or not facts.get("ttm"):
            reasons.append("discoveryStatementsUnreconciled")
            checks.append("연간·최근 분기·전년 동기 재무제표의 접수번호와 연결/별도 범위를 대조.")
        if originals.get("status") != "notesForReview" or missing or deferred or truncated:
            reasons.append("discoveryOriginalsIncomplete")
            if missing or not captured:
                checks.append("실제로 누락된 정기·후속 공시 원문을 다시 확보.")
            if deferred:
                checks.append("기준시점 또는 읽기 한도로 미검토한 후속 공시를 다음 검토에서 확인.")
            if truncated:
                checks.append("확보된 원문에서 자동 검토 한도를 넘은 주석 항목을 추가 대조.")
            if originals.get("status") != "notesForReview" and not (missing or deferred or truncated or not captured):
                checks.append("확보된 원문에서 해당 회계 범위의 재무 주석을 확인.")
        if topics:
            reasons.append("discoveryUnresolvedNotes")
            checks.extend(TOPICS[t] for t in topics)
        if event_rows is None:
            reasons.append("discoveryEventWindowMissing")
            checks.append("최근 정기보고서 이후 자본·범위 변경 공시의 전체 페이지와 정정을 확인.")
        elif event_rows:
            reasons.append("discoveryUnresolvedEvents")
            checks.append("후속 주요공시의 발행·정정·상환 효력을 확인.")
    else:
        reasons.append("discoveryScreenNotCurrent")
        checks.append("최근 분기 수익성, 매출 성장 및 비교 범위가 지금도 선별 기준을 충족하는지 확인.")
    sources = (facts or {}).get("sources") or [filings.PUBLIC_DOC + r for r in receipts]
    sources = list(dict.fromkeys([*sources, *(x["source"] for x in (event_rows or []))]))[:8]
    return {
        "reasonCodes": reasons, "nextChecks": checks, "sources": sources,
        "originalReceipts": sorted({d["receipt"] for d in captured}),
        "missingOriginalReceipts": missing, "deferredOriginalReceipts": sorted(deferred),
        "originalDiagnostics": diagnostics, "topics": topics,
        "statementStatus": (facts or {}).get("status", "reconciled" if (facts or {}).get("ttm") else "notCollected"),
        "documentHashes": {d["receipt"]: d["documentSha256"] for d in captured},
        "actionableFindingIds": sorted({f["id"] for f in findings if f["requiresResolution"]}),
    }


def result_for(draft, facts, candidate_review, quote, when, policy, engine):
    if candidate_review and candidate_review.get("status") == "reviewed":
        authorization = (not any(c in draft["reasonCodes"] for c in (
                         "discoveryOriginalsIncomplete", "discoveryStatementsUnreconciled",
                         "discoveryEventWindowMissing", "discoveryScreenNotCurrent"))
                         and candidate_review.get("reviewedDocumentHashes") == draft["documentHashes"]
                         and candidate_review.get("reviewedActionableFindings") == draft["actionableFindingIds"])
        if authorization:
            result = review.evaluate(facts, candidate_review, quote, when, policy, engine)
            if result["status"] == "calculated":
                return result
        else:
            result = review.held(["issuerReviewIncomplete"], extra=["실제 읽은 원문 해시와 검토 항목을 대조."])
    else:
        result = review.evaluate(facts or {}, None, quote, when, policy, engine)
    result["reasonCodes"] = list(dict.fromkeys([*draft["reasonCodes"], *result["reasonCodes"]]))
    result["nextChecks"] = list(dict.fromkeys([*draft["nextChecks"], *result["nextChecks"]]))
    result["sources"] = list(dict.fromkeys([*draft["sources"], *result.get("sources", [])]))
    if not draft["reasonCodes"]:
        result["finding"] = "원문 확보는 정상 이익·현금·희석의 확인 완료를 뜻하지 않습니다."
    return result
