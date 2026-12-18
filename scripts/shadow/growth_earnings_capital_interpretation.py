"""Interpret dated, identified disclosures without certifying normal earnings or current dilution."""

from collections import defaultdict
from datetime import date
import re
from urllib.parse import parse_qs, urlsplit

import growth_filing_notes as notes


SCOPES = {"CFS", "OFS"}
SCALES = {"원": 1, "천원": 1000, "백만원": 1_000_000}
UNIT = re.compile(r"단위[:：](백만원|천원|원)(?:[,，]주)?\)?$")
GROUPS = {"유형자산처분": "tangibleDisposal", "무형자산처분": "intangibleDisposal",
          "투자부동산처분": "investmentPropertyDisposal", "파생상품평가": "derivativeValuation"}
FIELDS = {stem + suffix: (group, side) for stem, group in GROUPS.items()
          for suffix, side in (("이익", "gain"), ("손실", "loss"))}
CURRENT = {"당분기", "당반기"}
PRIOR = {"전분기", "전반기"}
CAPITAL_NOTE = re.compile(r"자본금(?:과|및)주식발행초과금(?:\(연결\))?$")
OPTIONS_NOTE = re.compile(r"주식기준보상(?:\(연결\))?$")
EPS_NOTE = re.compile(r"(?:기본)?주당(?:순)?이익(?:\(연결\))?$")
EPS_TEXT = ("희석잠재적보통주가발행되어있지아니하므로", "당기와전기중희석증권을보유하지않으므로")
CONVERTED = {"전환상환우선주보통주전환", "상환전환우선주보통주전환", "전환상환우선주의보통주전환", "상환전환우선주의보통주전환"}
EXERCISED = {"주식매입선택권행사", "주식매수선택권행사", "주식선택권행사"}


def number(text):
    if not isinstance(text, str):
        return None
    s = text.strip()
    if re.fullmatch(r"\(\d[\d,]*\)", s):
        s = "-" + s[1:-1]
    if not re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+)", s):
        return None
    value = int(s.replace(",", ""))
    return value if abs(value) < 2**53 else None


def count(value, minimum=0):
    return type(value) is int and minimum <= value < 2**53


def name(value):
    return re.sub(r"^(?:주식회사|\(주\)|㈜)|(?:주식회사|\(주\)|㈜)$", "", notes.compact(value)) if isinstance(value, str) else ""


def caption(value):
    return re.sub(r"\((?:금융수익|금융원가|금융비용)\)$", "", notes.compact(value))


def tables_in_scope(blocks, scope):
    """Bind table rows to a report scope, note, period marker and printed currency unit."""
    expected = "연결재무제표주석" if scope == "CFS" else "재무제표주석"
    tables, region, topic, period, scale = defaultdict(list), None, None, None, None
    texts = []
    for block, (kind, cells, table) in enumerate(blocks, 1):
        values = [notes.compact(c).strip("<>") for c in cells]
        if kind != "row" and len(values) == 1:
            if notes.heading(cells[0]) or re.match(r"^[IVXⅣⅤⅥⅦⅧⅨⅩ]+\.", values[0]):
                region, topic, period, scale = notes.heading(cells[0]), None, None, None
            elif re.match(r"^\d+(?:-\d+)?[.)]", values[0]):
                topic, period, scale = re.sub(r"^\d+(?:-\d+)?[.)]", "", values[0]), None, None
            elif kind == "heading":
                topic, period, scale = values[0], None, None
        if region != expected:
            continue
        markers = set(values) & (CURRENT | PRIOR | {"당분기말", "전기말", "당반기말"})
        if markers:
            period = ("comparative" if len(markers) == 2 and markers & CURRENT and markers & PRIOR else
                      next(iter(markers)) if len(markers) == 1 else None)
        units = {m[1] for v in values if (m := UNIT.search(v))}
        if units:
            scale = SCALES[next(iter(units))] if len(units) == 1 else None
        if kind == "row" and table:
            tables[table].append((block, values, topic, period, scale))
        elif len(values) == 1:
            texts.append((block, values[0], topic))
    return tables, texts


