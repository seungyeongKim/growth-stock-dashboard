"""Publish a bounded review-only feed. No paper book or order interface is used."""

import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta
import importlib
import json
import os
from pathlib import Path

import growth_discovery_review as discovery
import growth_auto_review as auto_review
import growth_thesis_review as thesis
import growth_hold_review as holds
import growth_hold_rechecks as rechecks
import growth_candidate_tracking as tracking
import growth_note_progress as note_progress
import growth_evidence_ledger as evidence_ledger
import growth_cb_rollforward as cb_rollforward
import growth_scan_followup as scan_followup
import growth_first_entry as first_entry
import growth_first_entry_ledger as entry_ledger
import growth_entry_timing as entry_timing
import growth_valuation_watch as value_watch
import growth_value_scenarios as value_scenarios
import growth_assumption_reference as assumption_reference
import growth_issuer_sector_reference as issuer_sector_reference
import growth_review_health as review_health
import growth_fundamental_history as fundamental_history
import growth_accounting_review as accounting_review


paper = importlib.import_module("run-growth-paper")
review, scan, market, filings = paper.review_prices, paper.shadow.scan, paper.regular, paper.filings
ROOT = Path(__file__).resolve().parents[2]
FEED = ROOT / "data/daily-valuation-review.json"
MARKET_SCAN = ROOT / "data/market-growth-scan.json"
HANDOFF = ROOT / "research/growth-selection-handoff-latest.json"
SELECTION_AUDIT = ROOT / "research/growth-selection-latest.json"
THESIS_RECORDS = Path(__file__).with_name("growth-thesis-evidence.json")
SCHEDULE_KST = time(20, 43)
MAX_CATCH_UP = timedelta(hours=48)
MAX_MANUAL_AGE_DAYS = 6


class SessionAlreadyPublished(ValueError):
    pass


def explicit_session_cutoff(start, day):
    age = (start.date() - day).days
    if day.weekday() >= 5 or not 0 <= age <= MAX_MANUAL_AGE_DAYS or (not age and start.time() < time(16)):
        raise ValueError("A completed weekday within the historical quote window is required; no data was changed.")
    if not age:
        return start
    return (start - timedelta(days=age)).replace(hour=SCHEDULE_KST.hour, minute=SCHEDULE_KST.minute,
                                                second=0, microsecond=0)


def scheduled_slot(start, scheduled_at):
    if scheduled_at.utcoffset() is None or scheduled_at > start:
        raise ValueError("Invalid GitHub run creation time; no data was changed.")
    slot = scheduled_at.astimezone(scan.KST).replace(hour=SCHEDULE_KST.hour, minute=SCHEDULE_KST.minute,
                                                     second=0, microsecond=0)
    if slot > scheduled_at:
        slot -= timedelta(days=1)
    while slot.weekday() >= 5:
        slot -= timedelta(days=1)
    return slot


def session_cutoff(start, scheduled_at=None):
    if scheduled_at is None:
        if start.weekday() >= 5 or start.time() < time(16):
            raise ValueError("A completed weekday KRX session is required; no data was changed.")
        return None
    slot = scheduled_slot(start, scheduled_at)
    next_open = (slot + timedelta(days=1)).replace(hour=9, minute=0)
    while next_open.weekday() >= 5:
        next_open += timedelta(days=1)
    if start - slot > MAX_CATCH_UP or start >= next_open:
        raise ValueError("The inferred KRX session is outside the bounded catch-up window; no data was changed.")
    return slot


def compact(as_of, observed, mode, names, results, closes):
    companies = {}
    for code, r in results.items():
        close = closes.get(code)
        if not paper.integer(close, 1):
            close = None
        if r["status"] not in {"held", "calculated"} or r["executionEligible"] is not False:
            raise ValueError("valuation feed requires review-only results")
        inside = "regularPriceWithinCeiling" in r["reasonCodes"]
        row = {"name": names.get(code) or code, "status": r["status"], "closeWon": close,
               "label": ("근거 보완" if r["status"] == "held" else "가격 기준 충족" if inside else "가격 대기"),
               "reasonCodes": r["reasonCodes"], "finding": r.get("finding"),
               "nextChecks": r["nextChecks"], "sources": r.get("sources", [])}
        if r["status"] == "calculated":
            entry, raw, high = (r[k] for k in ("reviewCeilingWon", "rawReviewCeilingWon", "improvementScenarioWon"))
            if not paper.integer(entry, 1) or not entry <= raw <= high or close != r["closeWon"]:
                raise ValueError("calculated valuation is not supported by a quote and ordered prices")
            row.update(reviewCeilingWon=entry, rawReviewCeilingWon=raw, improvementScenarioWon=high,
                       valuationBaseWon=r["valuationBaseWon"], dilutedShares=r["dilutedShares"],
                       assumptions=r["assumptions"])
            if scenarios := value_scenarios.build(r, as_of=as_of):
                row["valuationScenarios"] = scenarios
        if "thesisReview" in r:
            row["thesisReview"] = r["thesisReview"]
        if r.get("holdDiagnostics") is not None:
            row["holdDiagnostics"] = r["holdDiagnostics"]
        companies[code] = row
    return {"schema": 1, "asOf": as_of, "observedAt": observed, "mode": mode, "executionEnabled": False,
            "counts": dict(Counter(v["status"] for v in companies.values())), "companies": companies}


def replay(path, when, registry, policy):
    old = paper.read(path)
    out = paper.replay_valuation(old, registry, policy, when)
    names = {c: r["name"] for c, r in registry["valuationReviews"].items()}
    close = {c: row.get("closeWon") for c, row in old["report"]["assessments"].items()}
    return compact(out["asOf"], out["reviewedAsOf"], "archivedVerification", names, out["results"], close)


