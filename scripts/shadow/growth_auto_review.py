"""Build an auditable, fail-closed review for comparable, plain-capital issuers."""

import re

import growth_filing_notes as notes
import growth_note_progress as progress
import growth_review_prices as prices
import growth_cash_handoff as handoff
import growth_business_drivers as drivers
import growth_joint_requirements as joint


VERSION = "document-review-v2"
CHECKS = {
    "autoStatementProofMissing": "연간·당기·전년 동기 원문의 현금흐름표·손익계산서와 OpenDART 금액을 같은 단위와 누적 기간으로 대조.",
    "autoCashReconciliationPending": "영업현금, 설비·무형자산 취득, 법인세 실제 납부, 재무활동 리스 지급액 및 세전이익의 원문 행과 금액 확인.",
    "autoEarningsUnresolved": "일회성 처분·평가손익, 기술료·보조금의 반영 기간과 세후 귀속액을 확인하고 조정 장부를 작성.",
    "autoScopeUnresolved": "연결범위 변동 여부와 전년 비교 재무의 동일 회계 기준을 원문 주석에서 확인.",
    "autoDilutionUnresolved": "기말 발행·상장주식 수와 미행사 옵션·CB·BW 등의 잔액, 최저 전환가 및 상환 조건을 대조.",
    "autoEventCoveragePending": "최근 보고서 이후 발행·정정·상환·사업범위 변경 공시를 전부 검토하고 효력을 확인.",
}
CHECK_CODES = dict(zip(("originals", "cash", "earnings", "scope", "dilution", "events"), CHECKS, strict=True))
STATEMENT = re.compile(r"(?:\d+(?:-\d+)?\.)?(연결)?(현금흐름표|(?:(?:포괄)?손익계산서|손익계산서\(포괄손익계산서\)))")
UNIT = re.compile(r"\(?단위[:：](원|천원|백만원)\)?")
UNIT_SCALE = {"원": 1, "천원": 1000, "백만원": 1_000_000}
CF_ACTIVITY = re.compile(r"(영업|투자|재무)활동(?:으로인한|으로분류된)?현금흐름")
PROOFS = {
    "earnings": re.compile(r"(?:당기(?:와전기)?|당분기(?:와전분기)?)(?:중|의)(?:인식된)?(?:일회성손익|비경상손익)(?:은|이)(?:없습니다|없음)"),
    "scope": re.compile(r"(?:당기|당분기)(?:중|말현재)(?:연결범위|연결대상종속기업|연결대상종속회사)(?:의)?(?:변동|변동사항)(?:은|이)(?:없습니다|없음)"),
    "dilution": re.compile(r"(?:당기말|당분기말|보고기간말)현재(?:당사|회사의?|연결회사(?:가|의)?)?(?:미행사)?(?:잠재적보통주|잠재보통주)(?:가|는|은)(?:없습니다|없음)"),
}
CASH_KEYS = {"cfoWon", "tangibleSpendWon", "intangibleSpendWon", *prices.CASH_FIELDS}
CASH_OUTFLOWS = ("tangibleSpendWon", "intangibleSpendWon", "leaseSpendWon")
PAID_ONLY = {"법인세납부", "법인세의납부", "법인세납부액"}
SIGNED_TAX = {"법인세환급(납부)", "법인세의환급(납부)", "법인세납부(환급)", "법인세의납부(환급)"}
SHA = re.compile(r"[a-f0-9]{64}")


def clean(text):
    return notes.compact(text).strip(" .。")


