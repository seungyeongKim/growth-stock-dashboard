"""Collect traceable quarterly note rows, without producing valuation inputs or approvals."""

import argparse
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urlencode

from audit_growth_statement_sections import NODE, NUMERIC, VIEWER, sections
from growth_filing_notes import clean, compact, text_bytes
from probe_growth_originals import INCIDENT, published, publisher, recoverable_receipts


class NoteTables(HTMLParser):
    """Keep nested DART note tables separate and never merge spanning cells into values."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.tables, self.content = [], [], []
        self.hidden, self.index = 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if self.hidden:
            return
        if tag == "table":
            if self.stack:
                self.stack[-1]["wrapsTable"] = True
            self.index += 1
            self.stack.append({"id": self.index, "rows": [], "row": None, "cell": None, "wrapsTable": False})
        if not self.stack:
            return
        table = self.stack[-1]
        if tag == "tr":
            table["row"] = []
        elif tag in {"td", "th"} and table["row"] is not None:
            table["cell"] = []
        elif tag == "br" and table["cell"] is not None:
            table["cell"].append(" ")

    def handle_data(self, text):
        if self.hidden:
            return
        self.content.append(text)
        if self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"].append(text)

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden -= 1
        if self.hidden or not self.stack:
            return
        table = self.stack[-1]
        if tag in {"td", "th"} and table["cell"] is not None and table["row"] is not None:
            table["row"].append(clean("".join(table["cell"])))
            table["cell"] = None
        elif tag == "tr" and table["row"] is not None:
            table["rows"].append(table["row"])
            table["row"] = None
        elif tag == "table":
            if table["rows"] and not table["wrapsTable"]:
                self.tables.append((table["id"], table["rows"]))
            self.stack.pop()


CATALOG = "https://dart.fss.or.kr/dsaf001/main.do"


def exact_section(catalog, receipt, section, title):
    entries = [dict(NODE.findall(block)) for block in re.split(r"var node\d+\s*=\s*\{\};", catalog)]
    allowed = [row for row in entries if row.get("rcpNo") == receipt and row.get("eleId") == section
               and title in compact(row.get("text", "")) and row.get("dtd") == "dart4.xsd"
               and all(re.fullmatch(r"[0-9]+", row.get(k, "")) for k in NUMERIC)]
    if len(allowed) != 1:
        raise ValueError("expected a unique, dated DART section")
    return allowed[0]["text"], {k: allowed[0][k] for k in ("rcpNo", *NUMERIC, "dtd")}


def get_catalog(receipt):
    if not publisher.scan.RECEIPT.fullmatch(receipt):
        raise ValueError("invalid receipt")
    return text_bytes(publisher.scan.fetch(CATALOG, {"rcpNo": receipt}, attempts=1, timeout=12))


def open_section(catalog, receipt, section, title):
    heading, params = exact_section(catalog, receipt, section, title)
    raw = publisher.scan.fetch(VIEWER, params, attempts=1, timeout=15)
    parsed = NoteTables()
    parsed.feed(text_bytes(raw))
    parsed.close()
    return parsed, {"source": VIEWER + "?" + urlencode(params), "heading": heading, "receipt": receipt,
                    "sectionSha256": sha256(raw).hexdigest()}


def label(value):
    return compact(value).replace("㈜", "").replace("(주)", "")


def cell_rows(parsed, predicate, required=()):
    result = []
    for table, rows in parsed.tables:
        texts = {label(c) for row in rows for c in row}
        if all(label(s) in texts for s in required):
            for index, row in enumerate(rows, 1):
                if predicate(row):
                    result.append((table, index, row))
    return result


def one_row(rows):
    if len(rows) != 1:
        raise ValueError(f"expected one unambiguous evidence row, found {len(rows)}")
    return rows[0]


def number(cell):
    if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)|\((?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\)", cell):
        raise ValueError("a blank, dash, or nonnumeric cell is not a verified amount")
    return int(cell.translate(str.maketrans({"(": "-", ")": "", ",": ""})))


def currency_unit(parsed, unit):
    discovered = {m.group(1) for m in re.finditer(r"단위[:：](원|천원|백만원)(?![가-힣])", compact(" ".join(parsed.content)))}
    if discovered != {unit}:
        raise ValueError("ambiguous or absent section currency unit")
    return {"원": 1, "천원": 1000, "백만원": 1_000_000}[unit]


def sourced_amount(row, value_column, source, unit=1):
    table, index, cells = row
    return source | {"table": table, "row": index, "printed": cells[value_column],
                     "value": number(cells[value_column]) * unit, "scale": unit}


def amount_columns(parsed, source, target, unit, *, headers, length, column, label_column=0):
    table = one_row(cell_rows(parsed, lambda r: len(r) == length and label(r[label_column]) == label(target), headers))
    return sourced_amount(table, column, source, currency_unit(parsed, unit))


def current_tables(parsed):
    current, tables = False, set()
    for table, rows in parsed.tables:
        marks = {label(c).strip("<>") for row in rows for c in row} & {"당분기", "전분기", "당분기말", "전기말"}
        if len(marks) == 1:
            current = marks.pop().startswith("당")
        if current:
            tables.add(table)
    return tables


def ytd_note(parsed, source, caption):
    marker = current_tables(parsed)
    row = one_row([item for item in cell_rows(parsed, lambda r: len(r) in {3, 4}
                   and label(r[-3]) == label(caption), ("3개월", "누적")) if item[0] in marker])
    unit = currency_unit(parsed, "천원")
    quarter = row[2][-2]
    return {"caption": caption, "quarterWon": None if quarter in {"", "-"} else number(quarter) * unit,
            "yearToDate": sourced_amount(row, -1, source, unit),
            "basis": "reportedPretaxNoteRow", "normalizedOwnerEarningsAdjustmentWon": None}


def comparative_ytd_note(parsed, source, caption):
    wide = {table for table, rows in parsed.tables
            if any([label(c) for c in r] == ["구분", "당분기", "전분기"] for r in rows)
            and any([label(c) for c in r] == ["직전3개월", "누적", "직전3개월", "누적"] for r in rows)}
    row = one_row([r for r in cell_rows(parsed, lambda x: len(x) == 5 and label(x[0]) == label(caption)) if r[0] in wide])
    unit = currency_unit(parsed, "천원")
    quarter = row[2][1]
    return {"caption": caption, "quarterWon": None if quarter in {"", "-"} else number(quarter) * unit,
            "yearToDate": sourced_amount(row, 2, source, unit), "basis": "reportedPretaxNoteRow",
            "normalizedOwnerEarningsAdjustmentWon": None}


def issuer_statement(parsed, source, expected):
    text = compact(" ".join(parsed.content))
    if compact(expected) not in text:
        raise ValueError("period-specific dilution statement missing")
    return source | {"finding": "issuerStatesNoDilutiveSecuritiesForReportedPeriod",
                     "laterEventsVerified": False}


def financing_rows(parsed, source, issuer, series):
    permitted = ("회차", "미상환사채", "전환가능주식수", "전환가액")
    works = []
    for issue in series:
        row = one_row(cell_rows(parsed, lambda r: len(r) == 12 and r[1] == str(issue), permitted))
        table, index, cells = row
        before = {label(c) for n, rs in parsed.tables if n == table - 1 for r in rs for c in r}
        if not any(re.search(r"단위[:：]원[,，]주", c) for c in before):
            raise ValueError("missing won/share units on the cited issuance table")
        issuerrow = one_row(cell_rows(parsed, lambda r: len(r) == 10 and label(r[0]) == issuer and r[3] == cells[2],
                                      ("발행회사", "상환 여부")))
        outstanding, strike, shares = map(number, (cells[9], cells[8], cells[10]))
        if not strike > 0 or outstanding // strike != shares:
            raise ValueError("reported principal and conversion count do not reconcile")
        works.append(source | {"issuer": issuer, "series": issue, "issueDate": cells[2],
                               "outstandingFaceWon": outstanding, "reportedPriceWon": strike,
                               "reportedConvertibleShares": shares, "table": table, "row": index,
                               "issuerIdentityRow": issuerrow[1]})
    return works


def corporation(catalog):
    ids = set(re.findall(r"""openCorpInfoNew\(\s*['"]([0-9]{8})['"]\s*,""", catalog))
    if len(ids) != 1:
        raise ValueError("corporation identity not uniquely bound")
    return ids.pop()


