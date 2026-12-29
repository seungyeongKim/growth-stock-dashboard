"""Describe verified evidence separately from the existing valuation result."""

import base64
from datetime import date
import re

import growth_filing_notes as notes
import growth_earnings_capital_interpretation as interpretation
from growth_derivative_bridge import interim_bridge


TOPICS = ("earnings", "cash", "dilution")
RECEIPT = re.compile(r"[0-9]{14}")
SHA = re.compile(r"[a-f0-9]{64}")
FIELDS = {
    "cfoWon": "영업활동현금흐름", "tangibleSpendWon": "유형자산 취득", "intangibleSpendWon": "무형자산 취득",
    "leaseSpendWon": "재무활동 리스 지급", "cashTaxPaidWon": "납부 법인세", "pretaxWon": "세전이익",
}
CHECKS = {
    "earnings": "일회성 손익을 해당 누적 기간의 세후 지배주주 귀속 금액으로 재무제표와 대조.",
    "cash": "같은 회계 범위의 영업현금·투자지출·현금세·리스 지급액을 원문과 대조.",
    "dilution": "발행 법인별로 잔액·최저 전환가·행사·상환과 당일 상장주식 수를 대조.",
}
TABLE_FIELDS = {
    "발행회사": "issuer", "발행가액": "face", "전환가격(원/주)": "strike",
    "전환가액(원/주)": "strike", "전환시발행할주식의종류및주식수": "shares",
}
BALANCE_HEADERS = {"회차", "미상환사채", "전환가액", "전환가능주식수"}
BALANCE_HINT = re.compile(r"미상환(?:된|인)?전환사채|전환사채.{0,10}미상환")
INVALID_ARCHIVE = {"documentArchiveSizeInvalid", "documentArchiveUnreadable", "receiptDocumentUnavailableOrAmbiguous"}


def legal_name(name):
    if not isinstance(name, str):
        return ""
    return re.sub(r"^(?:주식회사|\(주\)|㈜)|(?:주식회사|\(주\)|㈜)$", "", notes.compact(name))


def positive(value):
    return type(value) is int and value > 0


def printed_integer(text, suffix):
    match = re.fullmatch(r"([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)" + suffix, notes.compact(text))
    return int(match[1].replace(",", "")) if match else None