def source_rows(blocks, scope, interim, filing):
    """Read only identifiable statement tables; never treat a dash, missing unit or note as zero."""
    groups, current = [], None
    labels = {name: key for key in CASH_KEYS for name in filing.FIELDS[key][2]}
    for index, (kind, cells, _) in enumerate(blocks, 1):
        heading = STATEMENT.fullmatch(clean(cells[0])) if len(cells) == 1 else None
        if heading:
            target = "cf" if heading[2] == "현금흐름표" else "is"
            if bool(heading[1]) != (scope == "CFS"):
                current = None
            elif current and current["type"] == target and not current["rows"]:
                continue
            else:
                current = {"type": target, "unit": set(), "rows": [], "activity": None}
                groups.append(current)
        elif kind != "row" and re.match(r"^\d+(?:-\d+)?\.", clean(cells[0])):
            current = None
        elif current and len(cells) <= 2 and any((unit := UNIT.fullmatch(clean(v))) for v in cells):
            current["unit"].add(unit[1])
        elif current and kind == "row" and len(cells) >= 2:
            name = clean(cells[0])
            key = labels.get(name)
            if current["type"] == "cf":
                if activity := CF_ACTIVITY.fullmatch(name):
                    current["activity"] = activity[1]
                elif "현금및현금성자산" in name:
                    current["activity"] = None
                # The generic lease caption is safe only in financing, not within operating cash.
                elif name == "리스료의지급" and current["activity"] == "재무":
                    key = "leaseSpendWon"
            if key and (current["type"] == "is") == (key == "pretaxWon"):
                current["rows"].append((key, index, cells))
    found = {}
    for group in groups:
        if len(group["unit"]) != 1:
            continue
        unit = UNIT_SCALE[next(iter(group["unit"]))]
        for key, index, cells in group["rows"]:
            n = len(cells) - 1
            column = (2 if n == 4 else None) if interim and key == "pretaxWon" else (1 if n == 2 or
                       (not interim and n == 3) else None)
            if column is None:
                continue
            amount = filing.numeral(cells[column])
            if amount is None:
                continue
            amount *= unit
            if key in ("tangibleSpendWon", "intangibleSpendWon", "leaseSpendWon"):
                amount = abs(amount)
            elif key == "cashTaxPaidWon":
                amount = -amount
            found.setdefault(key, []).append({"won": amount, "block": index, "printed": cells[:7], "unitWon": unit})
    return {k: entries[0] for k, entries in found.items() if len(entries) == 1}


def document_reference(doc):
    receipt, digest = doc.get("receipt"), doc.get("documentSha256")
    if (isinstance(receipt, str) and prices.RECEIPT.fullmatch(receipt) and isinstance(digest, str) and SHA.fullmatch(digest)
            and doc.get("source") == notes.PUBLIC + receipt):
        return {"receipt": receipt, "documentSha256": digest, "source": doc["source"]}
    return None


def reconcile_tax_presentation(docs, prior_value, direct_prior_value, numeral):
    """Accept a positive payment-label row only with a matching signed comparative and two API facts."""
    prior, recent = (docs.get(p) or {} for p in ("prior", "recent"))
    if (type(prior_value) is not int or prior_value <= 0 or type(direct_prior_value) is not int or
            direct_prior_value != prior_value or not document_reference(prior) or not document_reference(recent) or
            prior["receipt"] == recent["receipt"] or prior["receipt"] >= recent["receipt"] or
            (recent.get("cashMatch") or {}).get("cashTaxPaidWon") is not True or
            (prior.get("cashMatch") or {}).get("cashTaxPaidWon") is not False):
        return None
    old, new = (doc.get("cashRows", {}).get("cashTaxPaidWon") or {} for doc in (prior, recent))
    a, b = old.get("printed", []), new.get("printed", [])
    if (not isinstance(a, list) or not isinstance(b, list) or len(a) != 3 or len(b) != 3 or
            not all(isinstance(v, str) for v in (*a, *b)) or clean(a[0]) not in PAID_ONLY or clean(b[0]) not in SIGNED_TAX or
            old.get("unitWon") not in UNIT_SCALE.values() or new.get("unitWon") not in UNIT_SCALE.values() or
            not all(type(r.get("block")) is int and r["block"] > 0 for r in (old, new))):
        return None
    direct_printed, current_printed, comparative_printed = (numeral(v) for v in (a[1], b[1], b[2]))
    if (any(type(v) is not int for v in (direct_printed, current_printed, comparative_printed)) or
            direct_printed * old["unitWon"] != prior_value or old.get("won") != -prior_value or
            -comparative_printed * new["unitWon"] != prior_value or
            -current_printed * new["unitWon"] != new.get("won")):
        return None
    return {"state": "comparativePresentationReconciled", "field": "cashTaxPaidWon", "period": "prior",
            "paymentWon": prior_value, "previousInterpretationWon": old["won"],
            "directReport": document_reference(prior) | {"block": old["block"], "printed": a, "unitWon": old["unitWon"]},
            "comparativeReport": document_reference(recent) | {"block": new["block"], "printed": b, "unitWon": new["unitWon"]}}