def read_event(receipt, expected_corp):
    catalog = get_catalog(receipt)
    if corporation(catalog) != expected_corp:
        raise ValueError("issuer identity differs from original funding report")
    calls = set(re.findall(r'viewDoc\(\s*"' + receipt + r'"\s*,\s*"(\d+)"\s*,\s*"0"\s*,\s*"0"\s*,\s*"0"\s*,\s*"HTML"', catalog))
    if len(calls) != 1:
        raise ValueError("standalone DART HTML notice is not bound")
    params = {"rcpNo": receipt, "dcmNo": calls.pop(), "eleId": "0", "offset": "0", "length": "0", "dtd": "HTML"}
    raw = publisher.scan.fetch(VIEWER, params, attempts=1, timeout=12)
    doc = NoteTables()
    doc.feed(text_bytes(raw))
    doc.close()
    return doc, {"receipt": receipt, "source": VIEWER + "?" + urlencode(params),
                 "sectionSha256": sha256(raw).hexdigest(), "corpCode": expected_corp}


def event_field(doc, caption):
    return one_row(cell_rows(doc, lambda r: len(r) >= 2 and label(r[0]) == label(caption)))[2][1]


def event_won(doc, caption):
    row = one_row(cell_rows(doc, lambda r: len(r) == 3 and label(r[0]) == label(caption)))[2]
    if not row[2].startswith("KRW :"):
        raise ValueError("settlement currency is not verified as KRW")
    return number(row[1])


