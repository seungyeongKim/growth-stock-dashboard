"""Read dated business disclosures without turning backlog or capacity into forecast revenue."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
import re

import growth_filing_notes as notes
import growth_momentum as momentum


MONEY_UNITS = {"원": 1, "천원": 1000, "백만원": 1_000_000, "억원": 100_000_000}
ROLLFORWARD_FIELDS = ["기초수주잔액", "신규증감", "기납품액", "기말수주잔고"]
ESTIMATE = re.compile(r"추정|납품예상|예상수량|생산계획|수량및기간을특정짓지|수량이확정되지")
UNDISCLOSED = re.compile(r"영업비밀|기재를생략|공개하지|비공개|기재생략")
CONTRACT = re.compile(r"장기공급계약|공급계약|수주계약|납품계약")


def integer(text):
    s = notes.compact(text)
    if not re.fullmatch(r"(?:0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+)", s):
        return None
    return int(s.replace(",", ""))


def signed(text):
    text = notes.compact(text)
    if text.startswith("-"):
        n = integer(text[1:])
        return -n if n is not None else None
    return integer(text)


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
        if match := re.search(r"(?:[1-9][.)]|[가-하]\.)\s*수주\s*(?:상황|현황)", text):
            return [(i, kind, [text[match.start():]], table), *(r for r in rows if r[0] > i)], True
    return rows, False


def order_tables(rows):
    result = []
    for table in group_tables(rows):
        headers = [(j, i, v) for j, (i, v) in enumerate(table) if "납기" in v and "품목" in v and
                   (v[-3:] == ["수주총액", "기납품액", "수주잔고"] or v[-4:] == ROLLFORWARD_FIELDS)]
        if len(headers) != 1:
            continue
        j, first, head = headers[0]
        roll = head[-4:] == ROLLFORWARD_FIELDS
        fields = 4 if roll else 3
        scale = money_unit(nearby_unit(rows, first))
        if not scale:
            continue
        paired = j + 1 < len(table) and table[j+1][1][-2*fields:] == ["수량", "금액"] * fields
        totals = [(i, v) for i, v in table[j+1+paired:] if v and total_label(v[0])]
        if len(totals) != 1:
            continue
        index, v = totals[0]
        if len(v) < (2*fields+1 if paired else fields+1):
            continue
        cells = v[-(2*fields-1)::2] if paired else v[-fields:]
        vals = [signed(s) if roll else integer(s) for s in cells]
        if any(n is None for n in vals) or max(map(abs, vals))*scale >= 2**53:
            continue
        common = {"headerBlock": first, "totalBlock": index, "unitWon": scale, "recognizedFutureRevenueVerified": False}
        if roll:
            opening, additions, delivered, ending = vals
            if min(opening, ending) < 0 or delivered > 0 or opening + additions + delivered != ending:
                continue
            result.append(common | {"basis": "reportedBacklogRollforward", "reportedOpeningBacklogWon": opening*scale,
                                    "reportedNetAdditionsWon": additions*scale, "reportedDeliveryReductionWon": -delivered*scale,
                                    "reportedBacklogWon": ending*scale, "newFirmOrdersVerified": False})
        elif vals[0] - vals[1] == vals[2]:
            result.append(common | {"basis": "reportedCumulativeOrders", "reportedOrderTotalWon": vals[0]*scale,
                                    "reportedDeliveredWon": vals[1]*scale, "reportedBacklogWon": vals[2]*scale})
    return result[:4]


def order_evidence(rows):
    region, explicit = order_region(rows)
    tables = order_tables(region)
    relevant = [(i, " ".join(c)) for i, k, c, _ in region if (k != "row" or re.match(r"^(?:주\)|\(주|주\d)", notes.compact(c[0]))) and
                (ESTIMATE.search(notes.compact(" ".join(c))) or UNDISCLOSED.search(notes.compact(" ".join(c))) or
                 CONTRACT.search(notes.compact(" ".join(c))) or re.search(r"단기발주|단납기|수주현황은작성하지|수주잔고는의미가없|해당사항없음|환율변동|기납품액은실제매출", notes.compact(" ".join(c))))] if explicit or tables else []
    estimated = any(ESTIMATE.search(notes.compact(v)) for _, v in relevant)
    undisclosed = any(UNDISCLOSED.search(notes.compact(v)) for _, v in relevant)
    contract = any(CONTRACT.search(notes.compact(v)) and "체결" in notes.compact(v) for _, v in relevant)
    short_cycle = any(re.search(r"단기발주|단납기|수주현황은작성하지|수주잔고는의미가없", notes.compact(v)) for _, v in relevant)
    not_applicable = any("해당사항없음" in notes.compact(v) for _, v in relevant)
    state = ("estimatedDemandBacklog" if tables and estimated else "reportedBacklogCommitmentUnverified" if tables else
             "shortCycleOrdersReported" if short_cycle else "contractTermsNotDisclosed" if contract and undisclosed else
             "contractReportedWithoutVerifiedAmount" if contract else "backlogReportedNotApplicable" if not_applicable else
             "noVerifiedBacklogAmount")
    years = {int(y) for _, v in relevant for y in re.findall(r"(20\d{2})년까지.{0,60}(?:납품예상|추정)", notes.compact(v))}
    lead = {(int(a), int(b)) for _, v in relevant for a, b in re.findall(r"(\d{1,2})주(?:에서|~|내지)(\d{1,2})주", notes.compact(v))
            if 0 < int(a) <= int(b) <= 52 and "주문" in notes.compact(v)}
    return {"state": state, "tables": tables, "periodDeliveryCoverageVerified": False,
            "estimateThroughYear": next(iter(years)) if estimated and len(years) == 1 else None,
            "reportedOrderLeadTimeWeeks": list(next(iter(lead))) if short_cycle and len(lead) == 1 else None,
            "firmCommitmentVerified": False, "recognizedFutureRevenueVerified": False,
            "qualifiers": [{"block": i, "text": v[:350]} for i, v in relevant[:4]]}


def rate(capacity, actual, printed):
    if capacity is None or actual is None or capacity <= 0 or actual < 0:
        return None
    match = re.fullmatch(r"(\d{1,3})(\.\d{1,3})?%", printed)
    if not match:
        return None
    value = Decimal(printed[:-1])
    tolerance = Decimal("0.5") / (10**(len(match[2])-1 if match[2] else 0))
    calculated = Decimal(actual) * 100 / capacity
    difference = abs(calculated - value)
    if difference > tolerance + Decimal("0.01"):
        return None
    return {"capacity": capacity, "actual": actual, "reportedUtilizationPct": float(value),
            "calculatedUtilizationPct": float(round(calculated, 4)),
            "rateReconciliation": "withinDisplayRounding" if difference <= tolerance else "smallReportedDifference",
            "physicalHeadroomPct": float(max(0, round((Decimal(capacity) / actual-1)*100, 2))) if actual else None,
            "noReportedIdleCapacity": actual >= capacity, "aboveRatedCapacity": actual > capacity,
            "salesCapacityVerified": False}


def quantity(text):
    if match := re.fullmatch(r"([0-9,]+)(천BHP|BHP|대|Ton|톤|kg|매|개)", text, re.I):
        n = integer(match[1])
        return (n, match[2].lower()) if n is not None else None
    return None


def capacity_evidence(rows, period_end):
    results = []
    quarter = {"03-31": "1분기", "06-30": "반기", "09-30": "3분기", "12-31": "사업연도"}.get(period_end[5:])
    for table in group_tables(rows):
        for j, (index, v) in enumerate(table):
            context = notes.compact(" ".join(" ".join(c) for i, _, c, _ in rows if index-15 <= i < index))
            current_period = bool(quarter and (quarter in context or "당분기" in context or "당반기" in context))
            if v[-3:] == ["가동가능시간", "실제가동시간", "평균가동률"]:
                if not current_period:
                    continue
                candidates = [(i, row) for i, row in table[j+1:] if len(row) >= 4]
                totals = [r for r in candidates if total_label(r[1][0])]
                chosen = totals[0] if len(totals) == 1 else candidates[0] if len(candidates) == 1 else None
                if chosen and (item := rate(integer(chosen[1][-3]), integer(chosen[1][-2]), chosen[1][-1])):
                    results.append({"basis": "reportedOperatingHours", "unit": "hours", "sourceBlock": chosen[0],
                                    "headerBlock": index, **item})
            if v[-3:] == ["생산능력", "생산실적", "가동률"] and current_period:
                for i, row in table[j+1:]:
                    if len(row) < 4:
                        continue
                    cap, real = quantity(row[-3]), quantity(row[-2])
                    if cap and real and cap[1] == real[1] and (item := rate(cap[0], real[0], row[-1])):
                        results.append({"basis": "reportedProductPhysicalCapacity", "unit": cap[1],
                                        "label": " ".join(row[:-3]), "sourceBlock": i, "headerBlock": index, **item})
            if v[-3:] == ["당분기생산가능수량", "당분기실제생산수량", "당분기평균가동률"]:
                unit = nearby_unit(rows, index)
                if not re.search(r"단위\s*[:：]\s*매\s*,\s*%", unit):
                    continue
                for i, row in table[j+1:]:
                    if len(row) == 4 and (item := rate(integer(row[1]), integer(row[2]), row[3] if row[3].endswith("%") else row[3]+"%")):
                        results.append({"basis": "reportedProductPhysicalCapacity", "unit": "sheets", "label": row[0],
                                        "sourceBlock": i, "headerBlock": index, **item})
            if v[-6:] == ["생산실적", "생산능력"] * 3 and j > 0 and quarter and quarter in "".join(table[j-1][1]):
                scale = money_unit(nearby_unit(rows, table[j-1][0]))
                totals = [(i,r) for i,r in table[j+1:] if len(r) == 7 and total_label(r[0])]
                if scale and len(totals) == 1:
                    i, r = totals[0]
                    actual, cap = integer(r[1]), integer(r[2])
                    if cap and actual is not None:
                        results.append({"basis": "reportedProductionValue", "unit": "won", "sourceBlock": i,
                                        "headerBlock": index, "capacity": cap*scale, "actual": actual*scale,
                                        "productionValueToCapacityPct": float(round(Decimal(actual)*100/cap, 2)),
                                        "salesCapacityVerified": False})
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


def investment_evidence(rows, period_end):
    results = []
    for table in group_tables(rows):
        for j, (index, v) in enumerate(table):
            if v[-3:] != ["총투자액", "기투자액(당분기분)", "향후투자액"] or "투자기간" not in v:
                continue
            context = nearby_unit(rows, index)
            y,m,d = period_end.split("-")
            if not re.search(fr"{y}\s*년\s*0?{int(m)}\s*월\s*0?{int(d)}\s*일", context):
                continue
            scale = money_unit(context)
            totals = [(i,r) for i,r in table[j+1:] if len(r) == 4 and total_label(r[0])]
            if not scale or len(totals) != 1:
                continue
            i, row = totals[0]
            spent = re.fullmatch(r"([\d,]+)\(([\d,]+)\)", row[2])
            if not spent:
                continue
            total, invested, quarter, remaining = integer(row[1]), integer(spent[1]), integer(spent[2]), integer(row[3])
            if any(n is None for n in (total, invested, quarter, remaining)) or quarter > invested or total != invested + remaining:
                continue
            projects = []
            for p, r in table[j+1:]:
                if len(r) >= 9 and "생산능력증가" in r[-4] and re.fullmatch(r"'\d{2}\.\d{2}~'\d{2}\.\d{2}", r[-6]):
                    projects.append({"block": p, "entity": r[1], "reportedInvestmentPeriod": r[-6], "purpose": r[-4]})
            if projects:
                results.append({"sourceBlock": i, "reportedTotalInvestmentWon": total*scale, "reportedInvestedWon": invested*scale,
                                "reportedQuarterInvestmentWon": quarter*scale, "reportedRemainingInvestmentWon": remaining*scale,
                                "projects": projects[:4], "completionVerified": False, "incrementalSalesVerified": False})
    return results[:2]


def sales_mix(rows, period_end, sales_won):
    """Only use a current-period table whose total ties to the filed financial sales."""
    if type(sales_won) is not int or sales_won <= 0:
        return None
    quarter = {"03-31": "1분기", "06-30": "반기", "09-30": "3분기"}.get(period_end[5:])
    if not quarter:
        return None
    verified = []
    for table in group_tables(rows):
        for j, (index, v) in enumerate(table):
            group = v[:3] == ["사업부문", "매출유형", "구분"] and len(v) == 6
            product = (v[:2] == ["매출유형", "품목"] and len(v) == 5 or
                       v[:3] == ["사업부문", "매출유형", "품목"] and len(v) == 6)
            if not (group or product) or quarter not in v[-3] or "전분기" in v[-3]:
                continue
            scale = money_unit(nearby_unit(rows, index))
            totals = [(i,r) for i,r in table[j+1:] if len(r) == 4 and total_label(r[0])]
            if not scale or len(totals) != 1:
                continue
            subtotal, closing = totals[0]
            total = integer(closing[-3])
            if not total or abs(total*scale-sales_won) > scale/2:
                continue
            parts, label = [], None
            for i,r in table[j+1:]:
                if i >= subtotal:
                    break
                if group:
                    if len(r) == 6:
                        label = r[0]
                    if len(r) != 4 or r[0] != "소계" or not label:
                        continue
                else:
                    if len(r) < 4 or r[0] == "소계":
                        continue
                    label = r[-4]
                n = integer(r[-3])
                if n is None or not label:
                    parts = []
                    break
                parts.append({"label": label, "reportedSalesWon": n*scale, "sourceBlock": i})
            if (not parts or len(parts) > 20 or len({p["label"] for p in parts}) != len(parts) or
                    sum(p["reportedSalesWon"] for p in parts) != total*scale):
                continue
            verified.append({"basis": "reconciledReportedSegmentSales" if group else "reconciledReportedProductSales",
                             "reportedTotalSalesWon": total*scale, "financialSalesWon": sales_won,
                             "unitWon": scale, "headerBlock": index, "totalBlock": subtotal,
                             "parts": [p | {"sharePct": float(round(Decimal(p["reportedSalesWon"])*100/(total*scale), 2))} for p in parts],
                             "futureSalesVerified": False})
    return verified[0] if len(verified) == 1 else None


def from_original(raw, receipt, scope, period_end, session, *, sales_won=None):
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
    investments = investment_evidence(region[3], period_end)
    mix = sales_mix(region[4], period_end, sales_won)
    qualifiers = [{"block": i, "text": " ".join(c)[:400]} for i, k, c, _ in region[3] if k != "row" and
                  re.search(r"생산능력을일률적으로표시하기가어렵|가동률정보기재를생략|생산능력확대.*생산시설을증설|생산능력및가동률정보기재를생략", notes.compact(" ".join(c)))]
    return base | {"state": "observed" if capacity or investments or mix or qualifiers or order["state"] != "noVerifiedBacklogAmount" else "noVerifiedQuantitativeEvidence",
                   "orders": order, "capacity": capacity, "capacityQualifiers": qualifiers[:4], "investmentPlans": investments} | (
                       {"salesMix": mix} if mix else {})


def compare_sales_mix(raw, facts, current, session):
    if not raw or not current or current.get("carriedForward") or not current.get("salesMix") or facts.get("hasInterim") is not True:
        return None
    prior, direct = facts.get("prior") or {}, facts.get("directPrior") or {}
    sales = prior.get("salesWon")
    if type(sales) is not int or sales != direct.get("salesWon") or sales <= 0:
        return None
    period = date.fromisoformat(facts["periodEnd"])
    previous = from_original(raw, facts.get("priorPeriodReceipt"), facts.get("scope"), period.replace(year=period.year-1).isoformat(),
                             session, sales_won=sales)
    if not previous or not previous.get("salesMix") or previous["salesMix"]["basis"] != current["salesMix"]["basis"]:
        return None
    old = {p["label"]: p["reportedSalesWon"] for p in previous["salesMix"]["parts"]}
    new = {p["label"]: p["reportedSalesWon"] for p in current["salesMix"]["parts"]}
    if old.keys() != new.keys():
        return None
    return {"basis": "reportedSameLabelAndPeriodSalesMix", "priorReceipt": previous["receipt"], "priorDocumentSha256": previous["documentSha256"],
            "priorPeriodEnd": previous["periodEnd"], "sameBusinessCompositionVerified": False, "futureSalesVerified": False,
            "parts": [{"label": label, "priorSalesWon": old[label], "currentSalesWon": new[label],
                       "changeWon": new[label]-old[label]} for label in sorted(new)]}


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
    elif order_state == "shortCycleOrdersReported":
        next_checks.append("단기 발주형 사업은 동일 고객의 반복 주문·판매량·단가 및 주문 접수 기간을 추적.")
    else:
        next_checks.append("사업 부문별 확정 수주, 반복 구매 또는 검증 가능한 연간 매출 전망 확보.")
    if any(c.get("noReportedIdleCapacity") is True for c in capacity):
        next_checks.append("보고 설비의 유휴 여력이 없어 추가 증설의 가동 시점, 제품 구성·판매단가 개선 근거 확인.")
    elif capacity:
        next_checks.append("보고 가동 여력을 실제 판매량·단가·제품 구성 및 투자 후 현금과 대조.")
    else:
        next_checks.append("생산능력·실제 가동률 또는 서비스 처리 능력의 비교 단위 확보.")
    if evidence.get("investmentPlans"):
        next_checks.append("공시 투자 잔여액을 실제 집행·설비 가동 완료 및 제품별 생산능력 증가와 대조.")
    if evidence.get("salesMix"):
        next_checks.append("재무 매출과 대조된 주력 제품·사업 부문의 동일 기간 판매량, 단가 및 반복 수요를 확인.")
    if evidence.get("recentBusinessNotices"):
        next_checks.append("최근 사업 관련 공시의 원문 금액·대상 기간·조건 확인(제목만으로 승인하지 않음).")
    scope_priority_count = 0
    deal = thesis.get("acquisitionEvidence") or {}
    if deal.get("organicGrowthVerified") is False and deal.get("acquiredProfitContributionVerified") is False:
        target = (deal.get("transaction") or {}).get("target")
        if isinstance(target,str) and target:
            next_checks.insert(0, f"{target} 인수 후 연결 매출·손익 기여액, 내부거래 및 기존 사업 동일 범위 실적을 대조하고 실제 투자 후 현금 회수 확인.")
            scope_priority_count += 1
    roster = thesis.get("scopeRoster") or {}
    if roster.get("organicGrowthVerified") is False and (roster.get("newReportedNames") or roster.get("removedReportedNames") or roster.get("sameNameStakeChanges")):
        next_checks.insert(0, "연결 대상 명칭·지분율이 전년 원문과 달라진 법인의 편입일 및 사업별 연결 손익·내부거래를 확인. 종속기업 요약 손익은 연결 기여액이 아님.")
        scope_priority_count += 1
    bridge = thesis.get("profitBridge") or {}
    if bridge.get("normalizedProfitVerified") is False:
        finance = (bridge.get("financeDetails",{}).get("current") or {}).get("netGroupsWon") or {}
        if finance.get("financialAssetValuation") or finance.get("reportedFairValueAssetSource"):
            next_checks.insert(scope_priority_count, "금융자산 평가·처분·배당의 발생 원천과 실제 현금 실현, 반복 가능성 및 세후 귀속액을 대조.")
        elif finance.get("foreignExchange") or finance.get("derivatives"):
            next_checks.insert(scope_priority_count, "외환·파생상품 손익과 실제 수출입·결제·헤지 대응 및 세후 귀속액을 각각 대조.")
        periods = bridge.get("periods") or {}
        movement = (bridge.get("changes") or {}).get("cumulative") or {}
        tax = (periods.get("current") or {}).get("taxExpenseWon")
        tax_effect=movement.get("taxEffectChangeWon")
        if type(tax) is int and (tax<0 or type(tax_effect) is int and abs(tax_effect)>max(abs(movement.get(k,0)) for k in ("netFinanceChangeWon","otherChangeWon","equityMethodChangeWon"))):
            next_checks.insert(scope_priority_count, "보고 법인세 비용·수익 변동의 당기·이연세금 원인, 공제 및 반복 가능성을 확인. 보고 유효세율을 장래 정상 세율로 사용하지 않음.")
        if (periods.get("current") or {}).get("discontinuedNetWon") or (periods.get("comparative") or {}).get("discontinuedNetWon"):
            next_checks.insert(scope_priority_count, "계속·중단사업의 비교 손익과 귀속 정상 이익을 분리하여 동일 사업 범위 확인.")
    base = {"usedForValuation": False, "forecastVerified": False, "orderEvidenceState": order_state,
            "capacityEvidenceCount": len(capacity), "annualSalesCoverageVerified": False, "nextEvidence": next_checks}
    if req.get("basis") != "reviewedBaseToTrailingSalesConditional":
        return base | {"state": "valuationBasisPending"}
    growth = (thesis.get("reportedGrowthDrivers") or {}).get("operating") or {}
    current, prior = growth.get("currentSalesWon"), growth.get("priorSalesWon")
    observed = (int((Decimal(current)/prior-1)*10000) if type(current) is int and type(prior) is int and prior > 0 else None)
    scenarios = []
    mix = evidence.get("salesMix") or {}
    primary = max(mix.get("parts", []), key=lambda p: p["reportedSalesWon"], default=None) if mix.get("futureSalesVerified") is False else None
    for row in req.get("rows", []):
        required = row["requiredAnnualSalesGrowthBps"]
        scenario = {"multiple": row["multiple"], "requiredAnnualSalesGrowthBps": required,
                          "observedYtdSalesGrowthBps": observed,
                          "observedComparison": "notComparable" if observed is None else "belowRequired" if observed < required else "atOrAboveRequired",
                          "requiredTerminalSalesIncreaseWon": row["requiredTerminalSalesAtSameConversionWon"]-req["trailingSalesWon"]}
        if primary and (total := mix.get("reportedTotalSalesWon", 0)) > 0:
            required_primary = (row["requiredTerminalSalesAtSameConversionWon"]*primary["reportedSalesWon"]+total-1)//total
            if 0 < required_primary < 2**53:
                scenario["unchangedMixRequirement"] = {"label": primary["label"], "reportedSharePct": primary["sharePct"],
                                                       "requiredTerminalPrimarySalesWon": required_primary,
                                                       "futureMixVerified": False}
        scenarios.append(scenario)
    return base | {"state": "forwardRevenueEvidenceInsufficient", "requiredGrowthScenarios": scenarios}