def cash_trend(audit):
    """Describe comparable reported cash; do not turn an observation into normalised cash or valuation approval."""
    gaps, docs = audit.get("comparisonGaps") or {}, audit.get("receiptBasis") or {}
    prior_gaps = gaps.get("priorComparisonsNeedingReview")
    fields = {"cfoWon", *CASH_OUTFLOWS}
    if (gaps.get("scope") not in {"CFS", "OFS"} or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", gaps.get("periodEnd") or "") or
            gaps.get("clearanceImplied") is not False or not isinstance(prior_gaps, list) or
            any(not isinstance(g, dict) or g.get("field") in fields for g in prior_gaps)):
        return None
    periods = {}
    for period in ("prior", "recent"):
        doc = docs.get(period) or {}
        ref = document_reference(doc)
        if not ref:
            return None
        rows = {k: doc.get("cashRows", {}).get(k) or {} for k in fields}
        if any((doc.get("cashMatch") or {}).get(k) is not True or type(v.get("won")) is not int or
               abs(v["won"]) >= 2**53 or type(v.get("block")) is not int or v["block"] < 1 for k, v in rows.items()):
            return None
        amounts = {k: rows[k]["won"] for k in sorted(fields)}
        if any(amounts[k] < 0 for k in CASH_OUTFLOWS):
            return None
        investment = sum(amounts[k] for k in CASH_OUTFLOWS)
        residual = amounts["cfoWon"] - investment
        if max(abs(investment), abs(residual)) >= 2**53:
            return None
        periods[period] = ref | amounts | {"investmentAndFinancingLeaseWon": investment,
            "cashAfterInvestmentAndFinancingLeaseWon": residual, "sourceBlocks": {k: rows[k]["block"] for k in sorted(fields)}}
    old, now = periods["prior"], periods["recent"]
    if old["receipt"] >= now["receipt"]:
        return None
    a, b = old["cashAfterInvestmentAndFinancingLeaseWon"], now["cashAfterInvestmentAndFinancingLeaseWon"]
    if a >= 0 > b:
        state = "turnedNegative"
    elif a < 0 <= b:
        state = "returnedNonNegative"
    elif b < 0:
        state = "deficitNarrowed" if b > a else "deficitWidened" if b < a else "deficitUnchanged"
    else:
        state = "surplusImproved" if b > a else "surplusDeclined" if b < a else "surplusUnchanged"
    changes = {k: now[k] - old[k] for k in ("cfoWon", "investmentAndFinancingLeaseWon", "cashAfterInvestmentAndFinancingLeaseWon")}
    if any(abs(v) >= 2**53 for v in changes.values()):
        return None
    return {"schema": 1, "basis": "matchedReportedInterimCash", "scope": gaps["scope"], "periodEnd": gaps["periodEnd"],
            "usedForValuation": False, "state": state, "periods": periods, "changesWon": changes}


def affirmative_notes(blocks, scope):
    expected = "연결재무제표주석" if scope == "CFS" else "재무제표주석"
    region, found = None, {}
    for index, (kind, cells, _) in enumerate(blocks, 1):
        if kind == "row" or len(cells) != 1:
            continue
        text = clean(cells[0])
        if (section := notes.heading(cells[0])) or re.match(r"^[IVXⅣⅤⅥⅦⅧⅨⅩ]+\.", text):
            region = section
        if region != expected:
            continue
        for key, pattern in PROOFS.items():
            if pattern.fullmatch(text):
                found[key] = {"block": index, "text": cells[0]}
    return found


def parse_xml(raw, receipt, scope, interim, filing, checkpoint=None, day="0001-01-01"):
    item = raw.get(receipt, {})
    info = notes.inspect_item(raw, receipt, scope, include_actionable_index=True)
    body = notes.unwrap(notes.base64.b64decode(item["zipBase64"], validate=True), receipt)
    parser = notes.Blocks()
    parser.feed(notes.text_bytes(body))
    parser.flush()
    work = progress.review_index(info, checkpoint, day)
    resolved = {r["id"] for r in work["decisions"] if r["decision"] != "requiresEvidence"}
    observed_ids = {r["id"] for r in work["decisions"]}
    pending = [r for r in info["actionableIndex"] if r["id"] in observed_ids and r["id"] not in resolved]
    sample = [dict(r, receipt=receipt, source=info["source"]) for category in progress.REVIEW_TOPICS
              for r in [p for p in pending if p["category"] == category][:notes.LIMIT]]
    return {"documentSha256": info["documentSha256"], "source": info["source"],
            "cashRows": source_rows(parser.blocks, scope, interim, filing),
            "affirmativeNotes": affirmative_notes(parser.blocks, scope),
            "statementNotesLocated": info["statementNotesLocated"],
            "unresolved": [{k: f[k] for k in ("id", "category", "receipt", "block", "source")} for f in sample],
            "resolutionProgress": {k: v for k, v in work.items() if k != "decisions"},
            "truncated": info["truncatedActionable"]}


