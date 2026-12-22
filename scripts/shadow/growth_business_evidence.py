"""Read dated business disclosures without turning backlog or capacity into forecast revenue."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
import re

import growth_filing_notes as notes
import growth_momentum as momentum


MONEY_UNITS = {"원": 1, "천원": 1000, "백만원": 1_000_000, "억원": 100_000_000}
ORDER_FIELDS = {"수주총액", "기납품액", "수주잔고"}
ESTIMATE = re.compile(r"추정|납품예상|예상수량|생산계획|수량및기간을특정짓지|수량이확정되지")
UNDISCLOSED = re.compile(r"영업비밀|기재를생략|공개하지|비공개|기재생략")
CONTRACT = re.compile(r"장기공급계약|공급계약|수주계약|납품계약")


def integer(text):
    s = notes.compact(text)
    if not re.fullmatch(r"(?:0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+)", s):
        return None
    return int(s.replace(",", ""))


def total_label(v):
    return notes.compact(v) in {"합계", "총계", "계"}


def group_tables(rows):
    tables = defaultdict(list)
    for index, kind, cells, table in rows:
        if kind == "row" and table is not None:
            tables[table].append((index, [notes.compact(v) for v in cells]))
    return list(tables.values())


def nearby_unit(rows, first):
    text = " ".join(" ".join(cells) for index, _, cells, _ in rows if first - 4 <= index < first)
    return text


def money_unit(text):
    if not re.search(r"단위\s*[:：]", text) or re.search(r"USD|EUR|JPY|외화|달러", text, re.I):
        return None
    found = set(re.findall(r"(?<![가-힣])(백만원|천원|억원|원)(?![가-힣])", text))
    return (MONEY_UNITS[found.pop()] if len(found) == 1 else None)


def sections(blocks):
    rows = [(i, kind, cells, table) for i, (kind, cells, table) in enumerate(blocks, 1)]
    starts = [i for i, kind, cells, _ in rows if kind == "heading" and re.fullmatch(r"(?:II|Ⅱ)\.사업의내용", notes.compact(" ".join(cells)))]
    ends = [i for i, kind, cells, _ in rows if kind == "heading" and re.fullmatch(r"(?:III|Ⅲ)\.재무에관한사항", notes.compact(" ".join(cells)))]
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        return None
    out = {3: [], 4: []}
    section = None
    for row in rows:
        i, kind, cells, _ = row
        if not starts[0] < i < ends[0]:
            continue
        title = re.match(r"^([1-9])\.", notes.compact(" ".join(cells))) if kind == "heading" else None
        if title:
            section = int(title[1])
        if section in out:
            out[section].append(row)
    return out


def order_region(rows):
    for i, kind, parts, table in rows:
        if kind == "row":
            continue
        text = " ".join(parts)
        compact = notes.compact(text)
        if len(compact) <= 35 and not re.match(r"^[1-9]\.매출", compact) and re.search(r"(?:수주상황|수주현황|수주잔고)$", compact):
            return [r for r in rows if r[0] >= i], True
        if match := re.search(r"(?:[1-9]\.|[가-하]\.)\s*수주\s*(?:상황|현황)", text):
            return [(i, kind, [text[match.start():]], table), *(r for r in rows if r[0] > i)], True
    return rows, False


def order_tables(rows):
    result = []
    for table in group_tables(rows):
        headers = [(j, i, v) for j, (i, v) in enumerate(table) if set(v[-3:]) == ORDER_FIELDS and
                   v[-3:] == ["수주총액", "기납품액", "수주잔고"] and "납기" in v and "품목" in v]
        if len(headers) != 1:
            continue
        j, first, head = headers[0]
        scale = money_unit(nearby_unit(rows, first))
        if not scale:
            continue
        paired = j + 1 < len(table) and table[j+1][1][-6:] == ["수량", "금액"] * 3
        totals = [(i, v) for i, v in table[j+1+paired:] if v and total_label(v[0])]
        if len(totals) != 1:
            continue
        index, v = totals[0]
        if len(v) < (7 if paired else 4):
            continue
        cells = v[-5::2] if paired else v[-3:]
        vals = [integer(s) for s in cells]
        if any(n is None for n in vals) or vals[0] - vals[1] != vals[2] or max(vals) * scale >= 2**53:
            continue
        result.append({"headerBlock": first, "totalBlock": index, "unitWon": scale,
                       "reportedOrderTotalWon": vals[0]*scale, "reportedDeliveredWon": vals[1]*scale,
                       "reportedBacklogWon": vals[2]*scale, "recognizedFutureRevenueVerified": False})
    return result[:4]


def order_evidence(rows):
    region, explicit = order_region(rows)
    tables = order_tables(region)
    relevant = [(i, " ".join(c)) for i, k, c, _ in region if k != "row" and
                (ESTIMATE.search(notes.compact(" ".join(c))) or UNDISCLOSED.search(notes.compact(" ".join(c))) or
                 CONTRACT.search(notes.compact(" ".join(c))))] if explicit or tables else []
    estimated = any(ESTIMATE.search(notes.compact(v)) for _, v in relevant)
    undisclosed = any(UNDISCLOSED.search(notes.compact(v)) for _, v in relevant)
    contract = any(CONTRACT.search(notes.compact(v)) and "체결" in notes.compact(v) for _, v in relevant)
    state = ("estimatedDemandBacklog" if tables and estimated else "reportedBacklogCommitmentUnverified" if tables else
             "contractTermsNotDisclosed" if contract and undisclosed else "contractReportedWithoutVerifiedAmount" if contract else
             "noVerifiedBacklogAmount")
    years = {int(y) for _, v in relevant for y in re.findall(r"(20\d{2})년까지.{0,60}(?:납품예상|추정)", notes.compact(v))}
    return {"state": state, "tables": tables, "periodDeliveryCoverageVerified": False,
            "estimateThroughYear": next(iter(years)) if estimated and len(years) == 1 else None,
            "firmCommitmentVerified": False, "recognizedFutureRevenueVerified": False,
            "qualifiers": [{"block": i, "text": v[:350]} for i, v in relevant[:4]]}


def rate(capacity, actual, printed):
    if capacity is None or actual is None or capacity <= 0 or not 0 <= actual <= capacity:
        return None
    match = re.fullmatch(r"(\d{1,3})(\.\d{1,3})?%", printed)
    if not match:
        return None
    value = Decimal(printed[:-1])
    tolerance = Decimal("0.5") / (10**(len(match[2])-1 if match[2] else 0))
    if abs(Decimal(actual) * 100 / capacity - value) > tolerance:
        return None
    return {"capacity": capacity, "actual": actual, "reportedUtilizationPct": float(value),
            "physicalHeadroomPct": float(round((Decimal(capacity) / actual-1)*100, 2)) if actual else None,
            "noReportedIdleCapacity": actual == capacity, "salesCapacityVerified": False}


def capacity_evidence(rows, period_end):
    results = []
    quarter = {"03-31": "1분기", "06-30": "반기", "09-30": "3분기", "12-31": "사업연도"}.get(period_end[5:])
    for table in group_tables(rows):
        for j, (index, v) in enumerate(table):
            if v[-3:] == ["가동가능시간", "실제가동시간", "평균가동률"]:
                context = notes.compact(" ".join(" ".join(c) for i, _, c, _ in rows if index-15 <= i < index))
                if not quarter or not (quarter in context or "당분기" in context or "당반기" in context):
                    continue
                candidates = [(i, row) for i, row in table[j+1:] if len(row) >= 4]
                totals = [r for r in candidates if total_label(r[1][0])]
                chosen = totals[0] if len(totals) == 1 else candidates[0] if len(candidates) == 1 else None
                if chosen and (item := rate(integer(chosen[1][-3]), integer(chosen[1][-2]), chosen[1][-1])):
                    results.append({"basis": "reportedOperatingHours", "unit": "hours", "sourceBlock": chosen[0],
                                    "headerBlock": index, **item})
            # Product-level capacity/actual/utilization rows under a current-year quantity column.
            if (v[-6:] == ["수량", "금액"] * 3 and j > 0 and len(table[j-1][1]) >= 3 and
                    period_end[:4] in table[j-1][1][2] and
                    re.search(r"(?:천EA|천개)", nearby_unit(rows, table[j-1][0]), re.I)):
                for k in range(j+1, len(table)-2):
                    i, cap = table[k]
                    a, actual = table[k+1]
                    u, utilization = table[k+2]
                    if (len(cap) == 8 and total_label(cap[0]) and cap[1] == "생산능력" and
                            len(actual) == 7 and actual[0] == "생산실적" and utilization and utilization[0] == "가동률" and
                            len(utilization) == 4 and (item := rate(integer(cap[2]), integer(actual[1]), utilization[1]))):
                        results.append({"basis": "reportedProductionQuantity", "unit": "thousandUnits", "sourceBlock": i,
                                        "actualBlock": a, "utilizationBlock": u, "headerBlock": index, **item})
    return results[:4]


def from_original(raw, receipt, scope, period_end, session):
    """Same filed original and report period only. No amount without its printed unit."""
    if (not momentum.receipt_day(receipt) or scope not in {"CFS", "OFS"} or not isinstance(period_end, str) or
            not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period_end) or receipt[:8] >= session.replace("-", "")):
        return None
    try:
        end = date.fromisoformat(period_end)
        if momentum.receipt_day(receipt) < end:
            return None
        documents = (raw or {}).get("originalDocuments") or {}
        if receipt not in documents:
            return {"state": "originalNotCollected", "receipt": receipt, "source": notes.PUBLIC + receipt}
        body = notes.verified_body(documents, receipt)
        parser = notes.Blocks()
        parser.feed(notes.text_bytes(body))
        parser.flush()
    except (OSError, KeyError, ValueError, TypeError):
        return {"state": "originalUnavailable", "receipt": receipt, "source": notes.PUBLIC + receipt}
    region = sections(parser.blocks)
    base = {"receipt": receipt, "source": notes.PUBLIC + receipt, "documentSha256": notes.sha(body),
            "periodEnd": period_end, "financialScope": scope, "capturedOn": session, "businessMetricScopeVerified": False,
            "usedForValuation": False, "forecastRevenueVerified": False}
    if region is None:
        return base | {"state": "businessSectionNotLocated"}
    order = order_evidence(region[4])
    capacity = capacity_evidence(region[3], period_end)
    return base | {"state": "observed" if capacity or order["state"] != "noVerifiedBacklogAmount" else "noVerifiedQuantitativeEvidence",
                   "orders": order, "capacity": capacity}


def retain(prior, current, facts, session):
    if (not current or current.get("state") not in {"originalNotCollected", "originalUnavailable"} or not isinstance(prior, dict) or
            prior.get("state") not in {"observed", "noVerifiedQuantitativeEvidence", "businessSectionNotLocated"} or
            prior.get("receipt") != facts.get("recentReceipt") or prior.get("periodEnd") != facts.get("periodEnd") or
            prior.get("financialScope") != facts.get("scope") or prior.get("source") != notes.PUBLIC + current["receipt"] or
            prior.get("usedForValuation") is not False or prior.get("forecastRevenueVerified") is not False or
            not re.fullmatch(r"[0-9a-f]{64}", prior.get("documentSha256") or "") or
            not re.fullmatch(r"\d{4}-\d{2}-\d{2}", prior.get("capturedOn") or "") or prior["capturedOn"] > session):
        return current
    return {k: v for k, v in prior.items() if k != "recentBusinessNotices"} | {
        "carriedForward": True, "currentOriginalState": current["state"]}


def assess(thesis, evidence):
    req = thesis.get("businessPriceRequirement") or {}
    evidence = evidence or {}
    order = evidence.get("orders") or {}
    capacity = evidence.get("capacity") or []
    order_state = order.get("state", "notCollected")
    next_checks = []
    if order_state == "estimatedDemandBacklog":
        next_checks.append("추정 수주를 확정 발주·연도별 납품·매출 인식으로 대조.")
    elif order_state == "contractTermsNotDisclosed":
        next_checks.append("장기 공급계약의 확정 물량·금액·연도별 매출 인식 근거가 공개되는지 확인.")
    elif order_state == "reportedBacklogCommitmentUnverified":
        next_checks.append("수주잔고의 취소·변경 조건, 납기 및 연도별 실제 매출 인식 확인.")
    else:
        next_checks.append("사업 부문별 확정 수주, 반복 구매 또는 검증 가능한 연간 매출 전망 확보.")
    if any(c.get("noReportedIdleCapacity") is True for c in capacity):
        next_checks.append("보고 설비의 유휴 여력이 없어 추가 증설의 가동 시점, 제품 구성·판매단가 개선 근거 확인.")
    elif capacity:
        next_checks.append("보고 가동 여력을 실제 판매량·단가·제품 구성 및 투자 후 현금과 대조.")
    else:
        next_checks.append("생산능력·실제 가동률 또는 서비스 처리 능력의 비교 단위 확보.")
    if evidence.get("recentBusinessNotices"):
        next_checks.append("최근 사업 관련 공시의 원문 금액·대상 기간·조건 확인(제목만으로 승인하지 않음).")
    base = {"usedForValuation": False, "forecastVerified": False, "orderEvidenceState": order_state,
            "capacityEvidenceCount": len(capacity), "annualSalesCoverageVerified": False, "nextEvidence": next_checks}
    if req.get("basis") != "reviewedBaseToTrailingSalesConditional":
        return base | {"state": "valuationBasisPending"}
    growth = (thesis.get("reportedGrowthDrivers") or {}).get("operating") or {}
    current, prior = growth.get("currentSalesWon"), growth.get("priorSalesWon")
    observed = (int((Decimal(current)/prior-1)*10000) if type(current) is int and type(prior) is int and prior > 0 else None)
    scenarios = []
    for row in req.get("rows", []):
        required = row["requiredAnnualSalesGrowthBps"]
        scenarios.append({"multiple": row["multiple"], "requiredAnnualSalesGrowthBps": required,
                          "observedYtdSalesGrowthBps": observed,
                          "observedComparison": "notComparable" if observed is None else "belowRequired" if observed < required else "atOrAboveRequired",
                          "requiredTerminalSalesIncreaseWon": row["requiredTerminalSalesAtSameConversionWon"]-req["trailingSalesWon"]})
    return base | {"state": "forwardRevenueEvidenceInsufficient", "requiredGrowthScenarios": scenarios}