def earnings_summary(candidates, pretax=None):
    grouped = defaultdict(lambda: defaultdict(list))
    ambiguous = []
    for row in candidates:
        field = FIELDS.get(caption(row["caption"]))
        if field and row.get("duration") == "unverified":
            ambiguous.append(row)
        elif field and type(row.get("printedWon")) is int:
            group, side = field
            if side == "gain" and row["printedWon"] < 0:
                ambiguous.append(row)
                continue
            grouped[group][side].append(row | {"reportedEffectWon": row["printedWon"] if side == "gain" else -abs(row["printedWon"])})
    groups = {}
    for group, sides in sorted(grouped.items()):
        entries = {side: rows[0] for side, rows in sides.items() if len(rows) == 1}
        ambiguous.extend(row for rows in sides.values() if len(rows) != 1 for row in rows)
        if not entries:
            continue
        net = (entries["gain"]["reportedEffectWon"] + entries["loss"]["reportedEffectWon"]
               if set(entries) == {"gain", "loss"} else None)
        # Both rows must describe the same note table, not two overlapping disclosures.
        if net is not None and (entries["gain"].get("tableIdentity") is None or
                                entries["gain"].get("tableIdentity") != entries["loss"].get("tableIdentity")):
            net = None
        item = {"entries": entries, "reportedNetPretaxWon": net,
                "treatment": "hedgeAndAttributionNeeded" if group == "derivativeValuation" else "disposalGainReviewNoLossAddback",
                "afterTaxOwnerAdjustmentWon": None,
                "grossGainStressCandidateWon": entries["gain"]["reportedEffectWon"] if group != "derivativeValuation" and "gain" in entries else None}
        if count(pretax, 1) and "gain" in entries:
            item["grossGainPctOfReportedPretax"] = round(100 * entries["gain"]["reportedEffectWon"] / pretax, 2)
        groups[group] = item
    if not groups and not ambiguous:
        return None
    return {"schema": 1, "basis": "reportedInterimPretaxComponents", "usedForValuation": False,
            "groups": groups, "reportedPretaxWon": pretax if count(pretax, 1) else None,
            "unclassifiedDurationOrSign": ambiguous[:8], "allEarningsAdjustmentsVerified": False}


def earnings_candidates(tables):
    rows = []
    for table, entries in tables.items():
        current_header = any(v[-2:] in (["3개월", "누적"], ["직전3개월", "누적"]) and p in CURRENT
                             for _, v, _, p, _ in entries)
        wide_header = (any(v == ["구분", "당분기", "전분기"] or v == ["구분", "당반기", "전반기"] for _, v, _, _, _ in entries)
                       and any(v[-4:] in (["직전3개월", "누적", "직전3개월", "누적"], ["3개월", "누적", "3개월", "누적"])
                               for _, v, _, _, _ in entries))
        for block, v, _, period, scale in entries:
            if not scale:
                continue
            if current_header and period in CURRENT and len(v) in {3, 4}:
                label, value = v[-3], v[-1]
            elif wide_header and period == "comparative" and len(v) == 5:
                label, value = v[0], v[2]
            else:
                continue
            n = number(value)
            if caption(label) in FIELDS and n is not None and abs(n * scale) < 2**53:
                rows.append({"caption": label, "printedWon": n * scale, "printed": value, "unitWon": scale,
                             "sourceBlock": block, "tableIdentity": table, "duration": "yearToDate"})
    return rows


def share_bridge(opening, converted, exercised, closing, reported_common, listed=None):
    if (not count(opening, 1) or not count(converted) or not count(exercised) or not count(closing, 1) or
            not count(reported_common, 1) or not (converted or exercised) or opening + converted + exercised != closing or
            closing != reported_common):
        return None
    result = {"state": "completedChangesIncludedInReportedShares", "openingCommonShares": opening,
              "convertedCommonShares": converted, "exercisedOptionShares": exercised, "closingCommonShares": closing,
              "additionalSharesForCompletedChanges": 0, "otherDilutionUnverified": True,
              "reportedIncreasePct": round(100 * (closing - opening) / opening, 2), "usedForValuation": False}
    if count(listed, 1):
        result.update(verifiedListedShares=listed, listedMinusPeriodCommon=listed - closing,
                      latestShareBasisVerified=False)
    return result


