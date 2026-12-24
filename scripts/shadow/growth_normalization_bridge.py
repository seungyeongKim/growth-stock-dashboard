"""Evidence for partial earnings interpretation, never a valuation input."""

import argparse
import importlib
import json
from pathlib import Path

import growth_business_evidence as business
import growth_auto_review as auto
import growth_customer_exposure as customer
import growth_filing_notes as notes
import growth_fundamental_history as history
import growth_profit_bridge as profit


ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "research/growth-protek-tax-note-2026-12-24.json"
CASH_SEED = ROOT / "research/growth-accounting-cash-replay-2026-12-24.json"
RECEIPT = "20261113000134"
REPLAY_RECEIPTS = (RECEIPT, "20261116001715")
LABELS = ("법인세비용차감전순이익", "적용세율에따른법인세", "비공제비용", "세액공제및감면",
          "일시적차이등에대한이연법인세미인식", "전기법인세관련금액", "기타", "법인세비용")
FOLLOWUP = {
    "20261113001062": "영업부문·금융상품 주석에서 투자부문과 제조부문의 공정가치/처분손익, 관련 세금·귀속 및 현금 회수를 분리. 겹치는 평가손익은 중복 차감하지 않음.",
    "20261116001715": "금융수익·금융원가, 법인세 및 주당이익 주석에서 평가손익의 기초자산·대응 헤지와 항목별 당기·이연세금·비지배 귀속 확인.",
    "20261113001110": "고객계약 수익·라이선스 주석에서 조건부 마일스톤, 선급금 인식, 판매 연동 로열티에 대응하는 원가·세금·귀속 분리.",
    "20261113000612": "사업결합·영업부문·중단영업 주석에서 신규 종속기업 편입 전후 및 계속사업, 중단손익의 세후 지배주주·비지배 배분 확인.",
    RECEIPT: "법인세 주석의 전기 세금 정산은 분리됨. 투자부문 금융손익의 평가·배당·처분 구성과 연결 지배주주 귀속, 관계기업·정부보조금 금액 추가 확인.",
    "20261116002180": "금융손익·기타손익·매출채권 및 현금흐름 주석에서 일회성 손익, 소켓 판매 회수와 설비투자·리스의 반복 부담 확인.",
    "20261113000833": "EPC 계약자산·수익인식·배당 주석에서 개발 이익·배당을 분리하고 프로젝트 수금과 연결 이익 귀속 확인.",
    "20261113000301": "주석의 수익인식·세금 차이·금융손익과 장비 계약별 실제 수금, 개별 일회성 이익의 세후 귀속 확인.",
    "20261113000183": "금융손익·법인세·매출채권 및 재고 주석에서 이익 급증과 큰 운전자본 유출을 분리하고 평가손익·회수 여부 확인.",
    "20261113001686": "사업결합·영업부문·법인세 주석에서 인수 효과와 기존 제품 수익을 분리하고 인수 관련 손익의 법인별 세후 지배주주 귀속 확인.",
    "20261113000516": "법인세·이연법인세 주석의 과거기간 정산과 일시적 차이의 개별 금액, 세금 환급 귀속 기간 확인. 전체 세금 수익을 일회성으로 간주하지 않음.",
    "20261113001542": "수익인식·법인세·현금흐름 및 후속 CB 공시에서 설치 매출과 반복 사용료, 세금 0의 원인, 수금과 조달 분리.",
    "20261111000053": "수익인식·금융손익·법인세 주석에서 반복 시약 주문과 일회성 장비 매출, 조정 대상과 세금 발생 기간 대조.",
    "20261116001343": "파생금융상품·수주 수익·세금 주석에서 환산·헤지 대상, 인도와 선수금을 분리하고 처분·평가손익의 세후 귀속 확인.",
    "20261112000331": "사업결합·연결범위·영업부문 주석에서 PHC 연결 효과 및 종속기업 인수 일회성 효과와 구사업 현금 분리.",
    "20261116000110": "수익인식·판매비·법인세 및 현금흐름표에서 수출 판촉 후 반복 이익과 환급/납부 표시 방향 및 귀속 기간 대조.",
    "20261116001577": "EPS·지배기업 귀속 주석으로 기존 재무표 귀속액 확인, 기술료·파생 평가·각 항목의 세후 귀속을 분리. 계약 수령액을 매출 제거액으로 쓰지 않음.",
    "20261113000882": "금융상품·연결범위·법인세 주석에서 외환·파생 손익의 대응 거래와 연결 법인별 세후 배분 확인. 손실을 자동 가산하지 않음.",
    "20261116000480": "품목 수익 및 라이선스·금융상품 주석에서 반복 제품이익과 마일스톤·평가손익 구분. 후속 기술도입대금은 당분기 비용으로 합산하지 않음.",
}


