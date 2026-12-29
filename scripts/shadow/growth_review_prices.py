"""Compute research-only buy-review prices, never evidence for an order."""

from datetime import date
from decimal import Decimal, ROUND_CEILING
import re

import growth_value_adjustments as value


VERSION = "filing-review-price-v1"
BINDING = ("scope", "periodEnd", "annualReceipt", "recentReceipt", "priorPeriodReceipt")
BASE_FIELDS = ("salesWon", "operatingWon", "ownerWon", "cfoWon", "tangibleSpendWon", "intangibleSpendWon")
CASH_FIELDS = ("leaseSpendWon", "cashTaxPaidWon", "pretaxWon")
RECEIPT = re.compile(r"\d{14}")
NEXT = {
    "filingBatchDeferred": "정밀 공시 수집 차례에 최신 사업·분기보고서와 전년 동기 비교 재무를 확보.",
    "filingFactsMissing": "연간·당기·전년 동기 공시 원문과 동일 범위의 재무제표를 다시 대조.",
    "issuerReviewMissing": "공시 원문에서 일회성 손익·연결범위·현금세금·잠재 희석을 기간별로 검토.",
    "issuerReviewIncomplete": "종목별 확인 과제를 해결한 뒤 이익·현금·희석의 공식 근거를 갱신.",
    "reviewReceiptChanged": "새 정기보고서나 정정공시 기준으로 기존 이익·현금·순주식 수를 다시 대조.",
    "reviewTooOldOrFuture": "현재 판단 시점에 알려진 최신 원문으로 검토 일시와 근거를 갱신.",
    "sameDayCloseUnverified": "당일 정규장 종가와 거래 가능 여부를 두 출처에서 확인.",
    "marketCaptureIncomplete": "시장 및 공시 수집 오류를 해소한 뒤 당일 자료로 재실행.",
    "capitalEventCoverageMissing": "최근 정기보고서 이후 공시 목록의 페이지 및 정정을 누락 없이 확보.",
    "capitalOrScopeEventUnreviewed": "새 자본·연결범위 공시 원문에서 발행·상환·회계 영향 확인.",
    "shareBasisUnreconciled": "최근 공시의 발행주식·자기주식과 당일 상장주식 수, 옵션·CB·BW 잔액을 대조.",
    "periodFinancialsUnreconciled": "지배주주순이익·영업현금·투자지출을 전년 같은 기간 공시와 재대조.",
    "cashTaxOrLeaseUnreconciled": "현금흐름표의 세금 납부·재무활동 리스 지급액과 손익계산서의 세전이익을 기간별로 확인.",
    "cashTaxAssumptionMissing": "일시적 현금세 효과를 배제할 세율 가정과 공식 근거를 기록.",
    "normalizedCashOrEarningsNonPositive": "다음 공시에서 정상 이익과 세금·투자·리스 차감 후 현금의 흑자를 확인.",
    "capitalStressExhaustsValue": "계약상 상환 일정·최저 전환가와 상환을 감당할 확약 자금을 재검토.",
    "priceRoundingExhaustsValue": "호가 단위와 위험 가정을 다시 확인. 현재 반올림 규칙으로 유효한 양수 상한 없음.",
    "invalidReviewedEvidence": "검토 레코드의 접수번호·공식 출처·조정 금액 및 시나리오 가정을 바로잡기.",
    "earningsAdjustmentsUnverified": "이익 조정의 귀속 기간·세후 금액 또는 보수적 차감 근거를 원문과 대조.",
    "capitalTermsUnverified": "전환·상환 잔액, 리픽싱 최저가, 옵션 수량을 현재 공시와 대조.",
    "regularPriceAboveCeiling": "종가가 검토 상한에 도달하거나 다음 보고서에서 반복 현금 창출이 개선되는지 확인.",
    "regularPriceWithinCeiling": "다음 판단 전 최신 정정·자본 공시와 투자 가설을 다시 확인.",
}


def number(v):
    return type(v) is int


def combine(x, interim):
    return x["annual"] + x["recent"] - x["prior"] if interim else x["annual"]


def financial_basis(facts):
    periods = value.PERIODS if facts["hasInterim"] is True else ("annual",)
    return {p: {k: facts[p][k] for k in BASE_FIELDS} for p in periods}


def held(codes, *, evidence=None, extra=()):
    return {"version": VERSION, "status": "held", "executionEligible": False,
            "reasonCodes": list(dict.fromkeys(codes)),
            "nextChecks": list(dict.fromkeys([*extra, *(NEXT[c] for c in codes)])),
            **({"sources": evidence} if evidence else {})}