def original_common_shares(blocks, end):
    """Read the separately dated common-share total when the stock table is unambiguous."""
    end_date = date.fromisoformat(end)
    marker = re.compile(rf"기준일[:：]{end_date.year}년0?{end_date.month}월0?{end_date.day}일")
    region, dated, shares_unit = False, False, False
    tables = defaultdict(list)
    for block, (kind, cells, table) in enumerate(blocks, 1):
        row = [notes.compact(c) for c in cells]
        if kind != "row" and len(row) == 1 and (kind == "heading" or re.match(r"^\d+[.)]", row[0])):
            region = bool(re.fullmatch(r"(?:(?:\d+|[가-하])[.)])?주식의총수(?:등|현황)?", row[0]))
            dated, shares_unit = False, False
        if not region:
            continue
        combined = "".join(row)
        if "기준일" in combined:
            dated = bool(marker.search(combined))
        if "단위:" in combined or "단위：" in combined:
            shares_unit = bool(re.search(r"단위[:：]주(?:\)|$)", combined))
        if kind == "row" and table and dated and shares_unit:
            tables[table].append((block, row))
    found = []
    for table, entries in tables.items():
        header = any((len(r) == 5 and r[1] in {"보통주식", "보통주"} and r[3] == "합계") or
                     (len(r) == 3 and r[0] in {"보통주식", "보통주"} and r[2] == "합계") for _, r in entries)
        if not header:
            continue
        for block, row in entries:
            if len(row) == 5 and re.search(r"발행주식의총수\((?:Ⅱ-Ⅲ|II-III)\)", row[0]):
                common, total = number(row[1]), number(row[3])
                if count(common, 1) and count(total, common):
                    found.append({"commonShares": common, "sourceBlock": block, "table": table, "periodEnd": end})
    return found[0] if len(found) == 1 else None


def dated_stock_rows(tables, end, reported_common, listed):
    def date_label(raw):
        m = re.fullmatch(r"(\d{4})년(\d{1,2})월(\d{1,2})일", raw)
        if m:
            try:
                return date(*map(int, m.groups())).isoformat()
            except ValueError:
                return None
        return None

    found = []
    for table, entries in tables.items():
        texts = {v for _, row, _, _, _ in entries for v in row}
        if not {"유통보통주식수", "보통주자본금"} <= texts or not any(CAPITAL_NOTE.search(t or "") for _, _, t, _, _ in entries):
            continue
        closing = [i for i, (_, row, _, _, _) in enumerate(entries) if len(row) == 4 and date_label(row[0]) == end]
        opening = [i for i, (_, row, _, _, _) in enumerate(entries) if len(row) == 4 and date_label(row[0]) == end[:4] + "-01-01"]
        if len(closing) != 1 or len(opening) != 1 or closing[0] <= opening[0]:
            continue
        selected = entries[opening[0]:closing[0]+1]
        if any(len(row) != 4 for _, row, _, _, _ in selected):
            continue
        movements = {"converted": [], "exercised": []}
        for block, row, _, _, _ in selected[1:-1]:
            key = "converted" if row[0] in CONVERTED else "exercised" if row[0] in EXERCISED else None
            if key is None:
                break
            movements[key].append((block, number(row[1])))
        else:
            if any(len(v) > 1 or any(not count(n) for _, n in v) for v in movements.values()):
                continue
            converted, exercised = (v[0][1] if v else 0 for v in movements.values())
            result = share_bridge(number(selected[0][1][1]), converted, exercised, number(selected[-1][1][1]),
                                  reported_common, listed)
            if result:
                found.append(result | {"table": table, "sourceBlocks": [r[0] for r in selected], "periodEnd": end})
    return found[0] if len(found) == 1 else None


def period_dilution_statement(texts):
    found = [{"sourceBlock": block, "text": text[:160], "state": "issuerReportsNoDilutiveSecuritiesForPeriod",
              "currentDilutionVerified": False, "usedForValuation": False}
             for block, text, topic in texts if EPS_NOTE.search(topic or "") and any(p in text for p in EPS_TEXT) and
             not any(word in text for word in ("종속회사", "종속기업"))]
    return found[0] if len(found) == 1 else None