def review_tax_note(report, proof):
    """Tie both tax-note columns to the cumulative statement before reading a correction."""
    try:
        if not profit.valid_report(report):
            return None
        f = report["financial"]
        heading = notes.compact(proof["heading"]["cells"][0])
        if (heading != ("30.법인세(연결)" if f["scope"] == "CFS" else "29.법인세") or
                notes.compact(proof["unit"]["cells"][0]) != "(단위:천원)" or
                not proof["heading"]["block"] < proof["unit"]["block"] < proof["rows"][0]["block"]):
            return None
        blocks = profit.unpack(proof["rows"])
        if blocks[0][1] != ["구분", "당분기", "전분기"] or any(len(cells) != 3 for _, cells in blocks):
            return None
        amounts = {}
        for _, cells in blocks[1:]:
            key = notes.compact(cells[0]).removeprefix("-")
            if key not in LABELS or key in amounts:
                return None
            pair = [profit.number(v) for v in cells[1:]]
            if any(not history.signed(x) or not history.signed(x*1000) for x in pair):
                return None
            amounts[key] = [x*1000 for x in pair]
        if set(amounts) != set(LABELS)-({LABELS[4]} if f["scope"] == "OFS" else set()):
            return None
        periods = profit.statement(report["statementProof"], f)
        for i, k in enumerate(("current", "comparative")):
            pretax, tax = amounts[LABELS[0]][i], amounts[LABELS[-1]][i]
            if (not profit.close(pretax, periods[k]["pretaxWon"], 1000, 2) or
                    not profit.close(tax, periods[k]["taxExpenseWon"], 1000, 2) or
                    not profit.close(sum(amounts[v][i] for v in amounts if v not in (LABELS[0], LABELS[-1])), tax, 1000, len(amounts))):
                return None
        return {"scope": f["scope"], "pretaxWon": periods["current"]["pretaxWon"],
                "reportedTaxExpenseWon": periods["current"]["taxExpenseWon"],
                "priorPeriodTaxExpenseEffectWon": amounts[LABELS[5]][0],
                "comparativePriorPeriodTaxExpenseEffectWon": amounts[LABELS[5]][1],
                "reportedAttributedNetWon": periods["current"]["attributableNetWon"],
                "tableUnitWon": 1000, "noteBlock": proof["heading"]["block"],
                "itemBlock": next(i for i, cells in blocks if notes.compact(cells[0]).removeprefix("-") == LABELS[5])}
    except (TypeError, ValueError, KeyError, IndexError, StopIteration):
        return None


def protek(seed):
    """An OFS tax-only bridge is exact at note precision, not a CFS adjustment."""
    try:
        parts = {}
        for scope in ("CFS", "OFS"):
            item = seed[scope]
            report = item["report"]
            f = report["financial"]
            if (f["scope"], f["receipt"], f["periodEnd"]) != (scope, RECEIPT, "2026-09-30"):
                return None
            if not (result := review_tax_note(report, item["taxNote"])):
                return None
            parts[scope] = result | {"documentSha256": f["documentSha256"]}
        c, o = parts["CFS"], parts["OFS"]
        if (c["documentSha256"] != o["documentSha256"] or
                c["documentSha256"] != profit.seeds()[RECEIPT]["current"]["financial"]["documentSha256"]):
            return None
        o["standaloneNetWithoutPriorPeriodTaxWon"] = o["reportedAttributedNetWon"] + o["priorPeriodTaxExpenseEffectWon"]
        return {"basis": "isolatedPriorPeriodTaxEffect", "receipt": RECEIPT, "periodEnd": "2026-09-30",
                "source": notes.PUBLIC+RECEIPT, "scopes": parts, "usedForValuation": False,
                "normalizationVerified": False, "consolidatedOwnerAdjustmentVerified": False}
    except (KeyError, TypeError, ValueError):
        return None


