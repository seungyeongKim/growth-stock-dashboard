"""Apply a versioned, no-broker growth-stock paper policy to a sealed market capture."""

from collections import Counter
from datetime import date, datetime, time, timedelta
import argparse
import importlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit

import growth_funding_review as funding
import growth_regular_close as regular
import growth_review_prices as review_prices

shadow = importlib.import_module("capture-growth-shadow")
filings = importlib.import_module("build-growth-paper-evidence")
engine = sys.modules[__name__]
ROOT = Path(__file__).resolve().parent
CODE = re.compile(r"[A-Z0-9]{6}")
RECEIPT = re.compile(r"\d{14}")
SOURCES = {"kind.krx.co.kr", "dart.fss.or.kr", "opendart.fss.or.kr"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def local(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(hours=9):
        raise ValueError("an explicit KST timestamp is required")
    return stamp


def integer(value, lower=0):
    return type(value) is int and value >= lower


def quote_integer(value):
    if integer(value, 1) or type(value) is float and value.is_integer() and value > 0:
        return int(value)
    return None


def official(url):
    if not isinstance(url, str):
        return False
    link = urlsplit(url)
    return link.scheme == "https" and link.netloc in SOURCES and link.path not in ("", "/")


def policy_check(policy):
    if policy["status"] != "unvalidatedPaperOnly" or not policy["version"]:
        raise ValueError("this runner supports paper only")
    numeric = ("slotBudgetWon", "initialBudgetPct", "addBudgetPct", "trimPositionPct",
               "assumedFeeBpsPerSide", "evidenceMaxAgeDays", "filingBatchSize", "valueYears", "valueReturnBps")
    if not all(integer(policy[k], 1 if k != "assumedFeeBpsPerSide" else 0) for k in numeric):
        raise ValueError("invalid paper policy limits")
    if (policy["slotBudgetWon"] < 10_000 or not 0 < policy["initialBudgetPct"] < 100
        or not 0 < policy["initialBudgetPct"] + policy["addBudgetPct"] <= 100
        or not 0 < policy["trimPositionPct"] < 100 or policy["assumedFeeBpsPerSide"] > 200
        or policy["evidenceMaxAgeDays"] > 366 or not 1 <= policy["filingBatchSize"] <= 40
        or not 1 <= policy["valueYears"] <= 10 or not 100 <= policy["valueReturnBps"] <= 3000 or not policy["entryTracks"]
        or not set(policy["entryTracks"]) <= shadow.ACTIVE):
        raise ValueError("unsafe paper policy limits")


def index_capture(envelope):
    if not shadow.verify(envelope):
        raise ValueError("capture hash mismatch")
    payload = envelope["payload"]
    observed = local(payload["observedAt"])
    if payload["asOf"] != observed.date().isoformat() or payload["mode"] != "researchOnly":
        raise ValueError("invalid observed market date or capture mode")
    quote_audit = payload.get("paperRegularClose", {})
    ready = (payload["status"] == "baselineInputsRecorded" and payload["blockers"] == []
             and payload.get("listingStatus") == "kindObserved" and payload.get("dartStatus") == "fullRosterRequested"
             and observed.time() >= time(16) and quote_audit.get("basis") == regular.BASIS and quote_audit.get("verified",0)>0)
    period = payload.get("period", {})
    ends = {"11013": "03-31", "11012": "06-30", "11014": "09-30"}
    interim = period.get("interim")
    period_end = (f"{interim[0]}-{ends[interim[1]]}" if interim
                  else f"{period['annual']}-12-31" if "annual" in period else None)
    if ready and (period_end is None or date.fromisoformat(period_end) >= observed.date()):
        raise ValueError("capture accounting period invalid")
    rows = {}
    for row in payload["rows"]:
        code = row["code"]
        if not CODE.fullmatch(code) or code in rows:
            raise ValueError("invalid or repeat issuer in capture")
        quote = row.get("marketQuote", {})
        if quote.get("status") == "closeObserved" and (code not in quote_audit.get("requested", []) or
            not regular.valid(quote, code, row.get("market"), observed)):
            quote = {"status":"regularWitnessesUnverified"}
        rows[code] = row | {"periodEnd": period_end, "marketQuote":quote}
    verified = sum(r["marketQuote"].get("status") == "closeObserved" for r in rows.values())
    if ready and verified != quote_audit["verified"]:
        raise ValueError("two-source regular-close coverage does not reconcile")
    return observed, ready, rows


def close(row, observed):
    quote = row["marketQuote"]
    if quote.get("status") != "closeObserved" or quote.get("tradability") != "tradable" or quote.get("session") != "CLOSE":
        return None
    try:
        stamp = local(quote["at"])
    except (KeyError, ValueError, TypeError):
        return None
    if (stamp.date() == observed.date() and time(15, 30) <= stamp.time() and stamp <= observed
        and quote_integer(quote.get("volume"))):
        return quote_integer(quote.get("priceWon"))
    return None


def review(row, evidence, observed, policy):
    if evidence is None:
        return None, "evidenceMissing"
    try:
        when = local(evidence["verifiedAt"])
        if not 0 <= (observed.date() - when.date()).days <= policy["evidenceMaxAgeDays"] or when > observed:
            return None, "staleOrFutureEvidence"
        m = row.get("metrics") or {}
        if any(evidence[k] != m.get(k) for k in ("scope", "annualReceipt", "recentReceipt")):
            return None, "receiptOrScopeMismatch"
        if evidence["periodEnd"] != row["periodEnd"]:
            return None, "receiptOrScopeMismatch"
        if (evidence["scope"] not in {"CFS", "OFS"}
            or not all(RECEIPT.fullmatch(evidence[k]) and evidence[k][:8] < observed.strftime("%Y%m%d")
                       for k in ("annualReceipt", "recentReceipt"))):
            return None, "evidenceDoesNotReconcile"
        links = evidence["sources"]
        if not isinstance(links, list) or len(set(links)) < 2 or not all(official(link) for link in links):
            return None, "insufficientOriginalSources"
        required = ("scopeComparable", "earningsNormalized", "cashReconciled", "capitalChecked")
        if any(evidence[k] is not True for k in required) or not integer(evidence["dilutedShares"], 1):
            return None, "evidenceIncomplete"
        low, high, cash = (evidence[k] for k in ("entryCeilingWon", "upperValueWon", "postInvestmentCashWon"))
        if (not integer(low, 1) or not integer(high, low) or type(cash) is not int
            or evidence["thesis"] not in {"intact", "weakened", "broken"}
            or not isinstance(evidence["finding"], str) or not evidence["finding"].strip()):
            return None, "evidenceDoesNotReconcile"
        return evidence, None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None, "evidenceIncomplete"


def initial(policy):
    return {"policySha256": shadow.fingerprint(policy), "cashWon": policy["slotBudgetWon"], "position": None,
            "pending": None, "fills": [], "lastDay": None}


def fee(gross, policy):
    return (gross * policy["assumedFeeBpsPerSide"] + 9999) // 10000


def shares_to_buy(cash, limit, policy):
    quantity = (cash * 10000) // (limit * (10000 + policy["assumedFeeBpsPerSide"]))
    return quantity if quantity * limit + fee(quantity * limit, policy) <= cash else 0


def signal(action, code, quantity, price, evidence, observed):
    return {"action": action, "code": code, "shares": quantity, "limitWon": price,
            "createdDay": observed.date().isoformat(), "evidenceSha256": shadow.fingerprint(evidence),
            "receipt": evidence["recentReceipt"]}


def try_fill(book, pending, assessments, observed, ready, policy):
    if not 1 <= (observed.date() - date.fromisoformat(pending["createdDay"])).days <= 4:
        return {"state": "notFilled", "reason": "intentExpiredAfterGap"}
    if not ready:
        return {"state": "notFilled", "reason": "captureIncomplete"}
    row = assessments.get(pending["code"])
    if row is None or row["closeWon"] is None or row["evidence"] is None:
        return {"state": "notFilled", "reason": "missingPriceOrEvidence"}
    price, e, action = row["closeWon"], row["evidence"], pending["action"]
    if shadow.fingerprint(e) != pending["evidenceSha256"]:
        return {"state": "notFilled", "reason": "evidenceChangedBeforeFill"}
    buying = action in {"entry", "add"}
    if buying and not (e["thesis"] == "intact" and e["postInvestmentCashWon"] > 0
                       and price <= min(pending["limitWon"], e["entryCeilingWon"])):
        return {"state": "notFilled", "reason": "buyConditionsChangedOrLimitMissed"}
    if action == "trim" and price < e["upperValueWon"]:
        return {"state": "notFilled", "reason": "priceBelowTrimThreshold"}
    if action == "entry" and (book["position"] or not row["eligible"]):
        return {"state": "notFilled", "reason": "slotOrScreenChanged"}
    position = book["position"]
    if action != "entry" and (not position or position["code"] != pending["code"]):
        raise ValueError("pending action does not match the occupied slot")
    n = pending["shares"]
    gross = n * price
    charge = fee(gross, policy)
    if buying:
        if gross + charge > book["cashWon"]:
            raise ValueError("paper buy exceeds cash")
        book["cashWon"] -= gross + charge
        if action == "entry":
            book["position"] = {"code": pending["code"], "shares": n, "firstFillDay": observed.date().isoformat(),
                                "added": False, "trimmed": False, "entryFinding": e["finding"],
                                "entryCeilingWon": e["entryCeilingWon"], "entryReceipt": e["recentReceipt"],
                                "entryPeriodEnd": e["periodEnd"],
                                "entryEvidenceSha256": pending["evidenceSha256"]}
        else:
            position["shares"] += n
            position["added"] = True
    else:
        if n > position["shares"]:
            raise ValueError("paper sell exceeds holdings")
        book["cashWon"] += gross - charge
        position["shares"] -= n
        if position["shares"]:
            position["trimmed"] = True
        else:
            book["position"] = None
    fill = {"state": "filled", "day": observed.date().isoformat(), "code": pending["code"], "action": action,
            "shares": n, "priceWon": price, "assumedFeeWon": charge, "receipt": pending["receipt"],
            "fillModel": "subsequentObservedCloseProxy"}
    book["fills"].append(fill)
    return fill


def assess(rows, registry, observed, policy, sought, issuer_audit=None):
    result = {}
    for code, row in rows.items():
        if row.get("track") not in shadow.ACTIVE | {"salesWatch"} and code not in sought:
            continue
        quote = close(row, observed)
        evidence, issue = review(row, registry.get(code), observed, policy)
        eligible = (row.get("track") in policy["entryTracks"] and not row.get("excluded")
                    and row.get("financialStatus") == "financialPass")
        state = ("needsData" if issue or quote is None else
                 "watchNotEntryTrack" if not eligible else
                 "watchThesisOrCash" if evidence["thesis"] != "intact" or evidence["postInvestmentCashWon"] <= 0 else
                 "watchPrice" if quote > evidence["entryCeilingWon"] else "entryConditionsMet")
        state, recheck = funding.classify(state, quote, evidence, (issuer_audit or {}).get(code), observed.date().isoformat())
        result[code] = {"track": row.get("track"), "closeWon": quote, "eligible": eligible, "evidence": evidence, "state": state,
                        "recheck": recheck,
                        "publishedFacts": {k: row["screenFacts"][k] for k in
                                           ("annualGrowth", "recentGrowth", "recentOperatingMargin", "recentNetMargin",
                                            "marginDelta", "scope", "annualReceipt", "recentReceipt")
                                           if k in (row.get("screenFacts") or {})},
                        "reasons": [i for i in (issue, "noSameDayTradableClose" if quote is None else None) if i]}
    return result


def next_action(book, assessments, observed, policy):
    pos = book["position"]
    if pos:
        current = assessments.get(pos["code"], {})
        e, price = current.get("evidence"), current.get("closeWon")
        if e is None or price is None:
            return ("holdingNeedsCapitalEvidence" if current.get("state") == "watchCapitalEvidence"
                    else "holdingNeedsVerifiedData"), None
        code = pos["code"]
        if e["thesis"] == "broken":
            return "documentedThesisBroken", signal("exit", code, pos["shares"], price, e, observed)
        if e["thesis"] != "intact" or e["postInvestmentCashWon"] <= 0:
            return "holdingWarningNoAdd", None
        if price >= e["upperValueWon"] and not pos["trimmed"] and pos["shares"] >= 2:
            n = max(1, pos["shares"] * policy["trimPositionPct"] // 100)
            return "upperValuationReached", signal("trim", code, n, price, e, observed)
        if (not pos["added"] and not pos["trimmed"] and e["periodEnd"] > pos["entryPeriodEnd"]
            and e["recentReceipt"] > pos["entryReceipt"]
            and price <= e["entryCeilingWon"]):
            amount = min(book["cashWon"], policy["slotBudgetWon"] * policy["addBudgetPct"] // 100)
            size = shares_to_buy(amount, e["entryCeilingWon"], policy)
            if size:
                return "newReportSupportsAdd", signal("add", code, size, e["entryCeilingWon"], e, observed)
        return "hold", None
    matches = [(c, r) for c, r in assessments.items() if r["state"] == "entryConditionsMet"]
    matches.sort(key=lambda x: (x[1]["closeWon"] / x[1]["evidence"]["entryCeilingWon"], x[0]))
    amount = min(book["cashWon"], policy["slotBudgetWon"] * policy["initialBudgetPct"] // 100)
    for code, row in matches:
        e = row["evidence"]
        quantity = shares_to_buy(amount, e["entryCeilingWon"], policy)
        if quantity:
            return "firstEntryConditionsMet", signal("entry", code, quantity, e["entryCeilingWon"], e, observed)
    return ("noEligibleEntryWithinBudget" if matches else "noVerifiedEntry"), None


def run(envelope, registry, policy, previous=None, filing_audit=None):
    policy_check(policy)
    if registry["schema"] != 1 or not isinstance(registry["issuers"], dict) or not isinstance(registry.get("valuationReviews", {}), dict):
        raise ValueError("unknown evidence registry schema")
    observed, ready, rows = index_capture(envelope)
    day = observed.date().isoformat()
    inputs = {"captureSha256": envelope["snapshotSha256"], "evidenceSha256": shadow.fingerprint(registry),
              "policySha256": shadow.fingerprint(policy)}
    if filing_audit is not None:
        inputs["filingAuditSha256"] = shadow.fingerprint(filing_audit)
    if registry.get("valuationReviews"):
        inputs["valuationReviewVersion"] = review_prices.VERSION
    if previous is not None:
        if set(previous) != {"book", "report", "sha256"} or previous != seal(previous["book"], previous["report"]):
            raise ValueError("paper state hash mismatch")
        book = json.loads(json.dumps(previous["book"]))
        if book["policySha256"] != inputs["policySha256"]:
            raise ValueError("policy changed; use a separate non-comparable paper book")
        if day == book["lastDay"] and inputs == previous["report"]["inputs"]:
            return previous
        if day <= book["lastDay"]:
            raise ValueError("out-of-order date or conflicting same-day replay")
    else:
        book = initial(policy)
    sought = {x["code"] for x in (book["position"], book["pending"]) if x}
    assessments = assess(rows, registry["issuers"], observed, policy, sought, filing_audit["issuerFacts"] if filing_audit else None)
    pending = book["pending"]
    execution = try_fill(book, pending, assessments, observed, ready, policy) if pending else None
    decision, intent = (next_action(book, assessments, observed, policy) if ready else ("captureIncompleteNoTrade", None))
    book.update(lastDay=day, pending=intent)
    minimal = {}
    research_reviews = registry.get("valuationReviews", {})
    audited = (filing_audit or {}).get("issuerFacts", {})
    for code, row in assessments.items():
        e = row["evidence"]
        minimal[code] = {k: row[k] for k in ("track", "closeWon", "state", "reasons", "publishedFacts")}
        if row["recheck"]:
            minimal[code]["recheck"] = row["recheck"]
        if filing_audit is not None and (reviewed := filing_audit["issuerFacts"].get(code)):
            draft = reviewed.get("originalNotes", {})
            extra = reviewed.get("materialEventOriginals", {})
            notes_found = draft.get("findings", []) + [r for doc in extra.get("observed", []) for r in doc["findings"]]
            minimal[code]["filingFollowup"] = {
                "status": reviewed["status"],
                "noteTopics": sorted({r["category"] for r in notes_found if r["requiresResolution"]}),
                "materialEventReceipts": [r["receipt"] for r in (reviewed.get("eventFlags") or [])],
            }
        if e:
            minimal[code].update({k: e[k] for k in ("recentReceipt", "periodEnd", "thesis", "entryCeilingWon", "upperValueWon", "finding", "sources")})
            if "valuationBridge" in e:
                minimal[code]["valuationBridge"] = e["valuationBridge"]
        minimal[code]["valuationReview"] = review_prices.evaluate(
            audited.get(code), research_reviews.get(code),
            {"closeWon": row["closeWon"], "listedShares": rows[code]["marketQuote"].get("listedSharesAtClose")},
            observed, policy, engine, ready=ready)
    report = {"asOf": day, "observedAt": observed.isoformat(), "inputs": inputs, "universeSize": len(rows),
              "coverage": envelope["payload"].get("coverage", {}), "captureBlockers": envelope["payload"]["blockers"],
              "candidateStates": dict(Counter(r["state"] for r in assessments.values())), "decision": decision,
              "valuationReviewCounts": dict(Counter(r["valuationReview"]["status"] for r in minimal.values())),
              "expiredOrFilledPreviousIntent": execution, "nextIntent": intent, "assessments": minimal,
              "mode": "unvalidatedPaperOnly", "waitClassificationVersion": funding.VERSION, "realOrders": False}
    report["paperRegularClose"] = envelope["payload"].get("paperRegularClose") or {"status":"twoSourceRegularCloseNotCaptured"}
    if filing_audit is not None:
        report["filingAudit"] = filing_audit
    return seal(book, report)


def seal(book, report):
    payload = {"book": book, "report": report}
    return payload | {"sha256": shadow.fingerprint(payload)}


def write(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        handle.write(shadow.canonical(state) + b"\n")
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def progress(stage, **counts):
    print(json.dumps({"stage": stage, **counts}), flush=True)


def filing_inputs(envelope, previous, policy):
    observed, ready, rows = index_capture(envelope)
    key = os.environ.get("DART_API_KEY") or os.environ.get("OPENDART_API_KEY")
    codes = filings.select(rows, previous, policy)[0] if ready else []
    if ready and not key:
        raise ValueError("OpenDART key needed for qualifying filing capture")
    raw = filings.collect_raw(rows, codes, envelope["payload"]["period"], observed, shadow.scan, key) if codes else {}
    collected = datetime.now(shadow.scan.KST)
    if collected.date() != observed.date():
        raise ValueError("filing follow-up crossed the decision date")
    return shadow.sealed({"captureSha256": envelope["snapshotSha256"], "collectedAt": collected.isoformat(),
                          "codes": codes, "raw": raw}, {"version": "growth-paper-filings-v2"})


def from_filings(envelope, raw, registry, policy, previous):
    if (not shadow.verify(raw) or raw["protocol"] != {"version": "growth-paper-filings-v2"}
        or raw["payload"]["captureSha256"] != envelope["snapshotSha256"]):
        raise ValueError("filing inputs do not match the sealed market snapshot")
    observed, collected = (local(s) for s in (envelope["payload"]["observedAt"], raw["payload"]["collectedAt"]))
    if collected < observed or collected.date() != observed.date():
        raise ValueError("filing inputs are not from the market decision date")
    if registry.get("schema") != 1 or not isinstance(registry.get("reviews"), dict):
        raise ValueError("review registry schema invalid")
    data, audit = filings.build(envelope, registry["reviews"], raw["payload"]["codes"],
                                raw["payload"]["raw"], previous, policy, engine)
    return data | {"valuationReviews": registry.get("valuationReviews", {})}, audit | {
        "rawSha256": raw["snapshotSha256"], "reviewSha256": shadow.fingerprint(registry["reviews"])}


def replay_valuation(state, registry, policy, when):
    if set(state) != {"book", "report", "sha256"} or state != seal(state["book"], state["report"]):
        raise ValueError("paper state hash mismatch")
    report = state["report"]
    observed = local(report["observedAt"])
    if not observed <= when or observed.date() != when.date() or report["asOf"] != observed.date().isoformat():
        raise ValueError("the review must use the archived market date, after its capture time")
    audit = report["filingAudit"]["issuerFacts"]
    quotes = report["paperRegularClose"]
    covered = set(quotes["requested"]) if quotes.get("basis") == regular.BASIS else set()
    reviews = registry.get("valuationReviews", {})
    results = {code: review_prices.evaluate(
        facts, reviews.get(code), {"closeWon": report["assessments"].get(code, {}).get("closeWon") if code in covered else None},
        when, policy, engine, ready=not report["captureBlockers"], retrospective=True)
        for code, facts in audit.items()}
    return {"asOf": report["asOf"], "reviewedAsOf": when.isoformat(), "mode": "retrospectiveResearchOnly",
            "realOrders": False, "sourceStateSha256": state["sha256"], "reviewRegistrySha256": shadow.fingerprint(reviews),
            "policySha256": shadow.fingerprint(policy),
            "counts": dict(Counter(result["status"] for result in results.values())), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--capture", type=Path, help="Replay an existing sealed snapshot.")
    source.add_argument("--collect", action="store_true", help="Fetch the current KRX and OpenDART universe.")
    source.add_argument("--review-audit", type=Path, help="Recalculate research prices from a sealed same-date paper audit; never modify the book.")
    parser.add_argument("--review-as-of", help="Explicit KST timestamp after the archived capture, on the same date.")
    parser.add_argument("--review-output", type=Path, help="Write a new review JSON file (audit replay only).")
    parser.add_argument("--state", type=Path)
    parser.add_argument("--initialize", action="store_true", help="Explicitly create a new simulation, only if no book exists.")
    parser.add_argument("--evidence", type=Path, default=ROOT / "growth-paper-evidence.json")
    parser.add_argument("--policy", type=Path, default=ROOT / "growth-paper-policy.json")
    parser.add_argument("--archive-capture", type=Path, help="Save an original sealed input for replay.")
    parser.add_argument("--archive-filings", type=Path, help="Save the official filing inputs with the snapshot hash.")
    parser.add_argument("--filing-inputs", type=Path, help="Replay with a sealed filing artifact from the same capture.")
    parser.add_argument("--require-market-inputs", action="store_true", help="Preserve diagnostics but fail if no actual matched close or filing.")
    args = parser.parse_args()
    if args.review_audit:
        if not args.review_as_of or any((args.state, args.initialize, args.archive_capture, args.archive_filings,
                                         args.filing_inputs, args.require_market_inputs)):
            parser.error("--review-audit requires --review-as-of and cannot write or advance a paper book")
        policy = read(args.policy)
        policy_check(policy)
        result = replay_valuation(read(args.review_audit), read(args.evidence), policy, local(args.review_as_of))
        if args.review_output:
            try:
                shadow.save_once(args.review_output, result)
            except FileExistsError:
                parser.error("--review-output must be a new path")
            print(json.dumps(result["counts"]))
        else:
            print(json.dumps(result, ensure_ascii=True, indent=2))
        return
    if not args.state or args.review_as_of or args.review_output:
        parser.error("--state is required for a collection or a market snapshot replay")
    previous = read(args.state) if args.state.is_file() else None
    policy, registry = read(args.policy), read(args.evidence)
    policy_check(policy)
    if previous is not None and (set(previous) != {"book", "report", "sha256"}
                                 or previous != seal(previous["book"], previous["report"])):
        parser.error("paper state hash mismatch")
    if previous is not None and previous["book"]["policySha256"] != shadow.fingerprint(policy):
        parser.error("policy changed; use a separate non-comparable paper book")
    if args.collect and args.filing_inputs:
        parser.error("a live collection cannot reuse historical filing inputs")
    if previous is None and not args.initialize:
        parser.error("paper state missing; refusing to silently reinitialize")
    if args.initialize and previous is not None:
        parser.error("paper state exists; refusing to overwrite it")
    if args.collect:
        now = datetime.now(shadow.scan.KST)
        if now.time() < time(16):
            parser.error("current KST session close is not yet available")
        if previous and previous["book"]["lastDay"] == now.date().isoformat():
            if previous != seal(previous["book"], previous["report"]):
                parser.error("paper state hash mismatch")
            print("Current KST session already recorded; no new collection or simulated action.")
            return
        protocol = read(ROOT / "growth-strategy-validation-protocol.json")
        book = (previous or {}).get("book", {})
        held = {book[k]["code"] for k in ("position", "pending") if book.get(k)}
        captured = shadow.collect(protocol, allow_dart=True, paper_discovery=True, held_codes=held)
        progress("universeCaptured", asOf=captured["asOf"], listed=len(captured["rows"]),
                 dart=captured["dartStatus"], comparable=captured["coverage"]["comparableMetrics"],
                 scored=captured["coverage"]["scored"], blockers=captured["blockers"])
        rows = {r["code"]:r for r in captured["rows"]}
        queue, _ = filings.select(rows, previous, policy)
        checked = regular.verify_queue(captured, queue)
        quotes = checked["paperRegularClose"]
        progress("regularClosesChecked", requested=len(queue), verified=quotes["verified"],
                 results=quotes["results"], blockers=checked["blockers"])
        envelope = shadow.sealed(checked, protocol)
    else:
        envelope = read(args.capture)
    raw, audit = None, None
    if args.collect or args.filing_inputs:
        raw = filing_inputs(envelope, previous, policy) if args.collect else read(args.filing_inputs)
        if args.collect:
            progress("filingInputsCaptured", requested=len(raw["payload"]["codes"]))
        registry, audit = from_filings(envelope, raw, registry, policy, previous)
    result = run(envelope, registry, policy, previous, audit)
    if args.archive_capture:
        shadow.save_once(args.archive_capture, envelope)
    if args.archive_filings and raw:
        shadow.save_once(args.archive_filings, raw)
    write(args.state, result)
    summary = {k: result["report"][k] for k in
               ("asOf", "universeSize", "candidateStates", "valuationReviewCounts", "captureBlockers", "decision", "realOrders")}
    if audit is not None:
        summary["filingBatch"] = {"attempted": len(audit["attempted"]), "deferred": audit["deferredCount"],
                                  "readyForPaper": len(audit["qualified"]),
                                  "statuses": dict(Counter(v["status"] for v in audit["issuerFacts"].values()))}
    summary["paperRegularClose"] = result["report"]["paperRegularClose"]
    print(json.dumps(summary, ensure_ascii=False))
    if args.require_market_inputs and (result["report"]["captureBlockers"] or not audit
                                      or not any("ttm" in v for v in audit["issuerFacts"].values())):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