def issue_terms(blocks, parent_name):
    """Read only a table with explicit issuer columns and consistent printed issue terms."""
    parent = legal_name(parent_name)
    tables = {}
    for location, (kind, cells, table) in enumerate(blocks, 1):
        if kind == "row" and table and len(cells) >= 2 and (key := TABLE_FIELDS.get(notes.compact(cells[0]))):
            tables.setdefault(table, {}).setdefault(key, []).append((location, cells[1:]))
    result, seen = [], set()
    for table, fields in tables.items():
        if set(fields) != {"issuer", "face", "strike", "shares"} or any(len(rows) != 1 for rows in fields.values()):
            continue
        row = {key: rows[0][1] for key, rows in fields.items()}
        if len({len(cells) for cells in row.values()}) != 1:
            continue
        for issuer, face, strike, shares in zip(row["issuer"], row["face"], row["strike"], row["shares"], strict=True):
            issuer = legal_name(issuer)
            face = printed_integer(face, "원")
            strike = printed_integer(strike, "원?")
            number = re.search(r"보통주([0-9,]+주)$", notes.compact(shares))
            shares = printed_integer(number[1], "주") if number else None
            key = issuer, face, strike, shares
            if (not issuer or key in seen or not all(positive(n) for n in (face, strike, shares)) or face // strike != shares):
                continue
            seen.add(key)
            relation = "issuerUnbound" if not parent else "parent" if issuer == parent else "otherIssuer"
            result.append({"issuer": issuer, "reportedIssueFaceWon": face, "reportedIssuePriceWon": strike,
                           "reportedIssueShares": shares, "table": table,
                           "sourceBlocks": {key: rows[0][0] for key, rows in fields.items()},
                           "issuerRelation": relation, "reviewState": share_activity_context(issuer=relation),
                           "includedInParentShareBasis": False, "outstandingAndMinimumPriceVerified": False})
    return result


def funding_review(blocks, parent_name, period_end):
    """Bind the standard debt table to its nearby dated unit row and explicit issuer listing."""
    year, month, day = (int(x) for x in date.fromisoformat(period_end).isoformat().split("-"))
    marker = re.compile(rf"기준일[:：]{year}년0?{month}월0?{day}일.*단위[:：](원|천원|백만원)[,，]주")
    scales = {"원": 1, "천원": 1000, "백만원": 1_000_000}
    tables = {}
    for location, (kind, cells, table) in enumerate(blocks, 1):
        if kind == "row" and table:
            tables.setdefault(table, []).append((location, cells))
    names = {}
    for rows in tables.values():
        if not any(len(r) == 10 and {"발행회사", "발행일자", "만기일", "상환여부"} <= {notes.compact(c) for c in r} for _, r in rows):
            continue
        for _, row in rows:
            if len(row) == 10 and re.fullmatch(r"\d{4}\.\d\d\.\d\d", row[3]) and row[2] == "사모":
                names.setdefault((row[3], row[7]), set()).add(legal_name(row[0]))
    result, seen, candidate_tables, unmatched_tables = [], set(), 0, 0
    for table, rows in tables.items():
        headers = {notes.compact(c) for _, r in rows for c in r}
        if not ({"미상환사채", "전환가액"} <= headers or
                {"회차", "전환가능주식수"} <= headers or any(BALANCE_HINT.search(c) for c in headers)):
            continue
        candidate_tables += 1
        units = {match[1] for _, r in tables.get(table - 1, []) if (match := marker.search(notes.compact(" ".join(r))))}
        if not BALANCE_HEADERS <= headers or len(units) != 1:
            unmatched_tables += 1
            continue
        scale = scales[units.pop()]
        matched, rejected = False, False
        for location, row in rows:
            if not row or "전환사채" not in notes.compact(row[0]):
                continue
            if len(row) != 12 or not re.fullmatch(r"[0-9]+", row[1]) or row[5] != "보통주":
                rejected = True
                continue
            issuers = names.get((row[2], row[3]), set())
            if len(issuers) != 1 or not (issuer := next(iter(issuers))):
                rejected = True
                continue
            strike, balance, shares = (printed_integer(row[i], "") for i in (8, 9, 10))
            if balance is not None:
                balance *= scale
            if not positive(strike) or balance is None or shares is None or balance // strike != shares:
                rejected = True
                continue
            matched = True
            key = issuer, row[1], row[2], row[3]
            if key in seen:
                continue
            seen.add(key)
            parent = legal_name(parent_name)
            relation = "issuerUnbound" if not parent else "parent" if issuer == parent else "otherIssuer"
            result.append({"issuer": issuer, "series": int(row[1]), "issueDate": row[2], "periodEnd": period_end,
                           "reportedOutstandingFaceWon": balance, "reportedConversionPriceWon": strike,
                           "reportedConvertibleShares": shares, "sourceBlock": location, "table": table, "balanceScaleWon": scale,
                           "issuerRelation": relation, "reviewState": share_activity_context(issuer=relation, retained_before=bool(balance)),
                           "includedInParentShareBasis": False, "subsequentBalanceAndMinimumPriceVerified": False})
        if not matched or rejected:
            unmatched_tables += 1
    return result, {"candidateTables": candidate_tables, "unmatchedTables": unmatched_tables,
                    "balanceTextHint": any(BALANCE_HINT.search(notes.compact(c)) for kind, cells, _ in blocks
                                           if kind != "row" for c in cells)}


def funding_terms(blocks, parent_name, period_end):
    return funding_review(blocks, parent_name, period_end)[0] if isinstance(period_end, str) else []


def classify_balance(blocks, period, issuer_name):
    issue = issue_terms(blocks, issuer_name)
    balances, observed = funding_review(blocks, issuer_name, period)
    count = sum(b["issuerRelation"] == "parent" for b in balances)
    exact = sum(b["issuerRelation"] == "parent" and b["balanceScaleWon"] == 1 for b in balances)
    other = sum(b["issuerRelation"] == "otherIssuer" for b in balances)
    if exact:
        state = "reviewableParentBalance"
    elif count:
        state = "parentBalanceReportedInScaledUnits"
    elif observed["unmatchedTables"] or (observed["balanceTextHint"] and not balances) or any(
            b["issuerRelation"] == "issuerUnbound" for b in balances):
        state = "balanceTableUnreconciled"
    elif other:
        state = "otherIssuerBalanceOnly"
    elif issue:
        state = "issueTermsOnly"
    else:
        state = "noBalanceEvidenceObserved"
    return balances + issue, {"state": state, "parentBalanceCount": count, "otherIssuerBalanceCount": other} | observed


def original_review(raw, facts, session, issuer_name, *, listed=None, pretax=None):
    """Expose collection, recognition and issuer-binding gaps without certifying absence of CBs."""
    raw = raw or {}
    receipt = (facts or {}).get("recentReceipt")
    period = (facts or {}).get("periodEnd")
    context = {"usedForValuation": False}
    if isinstance(receipt, str) and RECEIPT.fullmatch(receipt) and receipt[:8] < session.replace("-", ""):
        context.update(receipt=receipt, source=notes.PUBLIC + receipt)
    if raw.get("issue") == "openDartRequestFailed":
        return [], context | {"state": "originalCollectionFailed"}
    if "originalDocuments" not in raw and not raw.get("issue"):
        return [], context | {"state": "originalNotRequested"}
    try:
        valid_period = isinstance(period, str) and date.fromisoformat(period).isoformat() == period
    except ValueError:
        valid_period = False
    if not valid_period or "receipt" not in context:
        return [], context | {"state": "reportBasisUnverified"}
    docs = raw.get("originalDocuments")
    item = docs.get(receipt) if isinstance(docs, dict) else None
    if item is None:
        return [], context | {"state": "originalCollectionFailed"}
    try:
        if not isinstance(item, dict) or item.get("issue") in INVALID_ARCHIVE:
            raise ValueError("invalid archive metadata")
        if item.get("issue"):
            return [], context | {"state": "originalCollectionFailed"}
        if item.get("receipt") != receipt:
            raise ValueError("receipt mismatch")
        encoded = item["zipBase64"]
        if not isinstance(encoded, str) or len(encoded) > 4 * ((notes.MAX_ZIP + 2) // 3):
            raise ValueError("invalid archive size")
        zipped = base64.b64decode(encoded, validate=True)
        if notes.sha(zipped) != item.get("archiveSha256"):
            raise ValueError("archive digest mismatch")
        body = notes.unwrap(zipped, receipt)
        parser = notes.Blocks()
        parser.feed(notes.text_bytes(body))
        parser.close()
        parser.flush()
        if not parser.blocks:
            raise ValueError("no original report blocks")
    except (KeyError, ValueError, TypeError, OSError):
        return [], context | {"state": "originalVerificationFailed"}
    digest = notes.sha(body)
    terms, diagnostic = classify_balance(parser.blocks, period, issuer_name)
    derivative = interim_bridge(parser.blocks, facts.get("scope")) if facts.get("hasInterim") is True else None
    if derivative is not None:
        if positive(pretax):
            derivative.update(reportedPretaxWon=pretax, derivativeNetPctOfReportedPretax=round(100 * derivative["derivativeNetWon"] / pretax, 2))
        diagnostic["derivativeBridge"] = derivative | {"receipt": receipt, "documentSha256": digest,
                                                       "source": notes.PUBLIC + receipt, "periodEnd": period}
    bound_terms = [r | {"receipt": receipt, "documentSha256": digest, "source": notes.PUBLIC + receipt} for r in terms]
    interpreted = interpretation.interpret_original(parser.blocks, facts, issuer_name, listed, pretax)
    if instruments := interpretation.instrument_exposure(bound_terms):
        capital = interpreted.setdefault("dilution", {})
        capital["instruments"] = instruments
        if capital.get("periodStatement") and any(t["issuerRelation"] == "parent" and t["reportedConvertibleShares"] > 0 for t in instruments):
            capital["periodStatement"]["potentialInstrumentAlsoReported"] = True
    if interpreted:
        diagnostic["interpretation"] = {k: v | {"receipt": receipt, "source": notes.PUBLIC + receipt,
                                         "documentSha256": digest, "periodEnd": period, "scope": facts.get("scope"), "usedForValuation": False}
                                        for k, v in interpreted.items()}
    return bound_terms, context | {"documentSha256": digest} | diagnostic


def topic_rows(progress, facts, session):
    findings = {"earnings": {}, "dilution": {}}
    current = {facts.get(k) for k in ("annualReceipt", "recentReceipt", "priorPeriodReceipt")}
    current.update(event.get("receipt") for event in (facts.get("eventFlags") or []) if isinstance(event, dict))
    for receipt, doc in (progress or {}).items():
        digest = doc.get("documentSha256")
        if (receipt not in current or not RECEIPT.fullmatch(receipt) or receipt[:8] >= session.replace("-", "") or
                doc.get("scope") != facts.get("scope") or not isinstance(digest, str) or not SHA.fullmatch(digest)):
            continue
        for row in doc.get("page", []):
            category, key = row.get("category"), row.get("id")
            if category not in findings or not isinstance(key, str) or not SHA.fullmatch(key):
                continue
            if not row.get("amountTokensUnverified"):
                continue
            findings[category].setdefault((receipt, key), {
                "receipt": receipt, "documentSha256": digest, "source": notes.PUBLIC + receipt,
                "findingId": key, "sourceBlock": row.get("block"),
                "unverifiedPrintedTokens": row["amountTokensUnverified"][:8]})
    return findings


def share_activity_context(*, issuer, retained_before=False, closed_or_issued=False, already_in_issued=False, now_verified=False):
    """A dated issue or a later event is not itself a deliverable current dilution estimate."""
    if issuer == "otherIssuer":
        return "excludeOtherIssuer"
    if issuer != "parent":
        return "issuerUnverified"
    if closed_or_issued and already_in_issued:
        return "doNotCountAgain"
    if closed_or_issued and now_verified:
        return "closedOnVerifiedSubsequentNotice"
    return "reviewOutstandingTerms" if retained_before else "outstandingTermsUnverified"


def build(session, result, facts=None, *, issuer_name=None, audit=None, progress=None, raw=None):
    if result.get("executionEligible") is not False or result.get("status") not in {"held", "calculated"}:
        raise ValueError("evidence ledger requires a non-executable review result")
    facts, audit = facts or {}, audit or {}
    gaps = audit.get("comparisonGaps") or {}
    same_basis = (gaps.get("scope") == facts.get("scope") in {"CFS", "OFS"} and
                  gaps.get("periodEnd") == facts.get("periodEnd"))
    checks, documents = (audit.get("checks") or {}, audit.get("receiptBasis") or {}) if same_basis else ({}, {})
    if not same_basis:
        gaps = {}
    found = topic_rows(progress, facts, session)
    recent = documents.get("recent") or {}
    pretax = ((recent.get("cashRows") or {}).get("pretaxWon") or {}).get("won") if (
        (recent.get("cashMatch") or {}).get("pretaxWon") is True and recent.get("receipt") == facts.get("recentReceipt")) else None
    listed = (gaps.get("shareBasis") or {}).get("verifiedListed")
    terms, cb_baseline = original_review(raw, facts, session, issuer_name, listed=listed, pretax=pretax)
    derivative = cb_baseline.pop("derivativeBridge", None)
    interpreted = cb_baseline.pop("interpretation", {})
    cash_details = gaps.get("cashRowsNeedingReview", [])
    prior_details = gaps.get("priorComparisonsNeedingReview", [])
    deep = {k: {} for k in TOPICS}
    for category in ("earnings", "dilution"):
        deep[category]["noteReferences"] = list(found[category].values())[:8]
        if category in interpreted:
            deep[category]["interpretation"] = interpreted[category]
        if category == "earnings":
            deep[category]["noteGroups"] = gaps.get("earnings", {}).get("noteGroups", [])
            if derivative:
                deep[category]["derivativeBridge"] = derivative
        else:
            deep[category]["shareBasis"] = gaps.get("shareBasis")
            deep[category]["cbBaseline"] = cb_baseline
            if terms:
                deep[category]["reportedIssueTerms"] = sorted(terms, key=lambda r: not (
                    r["issuerRelation"] == "parent" and "reportedOutstandingFaceWon" in r))[:8]
    deep["cash"]["differences"] = [r for r in cash_details if r.get("state") == "amountMismatch"][:6]
    deep["cash"]["priorDifferences"] = [r for r in prior_details if r.get("state") == "amountMismatch"][:6]
    deep["cash"]["unverifiedRows"] = sum(r.get("state") != "amountMismatch" for r in cash_details + prior_details)
    if same_basis:
        for key in ("cashTrend", "cashTaxPresentation"):
            if isinstance(audit.get(key), dict):
                deep["cash"][key] = audit[key]
    observed = {
        "earnings": bool(found["earnings"] or deep["earnings"]["noteGroups"] or derivative or interpreted.get("earnings")),
        "cash": any(row.get("cashRows") for row in documents.values()),
        "dilution": bool(found["dilution"] or terms or interpreted.get("dilution") or (facts.get("reportedShares") or {}).get("allIssuedSharesFloor")),
    }
    used = result["status"] == "calculated"
    if used and not all(positive(result.get(field)) for field in ("reviewCeilingWon", "valuationBaseWon", "dilutedShares")):
        raise ValueError("calculated review is missing its approved valuation basis")
    topics = {}
    for k in TOPICS:
        issue = CHECKS[k]
        if k == "cash":
            diffs = deep["cash"]["differences"] + deep["cash"]["priorDifferences"]
            if checks.get("cash") is False:
                import growth_cash_handoff
                issue=growth_cash_handoff.pending_text(gaps)
            elif diffs:
                issue = "금액 불일치: " + "·".join(dict.fromkeys(FIELDS.get(r["field"], r["field"]) for r in diffs)) + " 원문과 재무표 재대조."
        elif k == "earnings" and derivative:
            issue = "파생상품 세전 순액은 확인. 대응 계약 손익과 개별 세금 효과·비지배지분을 대조해 세후 귀속액을 확인."
        elif k == "dilution" and cb_baseline["state"] == "parentBalanceReportedInScaledUnits":
            issue = "기말 CB 표 단위 확인. 모회사 원 단위 잔액·후속 변동·실효 전환가 및 상환 조건을 대조."
        topics[k] = {"state": "usedByValuation" if used else "reconciled" if checks.get(k) is True else
                             "observed" if observed[k] else "notVerified",
                     "nextCheck": None if used or checks.get(k) is True else issue} | deep[k]
    return {"schema": 1, "asOf": session, "executionEnabled": False, "scope": facts.get("scope"),
            "periodEnd": facts.get("periodEnd"), "valuationStatus": result["status"], "topics": topics,
            "changesValuationRules": False}