def comparison_gaps(facts, docs, quote, checks):
    cash, sources, notes_to_check = [], [], {}
    for period, doc in docs.items():
        ref = {k: doc[k] for k in ("receipt", "source", "documentSha256") if doc.get(k)}
        if doc.get("issue"):
            sources.append({"period": period, "issue": doc["issue"]} | ref)
            continue
        for field in sorted(CASH_KEYS):
            statement = (facts.get(period) or {}).get(field)
            row = doc["cashRows"].get(field) or {}
            original = row.get("won")
            if type(statement) is int and type(original) is int and (statement == original or
                    field=="cashTaxPaidWon" and row.get("flowSignVerified") is True and
                    doc["cashMatch"].get(field) is True and statement==-original<0):
                continue
            state = ("bothAmountsUnverified" if type(original) is not int and type(statement) is not int else
                     "originalRowUnverified" if type(original) is not int else
                     "statementAmountUnverified" if type(statement) is not int else "amountMismatch")
            record = {"period": period, "field": field, "state": state,
                      "statementWon": statement if type(statement) is int else None,
                      "originalWon": original if type(original) is int else None} | ref
            if type(original) is int:
                record["originalBlock"] = row["block"]
            cash.append(record)
        for topic in ("earnings", "scope", "dilution"):
            findings = [f["id"] for f in doc["unresolved"] if f["category"] == topic]
            topic_counts = doc["resolutionProgress"]["topics"].get(topic, {})
            truncated = bool(topic_counts.get("unindexed"))
            if findings or truncated:
                notes_to_check.setdefault(topic, []).append({"period": period, "indexedFindingIds": findings,
                                                              "moreFindingsRemain": truncated,
                                                              "unresolvedCount": topic_counts.get("unresolved", 0),
                                                              "unindexedCount": topic_counts.get("unindexed", 0)} | ref)

    prior = []
    for field in sorted(CASH_KEYS):
        comparative = (facts.get("prior") or {}).get(field)
        direct = (facts.get("directPrior") or {}).get(field)
        if type(comparative) is int and type(direct) is int and comparative == direct:
            continue
        prior.append({"field": field, "comparativeReceipt": facts["recentReceipt"],
                      "directReceipt": facts.get("priorPeriodReceipt"),
                      "comparativeWon": comparative if type(comparative) is int else None,
                      "directWon": direct if type(direct) is int else None,
                      "state": "amountMismatch" if type(comparative) is int and type(direct) is int else "amountUnverified"})

    shares = facts.get("reportedShares") or {}
    share_basis = {"reportedIssued": shares.get("allIssuedSharesFloor"), "reportedCommon": shares.get("commonIssuedShares"),
                   "verifiedListed": quote.get("listedShares")}
    counts = list(share_basis.values())
    share_basis["state"] = ("basisUnverified" if not all(type(n) is int and n > 0 for n in counts)
                            else "basisMatched" if len(set(counts)) == 1 else "basisMismatch")
    share_basis["dilutionReconciled"] = checks["dilution"]
    share_basis["receipt"] = facts["recentReceipt"]
    return {"scope": facts["scope"], "periodEnd": facts["periodEnd"], "originalGaps": sources,
            "cashRowsNeedingReview": cash, "priorComparisonsNeedingReview": prior,
            "earnings": {"normalizationVerified": checks["earnings"], "adjustmentClaimed": False,
                         "noteGroups": notes_to_check.get("earnings", [])},
            "relatedNotes": {kind: notes_to_check.get(kind, []) for kind in ("scope", "dilution")},
            "shareBasis": share_basis, "clearanceImplied": False}