def support(review, engine):
    links = review["sources"]
    if not isinstance(links, list) or len(set(links)) < 2 or not all(engine.official(link) for link in links):
        raise value.InputGap("invalidReviewedEvidence")
    return links


def check_current(facts, review, when, policy, engine):
    if any(k not in facts for k in BINDING):
        raise value.InputGap("filingFactsMissing")
    if any(review[k] != facts[k] for k in BINDING):
        raise value.InputGap("reviewReceiptChanged")
    reviewed = engine.local(review["reviewedAt"])
    current = when.strftime("%Y%m%d")
    if reviewed > when or (when.date() - reviewed.date()).days > policy["evidenceMaxAgeDays"]:
        raise value.InputGap("reviewTooOldOrFuture")
    numbers = [facts[k] for k in ("annualReceipt", "recentReceipt")]
    if type(facts["hasInterim"]) is not bool or date.fromisoformat(facts["periodEnd"]) >= when.date():
        raise value.InputGap("periodFinancialsUnreconciled")
    if facts["hasInterim"]:
        numbers.append(facts["priorPeriodReceipt"])
    if any(not RECEIPT.fullmatch(n or "") or n[:8] >= current or n[:8] > reviewed.strftime("%Y%m%d")
           for n in numbers):
        raise value.InputGap("reviewReceiptChanged")
    if facts["scope"] not in {"OFS", "CFS"} or review["scopeComparable"] is not True:
        raise value.InputGap("periodFinancialsUnreconciled")
    checked = review["checkedEventReceipts"]
    if not isinstance(checked, list) or any(not RECEIPT.fullmatch(r) or r[:8] >= min(current, reviewed.strftime("%Y%m%d"))
                                           for r in checked):
        raise value.InputGap("capitalOrScopeEventUnreviewed")
    events = facts.get("eventFlags")
    if not isinstance(events, list):
        raise value.InputGap("capitalEventCoverageMissing")
    if {r["receipt"] for r in events} != set(checked):
        raise value.InputGap("capitalOrScopeEventUnreviewed")


def reductions(review, periods, links):
    ledger = review["earningsAdjustments"]
    if not isinstance(ledger, dict) or review["earningsReviewed"] is not True:
        raise value.InputGap("earningsAdjustmentsUnverified")
    result = dict.fromkeys(periods, 0)
    for effect in ledger.values():
        amounts = effect["removeWon"]
        if (effect["basis"] not in {"afterTaxAttributable", "grossGainRemovalStress"}
            or not isinstance(effect["reason"], str) or not effect["reason"].strip()
            or not effect["sources"] or not set(effect["sources"]) <= set(links)
            or set(amounts) != set(periods) or not all(value.integer(n) for n in amounts.values())
            or not any(amounts.values())):
            raise value.InputGap("earningsAdjustmentsUnverified")
        for p in periods:
            result[p] += amounts[p]
    return result


def cash_bridge(facts, review, base, links):
    fields = review["cashEvidence"]
    tax_bps = review["cashTaxStressBps"]
    if not value.integer(tax_bps, 1) or tax_bps > 5000 or not review.get("cashTaxRationale", "").strip():
        raise value.InputGap("cashTaxAssumptionMissing")
    if set(fields) != set(base):
        raise value.InputGap("cashTaxOrLeaseUnreconciled")
    reported, taxes, pretax = {}, {}, {}
    period_receipt = {"annual": "annualReceipt", "recent": "recentReceipt", "prior": "priorPeriodReceipt"}
    for p, row in base.items():
        item = fields[p]
        if (item["source"] not in links or item["receipt"] != facts[period_receipt[p]]
            or not all(number(item[k]) for k in CASH_FIELDS) or item["leaseSpendWon"] < 0):
            raise value.InputGap("cashTaxOrLeaseUnreconciled")
        for data in [facts[p]] + ([facts["directPrior"]] if p == "prior" else []):
            if not isinstance(data, dict) or any(data.get(k) is not None and data[k] != item[k] for k in CASH_FIELDS):
                raise value.InputGap("cashTaxOrLeaseUnreconciled")
        reported[p] = row["cfoWon"] - row["tangibleSpendWon"] - row["intangibleSpendWon"] - item["leaseSpendWon"]
        taxes[p] = item["cashTaxPaidWon"]
        if any("paymentProof" in v for v in fields.values()):
            try:
                import growth_cash_handoff
                taxes[p] = growth_cash_handoff.paid_amount(fields,facts,p)
            except (TypeError,ValueError,LookupError):
                raise value.InputGap("cashTaxOrLeaseUnreconciled") from None
        pretax[p] = item["pretaxWon"]
    interim = len(base) > 1
    # Apply the stress rate to each completed horizon, never add back an already higher paid tax.
    if interim:
        for group in (reported, taxes, pretax):
            group["ttm"] = combine(group, True)
    stressed, reserves = {}, {}
    for p in reported:
        required = int((Decimal(max(0, pretax[p])) * tax_bps / 10000).to_integral_value(rounding=ROUND_CEILING))
        reserves[p] = max(taxes[p], required)
        stressed[p] = reported[p] + taxes[p] - reserves[p]
    return {"reportedPostInvestmentWon": reported, "cashTaxPaidWon": taxes, "pretaxWon": pretax,
            "cashTaxReserveWon": reserves, "taxStressedPostInvestmentWon": stressed}