def read_buyback(receipt, expected_corp):
    doc, source = read_event(receipt, expected_corp)
    series = one_row(cell_rows(doc, lambda r: len(r) == 3 and r[0] == "전환사채(해외전환사채)" and r[2] == "회차"))
    return source | {"series": number(series[2][1]), "issueDate": event_field(doc, "발행일자"),
            "acquisitionDate": event_field(doc, "- 취득일자"), "conversionPriceWon": number(event_field(doc, "주당 전환가액(원)")),
            "coveredFaceWon": event_won(doc, "- 취득한 사채의 권면(전자등록)총액 (통화단위)"),
            "remainingFaceWon": event_won(doc, "3. 취득후 사채의 권면(전자등록)총액 (통화단위)"),
            "paidIncludingInterestWon": event_won(doc, "2. 사채 취득금액 (통화단위)"),
            "cancellationPlannedNotIndependentlyVerified": "등록채권말소" in compact(event_field(doc, "4. 만기전 취득사유 및 향후 처리방법"))}


def reconcile_subsidiary_buyback(balance, event, cutoff, parent):
    if balance["issuer"] == parent:
        raise ValueError("a parent instrument cannot be classified as subsidiary dilution")
    identity = (event["series"] == balance["series"] and event["issueDate"].replace("-", ".") == balance["issueDate"]
                and event["conversionPriceWon"] == balance["reportedPriceWon"])
    dates = "2026-09-30" < event["acquisitionDate"] <= cutoff and event["receipt"][:8] <= cutoff.replace("-", "")
    amounts = event["coveredFaceWon"] + event["remainingFaceWon"] == balance["outstandingFaceWon"]
    return {"quarterEnd": balance, "laterNotice": event,
            "state": ("issuerReportedNoBalanceAfterAcquisition" if identity and dates and amounts and
                      event["remainingFaceWon"] == 0 else "outstandingTermsUnreconciled"),
            "affectsParentShareDenominator": False}


