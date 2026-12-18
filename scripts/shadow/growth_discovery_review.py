"""Queue new screen candidates and keep document observations separate from approvals."""

from datetime import date

import growth_review_prices as review
import growth_note_progress as progress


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


def filing_draft(row, facts, raw, when, filings, *, checkpoint=None):
    """Publish source receipts and observed gaps, not conclusions inferred from silence."""
    metrics, facts, raw = row.get("metrics") or {}, facts or {}, raw or {}
    names = ("annualReceipt", "recentReceipt", "priorPeriodReceipt") if facts.get("hasInterim") else ("annualReceipt", "recentReceipt")
    receipts = {facts.get(k) or metrics.get(k) for k in names}
    event_rows = (facts or {}).get("eventFlags")
    regular = {r for r in receipts if isinstance(r, str) and review.RECEIPT.fullmatch(r)}
    events = {r["receipt"] for r in (event_rows or [])}
    scope = facts.get("scope") or metrics.get("scope")
    archives = (raw.get("originalDocuments") or {}) | (raw.get("materialEventDocuments") or {})
    saved = (checkpoint or {}).get("documents", {})
    gaps, deferred, hashes, findings, incomplete, truncated, retained = {}, {}, {}, {}, {}, {}, []
    for receipt in sorted(regular | events):
        if receipt[:8] >= when.strftime("%Y%m%d"):
            deferred[receipt] = "originalDocumentOutsideCutoff"
            continue
        if scope not in {"CFS", "OFS"}:
            continue
        if receipt not in archives and receipt not in regular:
            old = saved.get(receipt)
            decisions = progress.retained_event(old, receipt, scope, when.date().isoformat())
            if decisions is None:
                deferred[receipt] = "eventReviewLimit"
                continue
            digest = old["documentSha256"]
            retained.append(receipt)
        else:
            try:
                doc = filings.notes.inspect_item(archives, receipt, scope, include_actionable_index=True)
            except (OSError, ValueError, TypeError) as error:
                gaps[receipt] = str(error)
                continue
            digest = doc["documentSha256"]
            work = progress.review_index(doc, saved.get(receipt), when.date().isoformat())
            decisions = work["decisions"]
            if not work["indexComplete"]:
                incomplete[receipt] = "indexingPending"
                truncated[receipt] = doc["truncatedActionable"]
            elif receipt in regular and not doc["statementNotesLocated"]:
                incomplete[receipt] = "statementNotesNotLocated"
        hashes[receipt] = digest
        for item in decisions:
            findings[item["id"]] = {**item, "receipt": receipt, "source": filings.PUBLIC_DOC + receipt,
                                    "documentSha256": digest}
    # Source and semantic progress are independent. A completed index can still be entirely unresolved.
    topics = sorted({f["category"] for f in findings.values() if f["decision"] == "requiresEvidence"} |
                    {topic for limited in truncated.values() for topic in limited if topic in TOPICS})
    missing = sorted(gaps)
    diagnostics = {r: {"issue": issue, "sourceAttempts": archives.get(r, {}).get("sourceAttempts", [])}
                   for r, issue in sorted(gaps.items()) if r not in deferred}
    diagnostics.update({r: {"issue": issue} for r, issue in sorted(deferred.items())})
    diagnostics.update({r: {"status": "previouslyVerifiedReceipt"} for r in retained})
    diagnostics.update({r: {"status": "recoveredViaAlternate", "sourceAttempts": item["sourceAttempts"]}
                        for r, item in archives.items() if r not in diagnostics and len(item.get("sourceAttempts", [])) > 1})
    for receipt, topics_limited in truncated.items():
        diagnostics.setdefault(receipt, {})["reviewLimitTopics"] = topics_limited
    reasons, checks = [], []
    if row.get("financialStatus") == "financialPass":
        if not facts or not facts.get("ttm"):
            reasons.append("discoveryStatementsUnreconciled")
            checks.append("연간·최근 분기·전년 동기 재무제표의 접수번호와 연결/별도 범위를 대조.")
        if regular != receipts or not regular or regular - hashes.keys() or missing or deferred or incomplete:
            reasons.append("discoveryOriginalsIncomplete")
            if missing or not hashes:
                checks.append("실제로 누락된 정기·후속 공시 원문을 다시 확보.")
            if deferred:
                checks.append("기준시점 또는 읽기 한도로 미검토한 후속 공시를 다음 검토에서 확인.")
            if truncated:
                checks.append("확보된 원문에서 자동 검토 한도를 넘은 주석 항목을 추가 대조.")
            if incomplete and not truncated and not (missing or deferred or not hashes):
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
        "originalReceipts": sorted(hashes),
        "missingOriginalReceipts": missing, "deferredOriginalReceipts": sorted(deferred),
        "originalDiagnostics": diagnostics, "topics": topics,
        "statementStatus": (facts or {}).get("status", "reconciled" if (facts or {}).get("ttm") else "notCollected"),
        "documentHashes": hashes,
        "actionableFindingIds": sorted(findings),
        "findingRequirements": {fid: f for fid, f in findings.items() if f["decision"] == "requiresEvidence"},
        "manifestCoverage": {"sourceCount": len(hashes), "indexPending": incomplete, "retainedEvents": retained,
                             "automaticallyResolvedCount": sum(f["decision"] != "requiresEvidence" for f in findings.values()),
                             "interpretationPendingCount": sum(f["decision"] == "requiresEvidence" for f in findings.values())},
    }


