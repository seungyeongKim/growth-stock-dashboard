"""Describe interim pretax derivative lines without endorsing an earnings adjustment."""

from collections import defaultdict
import re

import growth_filing_notes as notes


FIELDS = {
    "파생상품평가이익": "valuationGainWon", "파생상품평가손실": "valuationLossWon",
    "파생상품거래이익": "tradingGainWon", "파생상품거래손실": "tradingLossWon",
    "외환차익": "exchangeGainWon", "외환차손": "exchangeLossWon",
    "외화환산이익": "translationGainWon", "외화환산손실": "translationLossWon",
}
DERIVATIVE = ("valuationGainWon", "valuationLossWon", "tradingGainWon", "tradingLossWon")
EXCHANGE = ("exchangeGainWon", "exchangeLossWon", "translationGainWon", "translationLossWon")
UNIT = re.compile(r"단위[:：](백만원|천원|원)\)?$")
SCALES = {"원": 1, "천원": 1000, "백만원": 1_000_000}


def amount(cell):
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)", cell):
        return None
    return int(cell.replace(",", ""))


def interim_bridge(blocks, scope):
    if scope not in {"CFS", "OFS"}:
        return None
    expected = "연결재무제표주석" if scope == "CFS" else "재무제표주석"
    region, period, scale = None, None, None
    tables = defaultdict(list)
    for index, (kind, cells, table) in enumerate(blocks, 1):
        if kind != "row" and (notes.heading(cells[0]) or re.match(r"^[IVXⅣⅤⅥⅦⅧⅨⅩ]+\.", notes.compact(cells[0]))):
            region, period, scale = notes.heading(cells[0]), None, None
        if region != expected:
            continue
        values = [notes.compact(c).strip("<>") for c in cells]
        marker = set(values) & {"당분기", "전분기", "당반기", "전반기", "당분기말", "전기말", "당반기말"}
        if len(marker) == 1:
            period = marker.pop()
            scale = None
        units = {match[1] for value in values if (match := UNIT.search(value))}
        if units:
            scale = SCALES[units.pop()] if len(units) == 1 else None
        if table and kind == "row":
            tables[table].append((index, values, period, scale))
    bridges = []
    for rows in tables.values():
        if not any(cells[-2:] in (["3개월", "누적"], ["직전3개월", "누적"]) and
                   period in {"당분기", "당반기"} and scale for _, cells, period, scale in rows):
            continue
        figures = defaultdict(list)
        for block, cells, period, scale in rows:
            if len(cells) not in {3, 4} or period not in {"당분기", "당반기"} or not scale:
                continue
            label = re.sub(r"\((금융수익|금융원가|금융비용)\)$", "", cells[-3])
            if (field := FIELDS.get(label)) and (value := amount(cells[-1])) is not None:
                figures[field].append({"won": value * scale, "block": block, "unitWon": scale})
        if any(len(figures[k]) != 1 for k in DERIVATIVE) or len({figures[k][0]["unitWon"] for k in DERIVATIVE}) != 1:
            continue
        vals = {k: figures[k][0] for k in DERIVATIVE}
        if all(len(figures[k]) == 1 and figures[k][0]["unitWon"] == vals[DERIVATIVE[0]]["unitWon"] for k in EXCHANGE):
            vals |= {k: figures[k][0] for k in EXCHANGE}

        def net(keys):
            return vals[keys[0]]["won"] - vals[keys[1]]["won"] + vals[keys[2]]["won"] - vals[keys[3]]["won"]

        bridges.append({"scope": scope, "basis": "interimYearToDatePretaxFinanceLines", "components": vals,
                        "derivativeNetWon": net(DERIVATIVE),
                        "companyWideExchangeNetWon": net(EXCHANGE) if all(k in vals for k in EXCHANGE) else None,
                        "normalizedOwnerEarningsAdjustmentWon": None, "usedForValuation": False})
    return bridges[0] if len(bridges) == 1 else None