def capital_details(code, open_note, as_of, lookups, parent_catalog):
    if code in {"037710", "317450"}:
        eps, src = open_note("56" if code == "037710" else "53", "주당이익")
        caption = ("희석잠재적보통주가 발행되어 있지 아니하므로" if code == "037710"
                   else "당기와 전기 중 희석증권을 보유하지 않으므로")
        return issuer_statement(eps, src, caption)
    if code == "089970":
        stocks, src = open_note("7", "주식의총수")
        issued = one_row(cell_rows(stocks, lambda r: len(r) == 5 and "발행주식의총수(Ⅱ-Ⅲ)" in label(r[0]),
                                 ("보통주식", "합계")))
        change = one_row(cell_rows(stocks, lambda r: len(r) == 3 and label(r[0]) == "2026년06월23일",
                                 ("행사일자", "전환된 보통주주식 수(주)")))
        before, after = number(change[2][1]), number(change[2][2])
        bridge, bridge_src = open_note("34", "자본금과주식발행초과금(연결)")
        close = one_row(cell_rows(bridge, lambda r: len(r) == 4 and label(r[0]) == "2026년9월30일",
                                  ("유통보통 주식수", "보통주 자본금")))
        bridge_rows, = (rows for table, rows in bridge.tables if table == close[0])
        start = [i for i, r in enumerate(bridge_rows) if len(r) == 4 and label(r[0]) == "2026년1월1일"]
        if len(start) != 1 or not 0 < close[1] - start[0] <= len(bridge_rows):
            raise ValueError("quarter-end share bridge does not identify the 2026 row group")
        matched = {label(r[0]): (close[0], i, r) for i, r in enumerate(bridge_rows, 1) if start[0] < i <= close[1]}
        keys = ("2026년1월1일", "전환상환우선주보통주전환", "주식매입선택권행사", "2026년9월30일")
        if set(matched) != set(keys) or close[1] - start[0] != len(keys):
            raise ValueError("quarter-end share bridge includes an unreconciled change")
        opening, conversion, exercised, closing = (number(matched[k][2][1]) for k in keys)
        if not 0 < before or conversion != after or opening + conversion + exercised != closing or closing != number(issued[2][1]):
            raise ValueError("completed conversion does not reconcile to the reported share balance")
        return {"issuer": "브이엠", "quarterEndCommonShares": sourced_amount(issued, 1, src), "convertedOn": "2026-06-23",
                "convertedPreferredShares": before, "commonSharesAlreadyIssued": sourced_amount(change, 2, src),
                "shareBridge": {k: sourced_amount(matched[v], 1, bridge_src) for k, v in zip(
                    ("opening", "converted", "optionsExercised", "closing"), keys, strict=True)},
                "additionalSharesForThisCompletedConversion": 0, "otherDilutionUnverified": True}
    if code == "131290":
        doc, src = open_note("45", "전환사채(연결)")
        required = ("발행회사", "발행가액", "전환가격(원/주)")
        issuer = one_row(cell_rows(doc, lambda r: len(r) == 3 and r[0] == "발행회사", required))
        face = one_row(cell_rows(doc, lambda r: len(r) == 3 and r[0] == "발행가액", required))
        price = one_row(cell_rows(doc, lambda r: len(r) == 3 and label(r[0]) == "전환가격(원/주)", required))
        share = one_row(cell_rows(doc, lambda r: len(r) == 3 and label(r[0]) == "전환시발행할주식의종류및주식수", required))
        rows = []
        for i in (1, 2):
            principal = number(face[2][i].removesuffix("원"))
            strike = number(price[2][i].removesuffix("원"))
            count = number(re.search(r"보통주\s*([0-9,]+)주$", share[2][i])[1])
            if strike <= 0 or principal // strike != count or issuer[2][i] not in {"티에스이", "타이거일렉"}:
                raise ValueError("issue terms are not reconciled to the printed share count")
            rows.append(src | {"issuer": issuer[2][i], "originalFaceWon": principal,
                               "reportedPriceWon": strike, "reportedConvertibleShares": count,
                               "affectsParentShareDenominator": issuer[2][i] == "티에스이",
                               "currentFloorAndSettlementUnverified": True})
        child_receipt = lookups["219130"]["recentReceipt"]
        funding, child_src = open_section(get_catalog(child_receipt), child_receipt, "29", "증권의발행")
        child, = financing_rows(funding, child_src, "타이거일렉", (1,))
        child_group, = (r for r in rows if r["issuer"] == child["issuer"])
        if child["reportedConvertibleShares"] != child_group["reportedConvertibleShares"]:
            raise ValueError("subsidiary disclosure conflicts with the parent note")
        return {"groupNoteInstruments": rows, "subsidiaryIssuerCrosscheck": child}
    if code == "053300":
        options, src = open_note("50", "주식기준보상(연결)")
        marker = current_tables(options)
        closing = one_row([r for r in cell_rows(options, lambda r: len(r) == 5 and r[0] == "분기말",
                                               ("와이즈버즈", "한국정보인증", "주식선택권 수량")) if r[0] in marker])
        if not any([label(c) for c in row[1:]] == ["와이즈버즈", "한국정보인증"]
                   for no, rs in options.tables if no == closing[0] for row in rs):
            raise ValueError("option issuer columns are unbound")
        wise_receipt = lookups["273060"]["recentReceipt"]
        wise_catalog = get_catalog(wise_receipt)
        funding, wise_src = open_section(wise_catalog, wise_receipt, "32", "증권의발행")
        wise = financing_rows(funding, wise_src, "와이즈버즈", (2, 3))
        notices = [read_buyback(r, corporation(wise_catalog)) for r in ("20261130900851", "20261130900864")]
        event_doc, event_src = read_event("20261215901617", corporation(parent_catalog))
        target = one_row(cell_rows(event_doc, lambda row: len(row) == 5 and label(row[1]) == "회사명(국적)"))[2][2]
        acquisition = event_src | {"target": target, "announcedCostWon": number(event_field(event_doc, "취득금액(원)")),
                                   "method": event_field(event_doc, "4. 취득방법"),
                                   "announcedCompletionDate": event_field(event_doc, "6. 취득예정일자"),
                                   "completionVerified": False, "excludedFromSameDayApproval": True}
        return {"parentQuarterEndOptions": sourced_amount(closing, 3, src),
                "subsidiaryQuarterEndOptions": sourced_amount(closing, 1, src), "optionSettlementUnverified": True,
                "subsidiaryBonds": [reconcile_subsidiary_buyback(q, n, as_of, "한국정보인증")
                                    for q, n in zip(wise, notices, strict=True)], "afterPeriodAcquisitionNotice": acquisition}
    return {"status": "issuerSpecificShareBasisUnverified"}