def option_counts(tables, parent):
    parent = name(parent)
    found = []
    if not parent:
        return None
    for table, entries in tables.items():
        headers = [v for _, v, topic, _, _ in entries if OPTIONS_NOTE.search(topic or "") and len(v) == 3 and
                   len({name(v[1]), name(v[2])}) == 2 and parent in {name(v[1]), name(v[2])}]
        field_headers = [v for _, v, _, _, _ in entries if len(v) == 5 and v[1] == v[3] == "주식선택권수량"]
        closing = [(b, v) for b, v, _, p, _ in entries if p in CURRENT and len(v) == 5 and v[0] in {"분기말", "반기말"}]
        if len(headers) != 1 or len(field_headers) != 1 or len(closing) != 1:
            continue
        issuers = [name(s) for s in headers[0][1:]]
        block, row = closing[0]
        values = [number(row[1]), number(row[3])]
        if not all(count(v) for v in values):
            continue
        found.append({"state": "reportedPeriodEndOptions", "parentOptions": values[issuers.index(parent)],
                      "otherIssuerOptions": values[1-issuers.index(parent)], "otherIssuer": issuers[1-issuers.index(parent)],
                      "sourceBlock": block, "table": table, "settlementAndCurrentBalanceVerified": False, "usedForValuation": False})
    return found[0] if len(found) == 1 else None


def instrument_exposure(terms):
    """Separate reported issue terms from period-end balances; never sum both representations."""
    rows = []
    for t in terms:
        if t.get("issuerRelation") not in {"parent", "otherIssuer"} or t.get("includedInParentShareBasis") is not False:
            continue
        receipt, source = t.get("receipt"), t.get("source")
        digest = t.get("documentSha256") or t.get("sectionSha256")
        if (not isinstance(receipt, str) or not re.fullmatch(r"\d{14}", receipt) or not isinstance(source, str) or
                not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest) or not name(t.get("issuer"))):
            continue
        url = urlsplit(source)
        if url.scheme != "https" or url.netloc != "dart.fss.or.kr" or parse_qs(url.query).get("rcpNo") != [receipt]:
            continue
        period = "reportedOutstandingFaceWon" in t
        keys = ("reportedOutstandingFaceWon", "reportedConversionPriceWon", "reportedConvertibleShares") if period else (
            "reportedIssueFaceWon", "reportedIssuePriceWon", "reportedIssueShares")
        face, strike, shares = (t.get(k) for k in keys)
        if not count(face) or not count(strike, 1) or not count(shares):
            continue
        if face // strike != shares:
            continue
        rows.append({"issuer": t.get("issuer"), "issuerRelation": t["issuerRelation"],
                     "basis": "periodEndBalanceTerms" if period else "originalIssueTerms",
                     "reportedFaceWon": face, "reportedConversionPriceWon": strike, "reportedConvertibleShares": shares,
                     "receipt": t.get("receipt"), "source": t.get("source"),
                     "evidenceSha256": digest, "evidenceKind": "fullOriginal" if t.get("documentSha256") else "viewerSection",
                     "series": t.get("series"), "periodEnd": t.get("periodEnd"),
                     "parentShareTreatment": "excludeOtherIssuer" if t["issuerRelation"] == "otherIssuer" else "currentTermsUnverified",
                     "currentMaximumDilutionVerified": False, "usedForValuation": False})
    return rows[:8]


def interpret_original(blocks, facts, issuer, listed=None, pretax=None):
    if facts.get("scope") not in SCOPES or facts.get("hasInterim") is not True:
        return {}
    end = facts.get("periodEnd")
    if not isinstance(end, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end):
        return {}
    tables, texts = tables_in_scope(blocks, facts["scope"])
    result = {}
    if candidates := earnings_summary(earnings_candidates(tables), pretax):
        result["earnings"] = candidates
    common = (facts.get("reportedShares") or {}).get("commonIssuedShares")
    original_total = original_common_shares(blocks, end)
    if original_total and common is not None and common != original_total["commonShares"]:
        common = None
    elif original_total:
        common = original_total["commonShares"]
    bridge = dated_stock_rows(tables, end, common, listed)
    if bridge:
        bridge["independentCommonBasis"] = original_total or {"commonShares": common, "source": "datedOpenDartShareCount"}
    capital = {k: v for k, v in (("shareBridge", bridge),
                                ("periodStatement", period_dilution_statement(texts)),
                                ("options", option_counts(tables, issuer))) if v}
    if capital.get("periodStatement") and capital.get("options", {}).get("parentOptions"):
        capital["periodStatement"]["potentialInstrumentAlsoReported"] = True
    if capital:
        result["dilution"] = capital
    return result