def reviewed_fundamentals(facts, review, when, policy, engine):
    """Reuse the exact accounting review even if a price cannot be approved."""
    if review["status"] != "reviewed":
        raise value.InputGap("issuerReviewIncomplete")
    links = support(review, engine)
    check_current(facts, review, when, policy, engine)
    base = financial_basis(facts)
    if (not all(number(n) for row in base.values() for n in row.values())
        or any(row[k] < 0 for row in base.values() for k in ("tangibleSpendWon", "intangibleSpendWon"))
        or (len(base) > 1 and any(facts["directPrior"].get(k) != base["prior"][k] for k in BASE_FIELDS))):
        raise value.InputGap("periodFinancialsUnreconciled")
    if review["financialBasisSha256"] != engine.shadow.fingerprint(base):
        raise value.InputGap("periodFinancialsUnreconciled")
    removed = reductions(review, base, links)
    reported_earnings = {p: row["ownerWon"] for p, row in base.items()}
    earnings = {"annual": reported_earnings["annual"] - removed["annual"]}
    if len(base) > 1:
        ttm_reported = combine(reported_earnings, True)
        earnings["ttm"] = min(ttm_reported, ttm_reported - combine(removed, True))
    cash = cash_bridge(facts, review, base, links)
    stressed = cash["taxStressedPostInvestmentWon"]
    selected = min(*earnings.values(), stressed["annual"], stressed.get("ttm", stressed["annual"]))
    return {"earnings": earnings, "removed": removed, "cash": cash, "selected": selected,
            "base": base, "periodAdjustedOwnerWon": {p: reported_earnings[p]-removed[p] for p in base},
            "sources": links}


def priced(facts, review, quote, when, policy, engine, retrospective):
    if review.get("accountingOnly") is True:
        raise value.InputGap("issuerReviewIncomplete")
    accounting = reviewed_fundamentals(facts, review, when, policy, engine)
    earnings, removed, cash, selected, links = (accounting[k] for k in ("earnings", "removed", "cash", "selected", "sources"))
    stressed = cash["taxStressedPostInvestmentWon"]
    if selected <= 0 or stressed.get("recent", selected) <= 0:
        raise value.InputGap("normalizedCashOrEarningsNonPositive")

    issued, diluted = review["issuedShares"], review["dilutedShares"]
    reported = facts.get("reportedShares") or {}
    market_shares = quote.get("listedShares")
    if (not value.integer(issued, 1) or not value.integer(diluted, issued)
        or not review["shareSources"] or not set(review["shareSources"]) <= set(links)
        or (reported and reported["allIssuedSharesFloor"] != issued)
        or (not retrospective and (not number(market_shares) or market_shares != issued))):
        raise value.InputGap("shareBasisUnreconciled")
    instruments = review["capitalInstruments"]
    if (not isinstance(instruments, dict) or review["capitalReviewed"] is not True
        or (not instruments and diluted != issued)
        or any(not term.get("sources") or not set(term["sources"]) <= set(links)
               or term.get("kind") == "convertibleBond" and term.get("settlementMutuallyExclusive") is not True
               for term in instruments.values())):
        raise value.InputGap("capitalTermsUnverified")
    findings = [{"id": f"{key}:{i}", "source": source, "requiresResolution": True}
                for key, term in instruments.items() for i, source in enumerate(term["sources"])]
    dispositions = {row["id"]: {"treatment": "includedInShareBasis", "instrumentId": row["id"].rsplit(":", 1)[0]}
                    for row in findings}
    try:
        branches = value.capital_scenarios(
            facts | {"reportedShares": {"allIssuedSharesFloor": issued}},
            review | {"sharesBeforeModeledInstruments": issued, "modeledSettlementExcludedFromBase": True,
                      "noteResolutions": dispositions}, findings)
    except value.InputGap as exc:
        raise value.InputGap("capitalTermsUnverified") from exc
    assumptions = {k: review[k] for k in ("lowPER", "highPER", "lowGrowthBps", "highGrowthBps")}
    if (not all(number(n) for n in assumptions.values()) or not review.get("valuationRationale", "").strip()
        or not value.integer(review["roundDownWon"], 1) or review["roundDownWon"] > 1000):
        raise value.InputGap("invalidReviewedEvidence")
    ranges = value.bounds(assumptions, selected, branches, policy)
    raw = ranges["entryCeilingWon"]
    if raw <= 0:
        raise value.InputGap("capitalStressExhaustsValue")
    step = review["roundDownWon"]
    ceiling = raw // step * step
    if not ceiling:
        raise value.InputGap("priceRoundingExhaustsValue")
    code = "regularPriceAboveCeiling" if quote["closeWon"] > ceiling else "regularPriceWithinCeiling"
    return {"version": VERSION, "status": "calculated", "executionEligible": False,
            "reasonCodes": [code], "nextChecks": list(dict.fromkeys([*review["nextChecks"], NEXT[code]])),
            "closeWon": quote["closeWon"], "rawReviewCeilingWon": raw, "reviewCeilingWon": ceiling,
            "improvementScenarioWon": ranges["upperValueWon"], "scenarioBranches": ranges["branches"],
            "annualAndTrailingAdjustedEarningsWon": earnings, "earningsReductionsWon": removed,
            "cashBridge": cash, "valuationBaseWon": selected, "issuedShares": issued, "dilutedShares": diluted,
            "reviewedFinancialBinding": {k: facts[k] for k in BINDING} | {"sha256": review["financialBasisSha256"]},
            "assumptions": assumptions | {k: policy[k] for k in ("valueYears", "valueReturnBps", "assumedFeeBpsPerSide")}
            | {"cashTaxStressBps": review["cashTaxStressBps"], "cashTaxRationale": review["cashTaxRationale"],
               "valuationRationale": review["valuationRationale"]},
            "reviewedAt": review["reviewedAt"], "sources": links}