def earnings_details(code, open_note):
    if code == "131290":
        finance, finance_src = open_note("58", "금융수익및금융비용(연결)")
        other, other_src = open_note("57", "기타수익및기타비용(연결)")
        return {"candidates": [comparative_ytd_note(finance, finance_src, "파생상품평가이익"),
                               comparative_ytd_note(finance, finance_src, "파생상품평가손실"),
                               comparative_ytd_note(other, other_src, "유형자산처분이익")]}
    if code == "083650":
        financial, src = open_note("57", "금융수익및금융비용(연결)")
        other, other_src = open_note("56", "기타수익및기타비용(연결)")
        income, income_src = open_note("21", "연결포괄손익계산서")
        pretax = amount_columns(income, income_src, "법인세비용차감전순이익(손실)", "원", headers=("누적", "3개월"),
                               length=5, column=2)
        gain = ytd_note(financial, src, "파생상품평가이익(금융수익)")
        return {"reportedPretaxYearToDate": pretax, "candidates": [gain,
                ytd_note(financial, src, "파생상품평가손실(금융원가)"), ytd_note(other, other_src, "유형자산처분이익")],
                "grossGainPctOfReportedPretax": round(100 * gain["yearToDate"]["value"] / pretax["value"], 2)
                if pretax["value"] > 0 else None, "allowNettingOrNormalizing": False}
    if code == "053300":
        detail, src = open_note("56", "기타수익및비용(연결)")
        gain = amount_columns(detail, src, "유형자산처분이익", "원", headers=("당분기", "전분기"), length=3, column=1)
        return {"candidates": [{"caption": "유형자산처분이익", "reportedCurrentColumn": gain,
                                "durationNotExplicitlyLabeled": True, "normalizedOwnerEarningsAdjustmentWon": None}]}
    specs = {"037710": ("53", "기타수익과기타비용", ("유형자산처분손실",)),
             "317450": ("50", "기타영업외이익과기타영업외비용(연결)", ("유형자산처분이익", "유형자산처분손실"))}
    if code in specs:
        sid, topic, captions = specs[code]
        parsed, src = open_note(sid, topic)
        return {"candidates": [ytd_note(parsed, src, caption) for caption in captions]}
    return {"status": "afterTaxAttributableAdjustmentUnverified"}


def study():
    feed = published("data/daily-valuation-review.json")
    handoff = published("research/growth-selection-handoff-latest.json")
    ledger = published("research/growth-selection-latest.json")
    receipts, _ = recoverable_receipts(feed, handoff)

    def one(code):
        row = feed["companies"][code]
        entry = ledger["rows"][code]
        receipt = entry["recentReceipt"]
        if row["discovery"]["automaticReview"]["receiptBasis"]["recent"]["receipt"] != receipt:
            raise ValueError("inconsistent evidence receipt")
        catalog = get_catalog(receipt)

        def open_note(section, title):
            return open_section(catalog, receipt, section, title)

        out = {"name": row["name"], "scope": entry["scope"], "receipt": receipt,
               "valuationStatusUnchanged": row["status"], "normalizedOwnerEarningsAdjustmentWon": None,
               "valuationShareDenominatorApproved": False}
        for area in ("earnings", "capital"):
            try:
                out[area] = (earnings_details(code, open_note) if area == "earnings"
                             else capital_details(code, open_note, feed["asOf"], ledger["rows"], catalog))
            except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
                out[area] = {"status": "sourceOrRowUnverified", "reason": str(error)}
        return code, out

    companies = dict(publisher.scan.parallel(one, sorted({x["code"] for x in receipts.values()}), workers=3))
    return {"mode": "readOnlyDartEarningsAndCapitalTrace", "incident": INCIDENT, "asOf": feed["asOf"],
            "periodEnd": "2026-09-30", "executionEnabled": False, "coversFullOriginals": False,
            "usedForValuation": False, "companies": companies}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(publisher.ROOT.resolve()):
        parser.error("research output must not replace published files")
    result = study()
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({c: {k: r[k].get("status", "evidenceRead") for k in ("earnings", "capital")}
                      for c, r in result["companies"].items()}))


if __name__ == "__main__":
    main()