def collect(registry, policy, *, market_scan=None, previous=None, scheduled_at=None, session_day=None, thesis_records=None,
            previous_handoff=None, follow_scan=False, entry_history=None, entry_comparisons=None, entry_timing_saved=None, selection_audit=None):
    start = datetime.now(scan.KST)
    if (scheduled_at is not None and not follow_scan and previous and previous.get("schema") == 1 and
            previous.get("executionEnabled") is False and previous.get("mode") == "dailyCollection"):
        intended = scheduled_slot(start, scheduled_at).date().isoformat()
        if previous["asOf"] >= intended:
            raise SessionAlreadyPublished(intended)
    if follow_scan:
        cutoff, scanned = scan_followup.basis(previous, market_scan, start, policy["entryTracks"], paper.local)
    else:
        cutoff = explicit_session_cutoff(start, session_day) if session_day else session_cutoff(start, scheduled_at)
    target = cutoff or start
    delayed = target.date() != start.date()
    session_date = target.date().isoformat()
    if previous and previous["asOf"] > session_date:
        raise ValueError("Refusing to collect for an older session than the published valuation.")
    if not follow_scan and previous and previous["asOf"] == session_date and previous.get("mode") == "dailyCollection":
        raise SessionAlreadyPublished(session_date)
    docket = registry["valuationReviews"]
    if not 1 <= len(docket) <= 20 or not all(paper.CODE.fullmatch(code) for code in docket):
        raise ValueError("review coverage must contain 1-20 listed codes")
    matched_scan = scanned if follow_scan else None
    if not follow_scan and scan_followup.before_next_open(start, target.date()):
        matched_scan = scan_followup.same_session(market_scan, target.date(), start, policy["entryTracks"], paper.local)
    queue = discovery.plan(market_scan, scan_followup.last_discovery(previous).get("lastAttempted"),
                           docket, start if matched_scan else target, policy, paper)
    if matched_scan and queue["status"] == "ready":
        queue["scanSession"] = session_date
    choices = queue["available"]
    watched = value_watch.load(previous, entry_history)
    slots = min(discovery.DAILY_LIMIT, max(0, discovery.MAX_FEED_ROWS - len(docket)))
    if follow_scan:
        if queue["status"] != "ready":
            raise scan_followup.Skip("lateScanShapeNotSupported")
        unreviewed = {c: row for c, row in choices.items() if c not in previous["companies"]}
        selected = {c: unreviewed[c] for c in list(unreviewed)[:slots]}
        if not selected:
            out = compact(session_date, target.isoformat(timespec="seconds"), "dailyCollection", {}, {}, {})
            out["discovery"] = {k: queue[k] for k in ("status", "screenedAt", "eligible", "scanSession", "lastAttempted")} | {
                "reviewedToday": 0, "deferred": len(unreviewed),
                "candidateTracking": tracking.update(previous, previous_handoff, queue, docket, {}, session_date)}
            return scan_followup.append(previous, out, scanned, start, 0, previous.get("filingNoteCheckpoint"),
                                        previous.get("holdRechecks", {}).get("queue", {}))
    key = os.getenv("DART_API_KEY") or os.getenv("OPENDART_API_KEY")
    if not key:
        raise ValueError("OpenDART credential is unavailable")
    listings = scan.try_kind()
    if not listings:
        raise ValueError("KIND listing identity unavailable")
    annual_year, interim = scan.period_plan(target.date())
    try:
        mapping = scan.dart_codes(key)
    except RuntimeError:
        mapping = scan.filing_codes(key, annual_year, interim, target.date())
    pending = rechecks.load(previous, docket, choices, target.date(), paper)
    signals = rechecks.notices(pending, mapping, target.date(), filings, scan, key) if pending and not follow_scan else {}
    due, waiting_due = ({}, 0) if follow_scan else rechecks.select(pending, signals, target.date(), slots)
    if not follow_scan:
        selected = {c: pending[c]["choice"] for c in due if c not in docket}
        fresh = [c for c in choices if c not in pending]
        selected.update({c: choices[c] for c in fresh[:slots - len(selected)]})
    standard_codes = set(selected) if follow_scan else set(docket) | set(selected)
    watch_codes = set(watched) & standard_codes if follow_scan else value_watch.light_codes(watched, standard_codes)
    codes = standard_codes | watch_codes
    roster = {code: row for group in listings.values() for code, row in group.items()}
    rows = {code: roster[code] for code in sorted(codes & roster.keys())}
    if not rows:
        raise ValueError("No review issuer in the official current roster")
    map_time = cutoff or datetime.now(scan.KST)
    if delayed or follow_scan:
        def get_mark(code, **kwargs):
            return code, market.inspect_historical(rows[code], map_time, **kwargs)
        valid = market.valid_historical
    else:
        groups = dict(zip(scan.MARKETS, scan.parallel(
            lambda m: scan.market_prices(m, set(rows) & set(listings[m])), scan.MARKETS, workers=2)))
        map_time = datetime.now(scan.KST)
        def get_mark(code, **kwargs):
            row = rows[code]
            return code, market.inspect(row | {
                "marketQuote": paper.shadow.mark(groups[row["market"]].get(code), map_time)}, map_time, **kwargs)
        valid = market.valid
    initial_marks = dict(scan.parallel(get_mark, sorted(rows), workers=5))
    def recheck(code):
        if initial_marks[code].get("status") == "daumDailySourceUnavailable":
            return get_mark(code, reader=market.expanded_primary_window)
        return get_mark(code)
    marks, retried = market.recheck_marks(initial_marks, recheck, scan.parallel)
    verified = {code: mark for code, mark in marks.items()
                if valid(mark, code, rows[code]["market"], map_time)}
    quote_diagnostics = {code: market.diagnostic(initial_marks[code], mark, code in retried, code in verified)
                         for code, mark in marks.items() if code in retried or code not in verified or "datedBarRetry" in initial_marks[code]}
    print(json.dumps({"stage": "regularCloses", "session": session_date, "catchUp": delayed,
                      "requested": len(rows), "verified": len(verified),
                      "coverage": dict(Counter(m.get("status") for m in marks.values())),
                      "rechecked": len(retried), "datedBarRetries": sum("datedBarRetry" in m for m in initial_marks.values()),
                      "diagnostics": quote_diagnostics}), flush=True)
    if not (verified.keys() & standard_codes):
        raise ValueError(f"No cross-checked KRX closes for {session_date}; retaining the last published result.")
    mapped = [mapping[c] for c in sorted(rows.keys() & standard_codes) if c in mapping]
    if not mapped:
        raise ValueError("No current OpenDART issuer mapping")
    annual = scan.fetch_financials(key, mapped, annual_year, "11011")
    recent = scan.fetch_financials(key, mapped, *interim[:2]) if interim else {}
    if extra := [mapping[c] for c in sorted(rows.keys() - standard_codes) if c in mapping]:
        try:
            watch_annual = scan.fetch_financials(key, extra, annual_year, "11011", bounded=True)
            watch_recent = scan.fetch_financials(key, extra, *interim[:2], bounded=True) if interim else {}
            annual |= watch_annual
            recent |= watch_recent
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            print(json.dumps({"stage": "valuationWatchFinancialsUnavailable", "session": session_date}), flush=True)
    when = cutoff or datetime.now(scan.KST)
    import growth_cash_handoff
    viewer = growth_cash_handoff.session() if target.date()==start.date() else None
    if target.date() != when.date() or not annual:
        raise ValueError("No comparable OpenDART annual capture for the target session.")
    reserve_rows = {}
    parked = []
    if not follow_scan and not delayed:
        parked = note_progress.reserve_issuers(previous, roster.keys() & mapping.keys(), codes, session_date)
        if parked:
            try:
                corps = [mapping[code] for code in parked]
                reserve_annual = scan.fetch_financials(key, corps, annual_year, "11011", bounded=True)
                reserve_recent = scan.fetch_financials(key, corps, *interim[:2], bounded=True) if interim else {}
                reserve_prior = scan.fetch_financials(key, corps, interim[0] - 1, interim[1], bounded=True) if interim else {}
                for code in parked:
                    metrics = paper.shadow.metrics(reserve_annual.get(code, {}), reserve_recent.get(code, {}),
                                                   interim, when.date())[0]["metrics"]
                    if metrics and interim:
                        prior = paper.shadow.as_filed(reserve_prior.get(code, {}), when.date())
                        comparable = scan.interim_statement(prior, metrics["scope"], interim[1])
                        if comparable:
                            metrics = metrics | {"priorPeriodReceipt": comparable["receipt"]}
                    reserve_rows[code] = {"dartCorpCode": mapping[code], "metrics": metrics}
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                print(json.dumps({"stage": "reservedFilingIdentityUnavailable", "session": session_date}), flush=True)
    period = {"annual": annual_year, "interim": interim}
    period_end = filings.end_for(interim[0], interim[1]) if interim else filings.end_for(annual_year, "11011")
    for c, row in rows.items():
        row["dartCorpCode"] = mapping.get(c)
        row.update(paper.shadow.metrics(annual.get(c, {}), recent.get(c, {}), interim, when.date())[0])
    def check_watch(code):
        representation = watched[code]
        notices = value_watch.notice_index(representation, mapping.get(code), session_date, filings, scan, key)
        return value_watch.monitor(representation, rows.get(code, {}), verified.get(code, {}), notices,
                                   session_date, policy["entryTracks"])

    if watch_codes:
        scan.parallel(check_watch, sorted(watch_codes), workers=4)
    ready = [c for c in sorted(docket.keys() & rows.keys()) if docket[c]["status"] == "reviewed" and rows[c]["metrics"]]
    raw = filings.collect_raw(rows, ready, period, when, scan, key, source_documents=False) if not follow_scan else {}
    candidates = [c for c in selected if c in rows and rows[c]["metrics"] and not rows[c].get("excluded") and
                  rows[c]["financialStatus"] == "financialPass" and rows[c].get("track") in policy["entryTracks"]]
    pinned_due = [c for c in due if c in docket and (rows.get(c) or {}).get("metrics")]
    normal_originals = set(pinned_due) | set(candidates)
    explicit_hold = {c for c, d in docket.items() if d["status"] == "hold"}
    watch_deep = [] if follow_scan else value_watch.detailed_codes(watched, watch_codes, normal_originals | explicit_hold)
    originals_requested = pinned_due + candidates + watch_deep
    new_raw = filings.collect_raw(rows, originals_requested, period, when, scan, key,
                                  event_progress=note_progress.load(previous)) if originals_requested else {}
    print(json.dumps({"stage": "financialReview", "datedMetrics": sum(bool(r["metrics"]) for r in rows.values()),
                      "fullStatementChecks": len(ready) + len(originals_requested), "screenedQueue": queue["status"],
                      "newSelected": list(selected), "originalFilingChecks": len(originals_requested),
                      "holdRechecks": list(due)}), flush=True)

    def reconcile(c, bundles):
        if c not in bundles:
            return None
        if issue := bundles[c].get("issue"):
            return {"status": issue}
        try:
            reported = filings.reconcile(rows[c], bundles[c], period, when)
            if c in explicit_hold or not bundles[c].get("originalDocuments"):
                return reported
            return growth_cash_handoff.recover(reported, rows[c].get("name") or names.get(c), viewer)
        except filings.Gap as exc:
            return {"status": str(exc)}
        except (KeyError, TypeError, ValueError, AttributeError):
            return {"status": "filingDataShapeNotReconciled"}

    results, names, closes, checked, recheck_results, valuation_facts, valuation_proofs = {}, {}, {}, set(), {}, {}, {}
    full_hashes = {}
    note_ledger, note_updates, note_audits, evidence_updates, cb_errors = note_progress.load(previous), {}, {}, {}, set()
    for code in parked:
        note_ledger[code] = note_ledger[code] | {"lastIdentityCheckedOn": session_date}

    def advance_notes(code, raw, facts):
        checkpoint, status = note_progress.update(raw, facts, note_ledger.get(code), session_date)
        if status:
            note_ledger[code] = checkpoint
            note_updates[code] = status
        return any(d["indexedNow"] and d["remainingUnindexed"] for d in (status or {}).values())

    def prior_thesis_field(code,field):
        old = previous or {}
        primary = (old.get("companies") or {}).get(code, {})
        supplement = ((old.get("scanFollowup") or {}).get("companies") or {}).get(code, {})
        watch = ((old.get("valuationWatch") or {}).get("records") or {}).get(code, {})
        return ((watch.get("latestThesis") or {}).get(field) or
                (supplement.get("thesisReview") or {}).get(field) or
                (primary.get("thesisReview") or {}).get(field))

    def prior_business(code):
        return prior_thesis_field(code,"businessFilingEvidence")

    def describe_evidence(code, raw, facts, audit):
        if audit:
            note_audits[code] = audit
        try:
            evidence_updates[code] = evidence_ledger.build(session_date, results[code], facts, issuer_name=names[code],
                                                           audit=audit, progress=note_updates.get(code), raw=raw)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            # An optional evidence summary must not replace or prevent a valid dated review.
            cb_errors.add(code)
            print(json.dumps({"stage": "filingEvidenceLedgerUnavailable", "code": code}), flush=True)

    def follow_cb(code):
        dilution = evidence_updates[code]["topics"]["dilution"]
        try:
            followup = cb_rollforward.capture(dilution["reportedIssueTerms"], mapping.get(code), session_date,
                                              new_raw.get(code), scan, filings, key)
        except cb_rollforward.OPERATIONAL_ERRORS:
            print(json.dumps({"stage": "cbRollforwardUnavailable", "code": code}), flush=True)
        else:
            if followup:
                dilution["cbRollforward"] = followup
                return followup["state"]
        return "rollforwardUnavailable"

    thesis_records = thesis_records or {}
    for c, d in (() if follow_scan else docket.items()):
        row = rows.get(c, {})
        names[c] = row.get("name") or d["name"]
        quote = verified.get(c, {})
        closes[c] = quote.get("priceWon")
        quote_basis = {"closeWon": closes[c], "listedShares": quote.get("listedSharesAtClose")}
        metrics = row.get("metrics")
        capture = new_raw if c in pinned_due else raw
        if c in capture:
            facts = reconcile(c, capture)
            if facts and facts.get("ttm") and isinstance(facts.get("eventFlags"), list):
                checked.add(c)
        else:
            # Unpriced holds can carry the previous rationale, never an approved prior-period amount.
            facts = ((metrics or {}) | {"periodEnd": period_end, "priorPeriodReceipt": d.get("priorPeriodReceipt")})
        # An undated qualitative hold is not point-in-time evidence in a catch-up.
        if delayed and d.get("status") == "hold":
            d = None
        results[c] = review.evaluate(facts, d, quote_basis, when, policy, paper)
        valuation_facts[c], valuation_proofs[c] = facts, d
        results[c]["thesisReview"] = thesis.build(results[c], facts, thesis_records.get(c), when, paper, raw=capture.get(c), prior_business=prior_business(c),
                                                  prior_shareholder=prior_thesis_field(c,"shareholderGrowth"),
                                                  prior_cash_drivers=prior_thesis_field(c,"operatingCashDrivers"),
                                                  prior_asset_efficiency=prior_thesis_field(c,"assetEfficiency"),
                                                  prior_customer_exposure=prior_thesis_field(c,"customerExposure"),
                                                  prior_segment_profit=prior_thesis_field(c,"segmentProfit"),
                                                  prior_research_investment=prior_thesis_field(c,"researchInvestment"),
                                                  prior_acquisition=prior_thesis_field(c,"acquisitionEvidence"),
                                                  prior_scope_roster=prior_thesis_field(c,"scopeRoster"),
                                                  prior_profit_bridge=prior_thesis_field(c,"profitBridge"))
        audit = None
        continuation = False
        if c in pinned_due and results[c]["status"] == "held":
            continuation = advance_notes(c, capture.get(c), facts)
            # Recheck the evidence while retaining the pre-existing qualitative hold.
            _, audit = auto_review.build(facts, capture.get(c), quote_basis, when, paper, filings,
                                         checkpoint=note_ledger.get(c), viewer=viewer, issuer=names[c])
            for k in ("reasonCodes", "nextChecks", "sources"):
                results[c][k] = list(dict.fromkeys([*results[c].get(k, []), *audit.get(k, [])]))
        results[c]["holdDiagnostics"] = holds.categorize(results[c], facts, capture.get(c), audit)
        if audit or results[c]["status"] == "calculated":
            describe_evidence(c, capture.get(c), facts, audit)
        if c in due:
            recheck_results[c] = rechecks.record(pending, c, {"name": names[c]}, results[c], due[c], target.date(),
                attempted=c in capture, reconciled=bool((facts or {}).get("ttm")),
                observed_receipts=(facts or {}).get("sourceReceipts", []), note_continuation=continuation)
    drafts, automatic, classifications = {}, {}, registry.get("discoveryReviews", {})
    for c, choice in selected.items():
        row, quote = rows.get(c, {}), verified.get(c, {})
        names[c], closes[c] = row.get("name") or choice["name"], quote.get("priceWon")
        facts = reconcile(c, new_raw)
        valuation_facts[c] = facts
        if facts and facts.get("ttm") and isinstance(facts.get("eventFlags"), list):
            checked.add(c)
        active = row if c in candidates else row | {"financialStatus": "discoveryUnconfirmed"}
        continuation = advance_notes(c, new_raw.get(c), facts)
        draft = discovery.filing_draft(active, facts, new_raw.get(c), when, filings, checkpoint=note_ledger.get(c))
        drafts[c] = draft
        full_hashes[c] = draft["documentHashes"]
        close = {"closeWon": closes[c], "listedShares": quote.get("listedSharesAtClose")}
        if c in classifications:
            results[c] = discovery.result_for(draft, facts, classifications[c], close, when, policy, paper)
            valuation_proofs[c] = classifications[c]
        else:
            proof, audit = auto_review.build(facts, new_raw.get(c), close, when, paper, filings,
                                             checkpoint=note_ledger.get(c), viewer=viewer, issuer=names.get(c) or row.get("name"))
            valuation_proofs[c] = proof
            if proof:
                results[c] = review.evaluate(facts, proof, close, when, policy, paper)
                audit["valuationStatus"] = results[c]["status"]
            else:
                result = discovery.result_for(draft, facts, None, close, when, policy, paper)
                result["reasonCodes"] = list(dict.fromkeys([*audit["reasonCodes"], *result["reasonCodes"]]))
                result["nextChecks"] = list(dict.fromkeys([*audit["nextChecks"], *result["nextChecks"]]))
                result["sources"] = list(dict.fromkeys([*result["sources"], *audit["sources"]]))
                results[c] = result
            automatic[c] = audit
        results[c]["thesisReview"] = thesis.build(results[c], facts, thesis_records.get(c), when, paper, raw=new_raw.get(c), prior_business=prior_business(c),
                                                  prior_shareholder=prior_thesis_field(c,"shareholderGrowth"),
                                                  prior_cash_drivers=prior_thesis_field(c,"operatingCashDrivers"),
                                                  prior_asset_efficiency=prior_thesis_field(c,"assetEfficiency"),
                                                  prior_customer_exposure=prior_thesis_field(c,"customerExposure"),
                                                  prior_segment_profit=prior_thesis_field(c,"segmentProfit"),
                                                  prior_research_investment=prior_thesis_field(c,"researchInvestment"),
                                                  prior_acquisition=prior_thesis_field(c,"acquisitionEvidence"),
                                                  prior_scope_roster=prior_thesis_field(c,"scopeRoster"),
                                                  prior_profit_bridge=prior_thesis_field(c,"profitBridge"))
        results[c]["holdDiagnostics"] = holds.categorize(results[c], facts, new_raw.get(c), automatic.get(c))
        continuation = results[c]["status"] == "held" and (continuation or bool(draft["deferredOriginalReceipts"]))
        describe_evidence(c, new_raw.get(c), facts, automatic.get(c))
        attempt = rechecks.record(pending, c, choice, results[c], due.get(c), target.date(), attempted=c in new_raw,
                                  reconciled=bool((facts or {}).get("ttm")),
                                  observed_receipts=(facts or {}).get("sourceReceipts", []), note_continuation=continuation)
        if attempt:
            recheck_results[c] = attempt
    watch_results, watch_audits, watch_evidence = {}, {}, {}
    for c in watch_deep + [c for c in pinned_due if c in watched and c not in explicit_hold]:
        row, quote = rows.get(c, {}), verified.get(c, {})
        facts = reconcile(c, new_raw)
        if facts and facts.get("ttm") and isinstance(facts.get("eventFlags"), list):
            checked.add(c)
        capture = new_raw.get(c)
        quote_basis = {"closeWon": quote.get("priceWon"), "listedShares": quote.get("listedSharesAtClose")}
        if c not in note_updates:
            advance_notes(c, capture, facts)
        draft = discovery.filing_draft(row, facts, capture, when, filings, checkpoint=note_ledger.get(c))
        candidate = classifications.get(c) or docket.get(c)
        # A refreshed qualitative approval must be bound to the newly captured original manifest.
        result = discovery.result_for(draft, facts, candidate, quote_basis, when, policy, paper)
        proof = candidate if result["status"] == "calculated" else None
        audit = None
        if result["status"] != "calculated" and (not candidate or candidate.get("status") == "reviewed"):
            proof, audit = auto_review.build(facts, capture, quote_basis, when, paper, filings,
                                             checkpoint=note_ledger.get(c), viewer=viewer, issuer=names.get(c) or row.get("name"))
            if proof:
                result = review.evaluate(facts, proof, quote_basis, when, policy, paper)
            elif audit:
                for k in ("reasonCodes", "nextChecks", "sources"):
                    result[k] = list(dict.fromkeys([*result.get(k, []), *audit.get(k, [])]))
        result["thesisReview"] = thesis.build(result, facts, thesis_records.get(c), when, paper, raw=capture, prior_business=prior_business(c),
                                              prior_shareholder=prior_thesis_field(c,"shareholderGrowth"),
                                              prior_cash_drivers=prior_thesis_field(c,"operatingCashDrivers"),
                                              prior_asset_efficiency=prior_thesis_field(c,"assetEfficiency"),
                                              prior_customer_exposure=prior_thesis_field(c,"customerExposure"),
                                              prior_segment_profit=prior_thesis_field(c,"segmentProfit"),
                                              prior_research_investment=prior_thesis_field(c,"researchInvestment"),
                                              prior_acquisition=prior_thesis_field(c,"acquisitionEvidence"),
                                              prior_scope_roster=prior_thesis_field(c,"scopeRoster"),
                                              prior_profit_bridge=prior_thesis_field(c,"profitBridge"))
        result["holdDiagnostics"] = holds.categorize(result, facts, capture, audit)
        valuation_facts[c], valuation_proofs[c] = facts, proof
        full_hashes[c] = draft["documentHashes"]
        watch_results[c] = result
        if audit:
            watch_audits[c] = audit
        if c in results:
            results[c] = result
            describe_evidence(c, capture, facts, audit)
        else:
            try:
                watch_evidence[c] = evidence_ledger.build(session_date, result, facts, issuer_name=row.get("name"),
                                                           audit=audit, progress=note_updates.get(c), raw=capture)
            except (AttributeError, IndexError, KeyError, TypeError, ValueError):
                print(json.dumps({"stage": "watchFilingInterpretationUnavailable", "code": c}), flush=True)
    # Existing priced issuers remain on the watch ledger even when they no longer occupy a discovery slot.
    newly_registered = set()
    for c, result in results.items():
        if c not in watched and result["status"] == "calculated":
            watched[c] = value_watch.seed(c, names[c], session_date, result)
            newly_registered.add(c)
            value_watch.monitor(watched[c], rows.get(c, {}), verified.get(c, {}),
                                {"through": (target.date()-timedelta(days=1)).isoformat(), "notices": {}},
                                session_date, policy["entryTracks"])
    for c in value_watch.business_codes(watched, originals_requested, session_date):
        native = filings.fetch_original_native if os.environ.get("GITHUB_ACTIONS") == "true" else None
        value_watch.capture_business_notice(watched[c], session_date,
            lambda receipt: filings.fetch_original(receipt, when.strftime("%Y%m%d"), scan, key, fetcher=native))
    for c, record in watched.items():
        result = watch_results.get(c) or results.get(c)
        if record.get("lastMonitoredOn") == session_date and result is not None:
            if c in originals_requested:
                cash_audit = watch_audits.get(c) or automatic.get(c) or {}
                cash_evidence = {k: cash_audit[k] for k in ("cashTrend", "cashTaxPresentation") if k in cash_audit}
                if cash_evidence:
                    record["latestCashAnalysis"] = {"asOf": session_date} | cash_evidence
                topics = (evidence_updates.get(c) or watch_evidence.get(c) or {}).get("topics") or {}
                interpreted = {k: topics[k]["interpretation"] for k in ("earnings", "dilution")
                               if (topics.get(k) or {}).get("interpretation")}
                if interpreted:
                    record["latestEarningsCapitalAnalysis"] = {"asOf": session_date} | interpreted
            value_watch.finish(record, result, valuation_facts.get(c), valuation_proofs.get(c), session_date,
                               full_review=c in originals_requested, full_hashes=full_hashes.get(c), corp=mapping.get(c))
        if (c in results and (c not in newly_registered or c in originals_requested) and results[c]["status"] == "calculated" and
                record.get("state") not in {"unchangedBasis", "recalculated"}):
            prior_result = results[c]
            held = review.held(["issuerReviewIncomplete"], evidence=prior_result.get("sources"),
                               extra=["기존 가격 추적에서 새 재무·공시 또는 검증 누락이 확인되어 현재 검토 상한을 보류."])
            held["thesisReview"] = thesis.build(held, valuation_facts.get(c), thesis_records.get(c), when, paper,
                                                 raw=new_raw.get(c) or raw.get(c), prior_business=prior_business(c),
                                                 prior_shareholder=prior_thesis_field(c,"shareholderGrowth"),
                                                 prior_cash_drivers=prior_thesis_field(c,"operatingCashDrivers"),
                                                 prior_asset_efficiency=prior_thesis_field(c,"assetEfficiency"),
                                                 prior_customer_exposure=prior_thesis_field(c,"customerExposure"),
                                                 prior_segment_profit=prior_thesis_field(c,"segmentProfit"),
                                                 prior_research_investment=prior_thesis_field(c,"researchInvestment"),
                                                 prior_acquisition=prior_thesis_field(c,"acquisitionEvidence"),
                                                 prior_scope_roster=prior_thesis_field(c,"scopeRoster"),
                                                 prior_profit_bridge=prior_thesis_field(c,"profitBridge"))
            held["holdDiagnostics"] = holds.categorize(held, valuation_facts.get(c), new_raw.get(c), automatic.get(c))
            results[c] = held
            if c in automatic:
                automatic[c]["valuationStatus"] = "held"
            recheck_results.pop(c, None)
            if c in evidence_updates:
                describe_evidence(c, new_raw.get(c) or raw.get(c), valuation_facts.get(c), automatic.get(c))
        elif c in results and results[c]["status"] == "calculated" and record.get("state") in {"unchangedBasis", "recalculated"}:
            pending.pop(c, None)
            if (recheck_results.get(c) or {}).get("outcome") != "calculated":
                recheck_results.pop(c, None)
    reference = assumption_reference.load_for_session(session_date)
    issuer_reference = issuer_sector_reference.load()
    # Store verified accounting periods before removing any held price; a
    # quote gap or a reviewed loss must not erase the fundamental history.
    fresh_fundamentals = []
    for c, facts in valuation_facts.items():
        proof = valuation_proofs.get(c)
        if not proof or proof.get("status") != "reviewed":
            proof = ((watch_audits.get(c) or automatic.get(c) or note_audits.get(c) or {}).get("accountingReview"))
        corp = mapping.get(c)
        if not proof or proof.get("status") != "reviewed" or not isinstance(corp, str):
            continue
        hashes = fundamental_history.original_hashes(facts, new_raw.get(c) or raw.get(c), full_hashes.get(c))
        if observation := fundamental_history.capture(c, corp, facts, proof, hashes, when, policy, paper):
            fresh_fundamentals.append(observation)
    fresh_cash = []
    for c, audit in (note_audits | automatic | watch_audits).items():
        facts = valuation_facts.get(c) or {}
        if observation := fundamental_history.annual_cash(c, mapping.get(c), facts.get("scope"), facts.get("periodEnd"),
                                                            facts.get("annualReceipt"), audit, session_date):
            fresh_cash.append(observation)
    fundamentals = fundamental_history.update(previous, session_date, fresh_fundamentals, fresh_cash=fresh_cash)
    fresh_ids = {p["code"]: p["basisId"] for p in fresh_fundamentals}
    fresh_cash_ids = {p["code"]:p["basisId"] for p in fresh_cash}
    def fundamental_context(c):
        corp = mapping.get(c)
        metrics = (rows.get(c) or {}).get("metrics") or {}
        scope = metrics.get("scope") or (valuation_facts.get(c) or {}).get("scope")
        return fundamental_history.summarize(fundamentals["records"].get(corp), c, corp, scope, session_date,
                                             current_basis=fresh_ids.get(c))
    def annual_cash_context(c):
        corp = mapping.get(c)
        scope = ((rows.get(c) or {}).get("metrics") or {}).get("scope") or (valuation_facts.get(c) or {}).get("scope")
        return fundamental_history.cash_summary(fundamentals["reportedCashRecords"].get(corp),c,corp,scope,session_date,
                                                current_basis=fresh_cash_ids.get(c))
    peer_snapshot = scan.market_peer_reference.validated_snapshot(market_scan, selection_audit, session_date)
    def issuer_context(c):
        row = rows.get(c) or {}
        metrics = row.get("metrics") or {}
        context = issuer_sector_reference.assess(issuer_reference, c, mapping.get(c), metrics.get("scope"), row.get("market"),
                                                 row.get("industry"), metrics.get("recentReceipt"), session_date)
        peers = scan.market_peer_reference.reference_for(peer_snapshot, c, mapping.get(c), row.get("market"), row.get("industry"),
                                                         metrics.get("scope"), metrics.get("annualReceipt"))
        if peers and context is None:
            context = {"asOf": session_date, "usedForValuation": False, "futureGrowthForecastVerified": False, "terminalMultipleVerified": False}
        if peers:
            context["universeIndustryPeers"] = peers
        return context
    def own_multiple(c):
        if c == "000660" and mapping.get(c) == "00164779" and ((rows.get(c) or {}).get("metrics") or {}).get("scope") == "CFS":
            return assumption_reference.own_multiple_reference(reference, c)
    for c, result in results.items():
        if summary := fundamental_context(c):
            result.setdefault("thesisReview", {"evidenceStatus": "unverified"})["fundamentalHistory"] = summary
        if summary := annual_cash_context(c):
            result.setdefault("thesisReview", {"evidenceStatus": "unverified"})["annualCashHistory"] = summary
        if own := own_multiple(c):
            result.setdefault("thesisReview", {"evidenceStatus": "unverified"})["ownMultipleHistory"] = own
        if context := issuer_context(c):
            result.setdefault("thesisReview", {"evidenceStatus": "unverified"})["valuationAssumptionSupport"] = context
    for c, record in watched.items():
        if follow_scan and c not in (watch_codes | newly_registered):
            continue
        value_watch.normalized_history.check_identity(record, mapping.get(c))
        value_watch.value_revision.current_identity(record, mapping.get(c))
        record.pop("ownMultipleHistory", None)
        record.pop("valuationAssumptionSupport", None)
        record.pop("fundamentalHistorySummary", None)
        record.pop("annualCashHistory", None)
        if summary := fundamental_context(c):
            record["fundamentalHistorySummary"] = summary
        if summary := annual_cash_context(c):
            record["annualCashHistory"] = summary
        if own := own_multiple(c):
            record["ownMultipleHistory"] = own
        if context := issuer_context(c):
            record["valuationAssumptionSupport"] = context
    watch_report = value_watch.publish(watched, session_date)
    print(json.dumps({"stage": "valuationWatch", "session": session_date, "tracked": len(watched),
                      "monitored": len(watch_codes | newly_registered), "extraDetailed": len(watch_deep),
                      "states": watch_report["counts"]}), flush=True)
    collected = datetime.now(scan.KST)
    if follow_scan:
        if not scan_followup.before_next_open(collected, target.date()):
            raise scan_followup.Skip("outsideFollowupWindow")
    elif session_day:
        explicit_session_cutoff(collected, session_day)
    elif cutoff:
        session_cutoff(collected, scheduled_at)
    elif collected.date() != start.date():
        raise ValueError("Filing review crossed the session date; retaining the previous publication")
    if delayed and not (checked & verified.keys()):
        raise ValueError(f"No issuer with both verified close and reconciled filings for {session_date}; retaining the previous publication.")
    print(json.dumps({"stage": "verifiedSessionEvidence", "session": session_date,
                      "withCloseAndFilings": len(checked & verified.keys())}), flush=True)
    stamp = when.isoformat(timespec="seconds")
    cb_baselines = {code: evidence["topics"]["dilution"]["cbBaseline"]["state"]
                    for code, evidence in evidence_updates.items()}
    cb_codes = [code for code, state in cb_baselines.items() if state == "reviewableParentBalance"]
    states = (Counter(scan.parallel(follow_cb, cb_codes, workers=cb_rollforward.PARALLEL_WORKERS)) if cb_codes else Counter())
    baseline_states = Counter(cb_baselines.get(c, "baselineDiagnosticUnavailable" if c in cb_errors else "notReviewedThisRun")
                              for c in results)
    cb_coverage = {"eligibleCount": len(cb_codes), "baselineStates": dict(baseline_states), "states": dict(states),
                   "usedForValuation": False}
    print(json.dumps({"stage": "cbRollforward", "session": session_date, **cb_coverage}), flush=True)
    reserved = None
    if not follow_scan and not delayed and datetime.now(scan.KST).date() == when.date():
        native = filings.fetch_original_native if os.environ.get("GITHUB_ACTIONS") == "true" else None
        reserved = note_progress.resume_reserved(previous, rows | reserve_rows, note_updates, note_ledger, session_date,
            lambda receipt: filings.fetch_original(receipt, when.strftime("%Y%m%d"), scan, key, fetcher=native), captures=new_raw)
    out = compact(session_date, stamp, "dailyCollection", names, results, closes)
    for code in out["companies"].keys() & quote_diagnostics.keys():
        out["companies"][code]["regularCloseDiagnostic"] = quote_diagnostics[code]
    out["valuationWatch"] = watch_report
    out["fundamentalHistory"] = fundamentals
    print(json.dumps({"stage":"fundamentalHistory","asOf":session_date,"executionEnabled":False,
                      "issuers":len(fundamentals["records"]),"reviewedThisRun":len(fresh_fundamentals),
                      "storedPackets":sum(len(ps) for ps in fundamentals["records"].values()),
                      "annualCashReviewedThisRun":len(fresh_cash),"annualCashIssuers":len(fundamentals["reportedCashRecords"])}), flush=True)
    out["reviewEvidenceHealth"] = review_health.build(session_date, watched, watch_codes | newly_registered, set(originals_requested),
                                                      results, market_scan, peer_snapshot, followup=follow_scan)
    print(json.dumps({"stage": "reviewEvidenceHealth", **out["reviewEvidenceHealth"]}), flush=True)
    out["cbEvidenceCoverage"] = cb_coverage
    out["filingNoteCheckpoint"] = note_progress.seal(note_ledger, session_date)
    continuity = note_progress.continuity(previous, note_updates, out["filingNoteCheckpoint"], set(originals_requested), session_date)
    if reserved is not None:
        continuity["reservedContinuation"] = reserved
    out["filingNoteContinuity"] = continuity
    print(json.dumps({"stage": "filingNoteContinuity", "supplement": follow_scan, **continuity}), flush=True)
    for code, items in note_updates.items():
        # Reserved work can belong to an issuer outside today's published candidates.
        if code in out["companies"]:
            out["companies"][code]["filingNoteProgress"] = items
    for code in sorted((note_updates.keys() | note_audits.keys()) & out["companies"].keys()):
        work = note_progress.review_work(note_updates.get(code), note_audits.get(code))
        if work is not None:
            out["companies"][code]["filingNoteWork"] = work
    for code, evidence in evidence_updates.items():
        out["companies"][code]["filingEvidenceLedger"] = evidence
    if cutoff:
        out["collectedAt"] = collected.isoformat(timespec="seconds")
    for code, attempt in recheck_results.items():
        out["companies"][code]["recheck"] = attempt
    not_collected = sum(r["outcome"] == "notCollected" for r in recheck_results.values())
    out["holdRechecks"] = {"reviewedToday": len(recheck_results) - not_collected, "dueDeferred": waiting_due,
                          "notCollectedToday": not_collected,
                          "noticeChecks": len(signals), "noticeFailures": sum(v is None for v in signals.values()),
                          "queue": rechecks.bounded(pending)}
    stages = Counter()
    for c, draft in drafts.items():
        reasons = results[c]["reasonCodes"]
        source_pass = c in candidates
        reconciled = draft["statementStatus"] == "reconciled"
        if results[c]["status"] == "calculated":
            stage = "priced"
        elif not source_pass:
            stage = "screenUnconfirmed"
        elif not reconciled:
            stage = "statementsPending"
        elif "discoveryOriginalsIncomplete" in reasons or "discoveryEventWindowMissing" in reasons:
            stage = "originalsOrEventCoveragePending"
        else:
            stage = "valuationEvidencePending"
        stages[stage] += 1
        out["companies"][c]["discovery"] = {k: v for k, v in selected[c].items() if k != "name"} | {
            k: draft[k] for k in ("statementStatus", "originalReceipts", "missingOriginalReceipts", "deferredOriginalReceipts",
                                   "originalDiagnostics", "topics",
                                   "documentHashes", "actionableFindingIds", "manifestCoverage")}
        out["companies"][c]["discovery"]["stage"] = stage
        capture = new_raw.get(c) or {}
        archives = (capture.get("originalDocuments") or {}) | (capture.get("materialEventDocuments") or {})
        filing_requested = source_pass and c in new_raw and capture.get("issue") != "dartIssuerOrComparableReportMissing"
        originals_checked = automatic.get(c, {}).get("checks", {}).get("originals") is True
        out["companies"][c]["discovery"].update(
            filingRequestIssued=filing_requested,
            originalRequestIssued=filing_requested and any(item.get("sourceAttempts") for item in archives.values()),
            sourceEvidenceReady=filing_requested and reconciled and (originals_checked or results[c]["status"] == "calculated")
                and not {"discoveryOriginalsIncomplete", "discoveryEventWindowMissing"}.intersection(draft["reasonCodes"]),
        )
        if c in automatic:
            out["companies"][c]["discovery"]["automaticReview"] = automatic[c]
    for c, draft in drafts.items():
        if draft["originalDiagnostics"]:
            print(json.dumps({"stage": "originalFilingDiagnostics", "code": c,
                              "receipts": draft["originalDiagnostics"]}), flush=True)
    out["discovery"] = {k: queue[k] for k in ("status", "screenedAt", "eligible", "scanSession") if k in queue} | {
        "deferred": len((unreviewed if follow_scan else choices).keys() - selected.keys()),
        "reviewedToday": len(drafts),
        "pipeline": {"queued": len(drafts), "filingsRequested": len(candidates),
                     "statementsReconciled": sum(d["statementStatus"] == "reconciled" for d in drafts.values()),
                     "withOriginals": sum(bool(d["originalReceipts"]) for d in drafts.values()),
                     "priced": stages["priced"], "held": len(drafts) - stages["priced"],
                     "stages": dict(stages)},
        "lastAttempted": queue["lastAttempted"] | dict.fromkeys(selected, session_date)}
    out["discovery"]["candidateTracking"] = tracking.update(previous, previous_handoff, queue, docket,
                                                         out["companies"], session_date)
    try:
        watch_prices = value_watch.observation_rows(watched)
        journal_rows = {code: row for code, row in out["companies"].items()
                        if code not in watched or code in watch_prices or row["status"] != "calculated"}
        journal_rows.update({code: row for code, row in watch_prices.items() if code not in journal_rows})
        journal = first_entry.update(previous, journal_rows, roster, verified, when, datetime.now(scan.KST),
                                     archived=entry_history)
    except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
        journal = (previous or {}).get("firstEntryEvidence")
        print(json.dumps({"stage": "firstEntryEvidenceUnavailable", "session": session_date}), flush=True)
    else:
        print(json.dumps({"stage": "firstEntryEvidence", "session": session_date, "executionEnabled": False,
                          "newObservations": journal["newObservations"], "retainedCases": len(journal["cases"])}), flush=True)
    if journal is not None:
        out["firstEntryEvidence"] = journal
    if entry_comparisons is not None:
        result = entry_timing.refresh_comparison(entry_timing_saved, entry_comparisons, entry_history, journal,
                                                roster, verified, when, datetime.now(scan.KST))
        out.update(result)
        print(json.dumps({"stage": "entryTimingHealth", **result["entryTimingHealth"]}), flush=True)
    # Retain the source statement observations even when valuation is held.
    # These fields are display/research only; they never enter review.evaluate.
    for code, row in out["companies"].items():
        basis=valuation_facts.get(code)
        report=(basis or {}).get("verifiedCashNotes")
        if report:
            # Preserve raw API gaps in the archive instead of reporting inferred API matches.
            basis=basis|{period:{k:v for k,v in basis[period].items() if k not in fields}
                         for period,fields in report["supplements"].items()}
        packet = accounting_review.fact_packet(basis, session_date)
        if packet:
            row["accountingFacts"] = packet
            if report:
                row["verifiedCashNotes"]=report
        audit = (note_audits | watch_audits).get(code)
        if audit and audit.get("viewerCashProof") and not (row.get("discovery") or {}).get("automaticReview"):
            row["viewerCashProof"]=audit["viewerCashProof"]
            row["viewerCashMatched"]=(audit.get("checks") or {}).get("cash") is True
        if audit and not (row.get("discovery") or {}).get("automaticReview"):
            row["accountingAudit"] = {"receiptBasis": {period: {k: doc[k] for k in
                ("receipt", "source", "documentSha256", "cashMatch", "cashRows") if k in doc}
                for period, doc in (audit.get("receiptBasis") or {}).items()},
                "comparisonGaps": {k: v for k, v in (audit.get("comparisonGaps") or {}).items()
                    if k in ("scope", "periodEnd", "clearanceImplied", "cashRowsNeedingReview", "priorComparisonsNeedingReview")}}
    if follow_scan:
        completed = datetime.now(scan.KST)
        if not scan_followup.before_next_open(completed, target.date()):
            raise scan_followup.Skip("outsideFollowupWindow")
        return scan_followup.append(previous, out, scanned, completed, len(verified), out["filingNoteCheckpoint"],
                                    out["holdRechecks"]["queue"])
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_mutually_exclusive_group(required=True)
    commands.add_argument("--collect", action="store_true")
    commands.add_argument("--follow-market-scan", action="store_true")
    commands.add_argument("--replay", type=Path)
    p.add_argument("--as-of", help="Same-day KST archive review timestamp.")
    p.add_argument("--scheduled-created-at", type=datetime.fromisoformat,
                   help="GitHub run creation timestamp with timezone (scheduled collection only).")
    p.add_argument("--session-date", type=date.fromisoformat, help="Explicit finished KRX session for manual collection.")
    p.add_argument("--output", type=Path, default=FEED)
    p.add_argument("--first-entry-ledger", type=Path, help="Preserve first-entry evidence in a separate durable ledger")
    args = p.parse_args()
    if bool(args.as_of) != bool(args.replay):
        p.error("--as-of is required only for an archive replay")
    if args.scheduled_created_at and not args.collect:
        p.error("--scheduled-created-at requires --collect")
    if args.session_date and (not args.collect or args.scheduled_created_at):
        p.error("--session-date requires --collect and cannot be combined with --scheduled-created-at")
    if args.first_entry_ledger and (args.replay or args.first_entry_ledger.resolve() == args.output.resolve()):
        p.error("A separate first-entry ledger is supported for live collection only")
    policy = paper.read(paper.ROOT / "growth-paper-policy.json")
    registry = paper.read(paper.ROOT / "growth-paper-evidence.json")
    paper.policy_check(policy)
    try:
        current_scan = paper.read(MARKET_SCAN) if args.collect or args.follow_market_scan else None
    except (OSError, ValueError):
        current_scan = None
    try:
        previous_handoff = paper.read(HANDOFF) if args.collect or args.follow_market_scan else None
    except (OSError, ValueError):
        previous_handoff = None
    try:
        selection_audit = paper.read(SELECTION_AUDIT) if args.collect or args.follow_market_scan else None
    except (OSError, ValueError):
        selection_audit = None
    if args.follow_market_scan:
        scan_followup.check_trigger(current_scan, selection_audit)
    previous = paper.read(args.output) if args.output.is_file() else None
    ledger_day, archive, timing_archive, timing_saved = None, None, None, None
    if args.first_entry_ledger:
        try:
            persisted = paper.read(args.first_entry_ledger)
            ledger_day, archive = entry_ledger.read(persisted)
            timing_saved = persisted.get("entryTimingComparison")
            timing_archive = entry_timing.load(timing_saved, ledger_day, archive)
            if ledger_day is None and (journal := (previous or {}).get("firstEntryEvidence")):
                archive = entry_ledger.merge(archive, journal)
                ledger_day = date.fromisoformat(journal["asOf"])
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            p.error(f"Cannot validate the existing first-entry ledger: {exc}")
    try:
        result = (collect(registry, policy, market_scan=current_scan, previous=previous,
                          scheduled_at=args.scheduled_created_at, session_day=args.session_date,
                          thesis_records=paper.read(THESIS_RECORDS), previous_handoff=previous_handoff,
                          follow_scan=args.follow_market_scan, entry_history=archive,
                          entry_comparisons=timing_archive, entry_timing_saved=timing_saved, selection_audit=selection_audit)
              if args.collect or args.follow_market_scan else
                  replay(args.replay, paper.local(args.as_of), registry, policy))
    except SessionAlreadyPublished as exc:
        print(json.dumps({"status": "alreadyPublished", "asOf": str(exc), "executionEnabled": False}), flush=True)
        return
    except scan_followup.Skip as exc:
        print(json.dumps({"stage": "scanFollowup", "status": str(exc), "executionEnabled": False}), flush=True)
        if str(exc) in ("scanSessionNotProven", "noDailyReviewToSupplement", "lateScanShapeNotSupported"):
            print(f"::warning::Market follow-up not performed: {exc}. Check the daily review and scan dates.", flush=True)
        return
    if args.follow_market_scan:
        scan_followup.report_coverage(result["scanFollowup"])
    if previous:
        if previous["asOf"] > result["asOf"] or paper.local(previous["observedAt"]) > paper.local(result["observedAt"]):
            p.error("Refusing to replace a newer published valuation")
    if archive is not None and (journal := result.get("firstEntryEvidence")) and journal["asOf"] == result["asOf"]:
        try:
            day = date.fromisoformat(journal["asOf"])
            if ledger_day and ledger_day > day:
                raise ValueError("Refusing to move the ledger date backwards")
            archive = entry_ledger.merge(archive, journal)
            result["firstEntryEvidence"] = entry_ledger.preview(journal, archive)
            ledger_record = entry_ledger.serialize(archive, day)
            timing_state = result.get("entryTimingComparison")
            if not isinstance(timing_state, dict) or "pairs" not in timing_state:
                timing_state = timing_saved
            health = result.get("entryTimingHealth") or entry_timing.health(
                day.isoformat(), timing_state, reason=None if timing_state and timing_state is not timing_saved else "comparisonNotProduced")
            if timing_state is not None:
                entry_timing.load(timing_state, day, archive)
                ledger_record["entryTimingComparison"] = timing_state
            ledger_record["entryTimingHealth"] = health
            result["entryTimingHealth"] = health
            paper.write(args.first_entry_ledger, ledger_record)
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            p.error(f"Cannot preserve first-entry evidence safely: {exc}")
    if timing_state := result.get("entryTimingComparison"):
        if "pairs" in timing_state:
            result["entryTimingComparison"] = entry_timing.preview(timing_state)
    elif timing_saved is not None and result.get("entryTimingHealth", {}).get("status") == "carriedForward":
        result["entryTimingComparison"] = entry_timing.preview(timing_saved)
    paper.write(args.output, result)
    if args.follow_market_scan:
        followup = result["scanFollowup"]
        print(json.dumps({"stage": "scanFollowup", "status": "published", "asOf": followup["asOf"],
                          "scanAt": followup["scanAt"], "companies": list(followup["companies"]),
                          "verifiedCloses": followup["verifiedCloses"], "executionEnabled": False}), flush=True)
    print(json.dumps({k: result[k] for k in ("asOf", "observedAt", "collectedAt", "mode", "counts", "executionEnabled")
                      if k in result}), flush=True)


if __name__ == "__main__":
    main()