def evaluate(facts, review, quote, when, policy, engine, *, ready=True, retrospective=False):
    blockers = []
    if not ready:
        blockers.append("marketCaptureIncomplete")
    if not value.integer(quote.get("closeWon"), 1):
        blockers.append("sameDayCloseUnverified")
    if facts is None:
        return held(blockers + ["filingBatchDeferred"])
    if not review:
        if not facts.get("annual") or not facts.get("ttm"):
            return held(blockers + ["filingFactsMissing"])
        ttm = facts["ttm"]
        blockers.append("issuerReviewMissing")
        if any(ttm.get(k) is None for k in ("ownerWon", "cfoWon", "tangibleSpendWon", "intangibleSpendWon")):
            blockers.append("periodFinancialsUnreconciled")
        if ttm.get("leaseSpendWon") is None:
            blockers.append("cashTaxOrLeaseUnreconciled")
        if not facts.get("reportedShares"):
            blockers.append("shareBasisUnreconciled")
        if facts.get("eventFlags") is None:
            blockers.append("capitalEventCoverageMissing")
        result = held(blockers)
        if "periodFinancialsUnreconciled" in blockers:
            labels = {"ownerWon":"지배주주순이익","cfoWon":"영업현금","tangibleSpendWon":"유형자산 취득",
                      "intangibleSpendWon":"무형자산 취득"}
            absent = [label for k,label in labels.items() if ttm.get(k) is None]
            result["nextChecks"] = [("최근 12개월 재구성: "+" · ".join(absent)+" 확인.")
                                    if s==NEXT["periodFinancialsUnreconciled"] else s for s in result["nextChecks"]]
        return result
    try:
        links = support(review, engine)
        if review.get("accountingOnly") is True:
            return held(blockers + ["issuerReviewIncomplete"], evidence=links)
        if not isinstance(review["nextChecks"], list) or not review["nextChecks"] or not all(
                isinstance(s, str) and s.strip() for s in review["nextChecks"]):
            raise value.InputGap("invalidReviewedEvidence")
        if review["status"] == "hold":
            bound = all(k in facts and review.get(k) == facts[k] for k in BINDING)
            code = "issuerReviewIncomplete" if bound else "reviewReceiptChanged"
            result = held(blockers + [code], evidence=links, extra=review["nextChecks"] if bound else ())
            if bound:
                result["finding"] = review["finding"]
            return result
        if review["status"] != "reviewed":
            raise value.InputGap("invalidReviewedEvidence")
        if blockers:
            return held(blockers)
        return priced(facts, review, quote, when, policy, engine, retrospective)
    except value.InputGap as exc:
        reason = str(exc)
        return held([reason if reason in NEXT else "invalidReviewedEvidence"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return held(["invalidReviewedEvidence"])