def build(facts, raw, quote, when, engine, filing, *, checkpoint=None, viewer=None, issuer=None):
    audit = {"version": VERSION, "status": "held", "receiptBasis": {}, "checks": {}, "sources": []}
    reasons = []
    if not facts or not all(k in facts for k in prices.BINDING) or facts.get("hasInterim") is not True:
        reasons.append("autoStatementProofMissing")
        audit["comparisonGaps"] = {"status": "comparableFinancialBasisUnavailable", "clearanceImplied": False}
        return None, audit | {"reasonCodes": reasons, "nextChecks": [CHECKS[c] for c in reasons]}
    periods = {"annual": "annualReceipt"}
    if facts["hasInterim"]:
        periods |= {"recent": "recentReceipt", "prior": "priorPeriodReceipt"}
    scope = facts["scope"]
    selected = (raw or {}).get("originalDocuments") or {}
    for label, k in periods.items():
        receipt = facts[k]
        if (scope not in {"CFS", "OFS"} or not isinstance(receipt, str) or not prices.RECEIPT.fullmatch(receipt)
            or receipt[:8] >= when.strftime("%Y%m%d")):
            audit["receiptBasis"][label] = {"receipt": receipt, "issue": "receiptOrScopeNotCurrent"}
            continue
        source = filing.PUBLIC_DOC + receipt
        audit["sources"].append(source)
        try:
            evidence = parse_xml(selected, receipt, scope, label != "annual", filing,
                                 (checkpoint or {}).get("documents", {}).get(receipt), when.date().isoformat())
            assumed = facts.get(label) or {}
            evidence["cashMatch"] = {key: type(assumed.get(key)) is int and
                (evidence["cashRows"].get(key) or {}).get("won") == assumed[key] for key in sorted(CASH_KEYS)}
            audit["receiptBasis"][label] = {"receipt": receipt} | evidence
        except (ValueError, TypeError, KeyError, OSError):
            audit["receiptBasis"][label] = {"receipt": receipt, "issue": "originalMissingOrUnreadable"}
    docs = audit["receiptBasis"]
    prior_tax = (facts.get("prior") or {}).get("cashTaxPaidWon")
    direct_tax = (facts.get("directPrior") or {}).get("cashTaxPaidWon")
    if tax_proof := reconcile_tax_presentation(docs, prior_tax, direct_tax, filing.numeral):
        # Preserve the printed sign and original hashes, rather than silently taking abs().
        docs["prior"]["cashRows"]["cashTaxPaidWon"]["won"] = tax_proof["paymentWon"]
        docs["prior"]["cashMatch"]["cashTaxPaidWon"] = True
        audit["cashTaxPresentation"] = tax_proof
    replay = handoff.reconcile(docs,facts,viewer,issuer)
    if facts.get("verifiedCashNotes") and viewer and issuer:
        supplemental=handoff.auto_notes(docs,facts,issuer,viewer)
        if supplemental:
            audit["verifiedCashNotes"]=supplemental
            replay = supplemental if replay is None else replay | {
                "rows":replay["rows"]+supplemental["rows"],
                "documents":replay["documents"] | supplemental["documents"],
                "verifiedNotes":supplemental["verifiedNotes"]}
    if replay:
        audit["viewerCashProof"] = replay
    has_sources = all(d.get("statementNotesLocated") for d in docs.values())
    has_originals = has_sources and all(d["resolutionProgress"]["indexComplete"] for d in docs.values())
    # Truncated qualitative notes do not invalidate independently reconciled statement amounts.
    cash_ok = all(all(d.get("cashMatch", {}).get(key) is True for key in CASH_KEYS) for d in docs.values())
    if facts.get("verifiedCashNotes"):
        cash_ok = cash_ok and bool(audit.get("verifiedCashNotes"))
    if facts["hasInterim"]:
        cash_ok = cash_ok and all(type((facts["prior"] or {}).get(k)) is int and facts["prior"][k] == (facts["directPrior"] or {}).get(k)
                                  for k in CASH_KEYS)
    def resolved_topic(topic):
        return has_sources and all(not (counts.get("unindexed") or counts.get("unresolved"))
                                   for doc in docs.values()
                                   for counts in (doc["resolutionProgress"]["topics"].get(topic, {}),))

    def closed(topic, labels):
        return resolved_topic(topic) and all(topic in docs[p]["affirmativeNotes"] for p in labels)
    earnings_ok = closed("earnings", periods)
    scope_ok = (scope == "OFS" and resolved_topic("scope")) or closed("scope", periods)
    share_facts = facts.get("reportedShares") or {}
    issued = share_facts.get("allIssuedSharesFloor")
    current = "recent" if facts["hasInterim"] else "annual"
    dilution_ok = (closed("dilution", (current,)) and type(issued) is int and issued > 0
                   and share_facts.get("commonIssuedShares") == issued and quote.get("listedShares") == issued)
    events = facts.get("eventFlags")
    events_ok = events == []
    if isinstance(events, list):
        audit["unresolvedEvents"] = events[:12]
        audit["unresolvedEventCount"] = len(events)
    audit["checks"] = dict(originals=has_originals, cash=cash_ok, earnings=earnings_ok, scope=scope_ok,
                           dilution=dilution_ok, events=events_ok)
    audit["comparisonGaps"] = comparison_gaps(facts, docs, quote, audit["checks"])
    def cash_evidence():
        fields={p:{"receipt":facts[k],"source":filing.PUBLIC_DOC+facts[k]} |
                {key:facts[p][key] for key in prices.CASH_FIELDS} for p,k in periods.items()}
        return handoff.bind_tax(fields,replay,facts)
    if observed_cash := cash_trend(audit):
        if alignment := joint.observed_cash_alignment(drivers.reported(facts, when), observed_cash):
            observed_cash["growthAlignment"] = alignment
        audit["cashTrend"] = observed_cash
    # Accounting comparability is independent of market share reconciliation.
    # This subset is never returned as a price review.
    if has_originals and cash_ok and earnings_ok and scope_ok and events_ok:
        audit["accountingReview"] = {k:facts[k] for k in prices.BINDING} | {
            "status":"reviewed","accountingOnly":True,"reviewedAt":when.isoformat(timespec="seconds"),
            "scopeComparable":True,"earningsReviewed":True,"checkedEventReceipts":[],
            "financialBasisSha256":engine.shadow.fingerprint(prices.financial_basis(facts)),
            "sources":list(dict.fromkeys(audit["sources"])), "earningsAdjustments":{},
            "cashEvidence":cash_evidence(),
            "cashTaxStressBps":2500,
            "cashTaxRationale":"보고 현금세와 세전이익의 25% 중 큰 값을 사용하는 스트레스 가정."
        }
    reasons.extend(CHECK_CODES[topic] for topic, passed in audit["checks"].items() if not passed)
    if reasons:
        return None, audit | {"reasonCodes": reasons, "nextChecks": [handoff.pending_text(audit["comparisonGaps"])
                              if c==handoff.CASH else CHECKS[c] for c in reasons]}
    review = {k: facts[k] for k in prices.BINDING} | {
        "status": "reviewed", "reviewedAt": when.isoformat(), "sources": list(dict.fromkeys(audit["sources"])),
        "nextChecks": ["다음 정기·정정 공시에서 원문의 기간·현금흐름·발행주식 수를 재검증."],
        "scopeComparable": True, "earningsReviewed": True, "capitalReviewed": True,
        "checkedEventReceipts": [], "financialBasisSha256": engine.shadow.fingerprint(prices.financial_basis(facts)),
        "cashEvidence": cash_evidence(),
        "earningsAdjustments": {}, "issuedShares": issued, "dilutedShares": issued, "capitalInstruments": {},
        "shareSources": [filing.PUBLIC_DOC + facts[periods[current]]], "cashTaxStressBps": 2500,
        "cashTaxRationale": "보고된 현금세와 세전이익의 25% 중 큰 값을 사용하는 스트레스 가정. 법정세율 추정이 아님.",
        "lowPER": 8, "highPER": 8, "lowGrowthBps": 0, "highGrowthBps": 0, "roundDownWon": 10,
        "valuationRationale": "무성장·8배 단일 보수 시나리오. 업종 적정 배수나 목표 주가가 아님.",
    }
    return review, audit | {"status": "readyForValuation", "reasonCodes": [], "nextChecks": review["nextChecks"],
                           "assumptions": {k: review[k] for k in ("cashTaxStressBps", "lowPER", "lowGrowthBps")}}