def bound_resolutions(draft, candidate_review, engine):
    pending = draft["findingRequirements"]
    resolutions = candidate_review.get("findingResolutions", {})
    if not isinstance(resolutions, dict) or set(resolutions) != set(pending):
        return False
    links = candidate_review.get("sources")
    effects = candidate_review.get("earningsAdjustments")
    instruments = candidate_review.get("capitalInstruments")
    if not isinstance(links, list) or not isinstance(effects, dict) or not isinstance(instruments, dict):
        return False
    for fid, finding in pending.items():
        r = resolutions[fid]
        if (not isinstance(r, dict) or any(r.get(k) != finding[k] for k in ("receipt", "documentSha256", "category")) or
                not isinstance(r.get("rationale"), str) or not r["rationale"].strip() or
                not isinstance(r.get("evidenceSources"), list) or finding["source"] not in r["evidenceSources"] or
                not all(isinstance(link, str) and link in links and engine.official(link) for link in r["evidenceSources"])):
            return False
        treatment = r.get("treatment")
        if treatment == "earningsAdjustment" and finding["category"] == "earnings":
            key = r.get("effectId")
            effect = effects.get(key) if isinstance(key, str) else None
            if not isinstance(effect, dict) or finding["source"] not in (effect.get("sources") or []):
                return False
        elif treatment == "capitalInstrument" and finding["category"] == "dilution":
            key = r.get("instrumentId")
            term = instruments.get(key) if isinstance(key, str) else None
            if not isinstance(term, dict) or finding["source"] not in (term.get("sources") or []):
                return False
        elif treatment == "reconciledNoImpact":
            # This is an explicit external adjudication, not an automatic keyword clearance.
            expected = {"earnings": "noOwnerEarningsEffect", "scope": "noComparableScopeEffect", "dilution": "noParentShareEffect"}
            if r.get("basis") != expected.get(finding["category"]):
                return False
        elif not (treatment == "scopeReconciled" and finding["category"] == "scope" and r.get("basis") == "periodsReconciled"):
            return False
    return True


def result_for(draft, facts, candidate_review, quote, when, policy, engine):
    if candidate_review and candidate_review.get("status") == "reviewed":
        authorization = (not any(c in draft["reasonCodes"] for c in (
                         "discoveryOriginalsIncomplete", "discoveryStatementsUnreconciled",
                         "discoveryEventWindowMissing", "discoveryScreenNotCurrent"))
                         and candidate_review.get("reviewedDocumentHashes") == draft["documentHashes"]
                         and candidate_review.get("reviewedActionableFindings") == draft["actionableFindingIds"]
                         and bound_resolutions(draft, candidate_review, engine))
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