def read_protek_archive(path):
    raw = {"originalDocuments": {RECEIPT: notes.archive_item(path.read_bytes(), RECEIPT)}}
    blocks = customer.NestedBlocks()
    blocks.feed(notes.text_bytes(notes.verified_body(raw["originalDocuments"], RECEIPT)))
    blocks.flush()
    out = {}
    for scope in ("CFS", "OFS"):
        report = profit.read_report(raw, RECEIPT, scope, "2026-09-30", "2026-12-24")
        candidates = []
        rows = customer.scoped_rows(blocks.blocks, scope)
        for i, kind, cells, _ in rows:
            if kind != "heading" or len(cells) != 1 or notes.compact(cells[0]) != ("30.법인세(연결)" if scope == "CFS" else "29.법인세"):
                continue
            end = next((j for j,k,v,t in rows if j > i and k == "heading"), 10**9)
            region = [row for row in rows if i < row[0] < end]
            for table in business.group_tables(region):
                first = table[0][0]
                unit = [(j,v) for j,k,v,t in region if first-2 <= j < first and len(v) == 1 and notes.compact(v[0]) == "(단위:천원)"]
                if len(unit) != 1:
                    continue
                note_rows = [(j,v) for j,v in table if len(v) == 3 and (v == ["구분", "당분기", "전분기"] or notes.compact(v[0]).removeprefix("-") in LABELS)]
                proof = {"heading": profit.pack([(i,cells)])[0], "unit": profit.pack(unit)[0], "rows": profit.pack(note_rows)}
                if review_tax_note(report, proof):
                    candidates.append(proof)
        if len(candidates) != 1:
            raise ValueError(f"Missing or ambiguous {scope} current-period tax note")
        out[scope] = {"report": report, "taxNote": candidates[0]}
    if not protek(out):
        raise ValueError("Tax note or archived original does not reconcile")
    return out


def tax_cash(expense, paid, expense_basis, cash_basis):
    if not history.signed(expense) or not history.signed(paid) or not history.signed(expense-paid):
        return None
    return {"expenseWon": expense, "paidNetRefundWon": paid, "expenseLessPaidWon": expense-paid,
            "expenseBasis": expense_basis, "paidBasis": cash_basis, "usedForValuation": False}


def validate_cash_original(receipt, packet):
    try:
        f = profit.seeds()[receipt]["current"]["financial"]
        if (receipt not in REPLAY_RECEIPTS or (packet["receipt"], packet["scope"], packet["periodEnd"], packet["documentSha256"]) !=
                (receipt, f["scope"], f["periodEnd"], f["documentSha256"]) or packet["usedForValuation"] is not False):
            return None
        filings = importlib.import_module("build-growth-paper-evidence")
        if set(packet["rows"]) != {*history.CASH_FIELDS, "cashTaxPaidWon", "pretaxWon"}:
            return None
        values = {}
        for k, row in packet["rows"].items():
            cells, scale, block = (row[f] for f in ("printed", "unitWon", "block"))
            labels = set(filings.FIELDS[k][2]) | ({"리스료의지급"} if k == "leaseSpendWon" else set())
            if (not isinstance(cells, list) or len(cells) != (5 if k == "pretaxWon" else 3) or auto.clean(cells[0]) not in labels or
                    type(scale) is not int or scale not in auto.UNIT_SCALE.values() or type(block) is not int or block < 1):
                return None
            raw = filings.numeral(cells[2 if k == "pretaxWon" else 1])
            if not history.signed(raw):
                return None
            value = raw*scale
            value = abs(value) if k in history.CASH_FIELDS[1:] else -value if k == "cashTaxPaidWon" else value
            if not history.signed(value) or value != row["won"]:
                return None
            values[k] = value
        return values
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def replay_cash_originals(folder):
    out = {}
    filings = importlib.import_module("build-growth-paper-evidence")
    for receipt in REPLAY_RECEIPTS:
        f = profit.seeds()[receipt]["current"]["financial"]
        body = notes.unwrap((folder/(receipt+".zip")).read_bytes(), receipt)
        blocks = notes.Blocks()
        blocks.feed(notes.text_bytes(body))
        blocks.flush()
        packet = {"receipt": receipt, "scope": f["scope"], "periodEnd": f["periodEnd"], "documentSha256": notes.sha(body),
                  "rows": auto.source_rows(blocks.blocks, f["scope"], True, filings), "usedForValuation": False}
        if not validate_cash_original(receipt, packet):
            raise ValueError(f"Retained cash rows differ from the original evidence: {receipt}")
        out[receipt] = packet
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--cash", action="store_true")
    a = p.parse_args()
    seed = replay_cash_originals(a.archive) if a.cash else read_protek_archive(a.archive)
    target = a.output or (CASH_SEED if a.cash else SEED)
    target.write_text(json.dumps(seed, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(list(seed) if a.cash else protek(seed), ensure_ascii=True))
