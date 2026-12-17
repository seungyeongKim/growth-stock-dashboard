"""Track candidate handoff without changing ranking, review slots, or approval."""

from collections import Counter
from datetime import date
import re

from growth_scan_followup import last_discovery


CODE = re.compile(r"[0-9A-Z]{6}")
KEEP_INACTIVE_DAYS = 180
OUTCOMES = {"reviewCollectionFailed", "reviewEvidencePending", "currentScreenUnconfirmed", "priceAboveReviewCeiling",
            "withinReviewCeiling", "calculatedNoPriceComparison"}
MILESTONES = ("Assignment", "FilingRequest", "OriginalRequest", "SourcesReady", "Valuation")


def outcome(row):
    if row["status"] == "calculated":
        reasons = row["reasonCodes"]
        return ("priceAboveReviewCeiling" if "regularPriceAboveCeiling" in reasons else
                "withinReviewCeiling" if "regularPriceWithinCeiling" in reasons else "calculatedNoPriceComparison")
    if row["discovery"].get("stage") == "screenUnconfirmed":
        return "currentScreenUnconfirmed"
    if (row.get("holdDiagnostics") or {}).get("collectionFailure"):
        return "reviewCollectionFailed"
    return "reviewEvidencePending"


def note_assignment(record, review, day):
    info = review["discovery"]
    # Old feeds can prove earlier requests with captured evidence, not with assignment alone.
    unknown = False if info.get("stage") == "screenUnconfirmed" else None
    original = info.get("originalRequestIssued", True if info.get("originalReceipts") else unknown)
    filing = info.get("filingRequestIssued", True if original is True or info.get("statementStatus") == "reconciled" else unknown)
    original = original if filing is True else filing
    ready = info.get("sourceEvidenceReady") if original is True else original
    milestones = {"Assignment": True, "FilingRequest": filing, "OriginalRequest": original,
                  "SourcesReady": ready, "Valuation": review["status"] == "calculated"}
    for label, happened in milestones.items():
        if happened:
            record["first" + label] = record.get("first" + label) or day
            record["last" + label] = day
    record["lastOutcome"] = outcome(review)
    record["lastAssignmentProgress"] = {"filingRequestIssued": milestones["FilingRequest"],
                                         "originalRequestIssued": milestones["OriginalRequest"],
                                         "sourceEvidenceReady": milestones["SourcesReady"]}


def bootstrap(handoff, previous):
    """Seed the first run from the already published report and its exact matching review."""
    if not isinstance(handoff, dict) or not isinstance(previous, dict):
        return {}
    day = previous["asOf"]
    baseline = handoff.get("scanAt") or ""
    if (handoff.get("executionEnabled") is not False or previous.get("executionEnabled") is not False or
            previous.get("mode") != "dailyCollection" or handoff.get("matchedReviewDates") != [day] or
            not baseline or previous.get("discovery", {}).get("screenedAt") != baseline):
        return {}
    scan_day = date.fromisoformat(baseline[:10]).isoformat()
    records = {}
    for code, row in handoff["shortlisted"].items():
        if not CODE.fullmatch(code) or row["handoff"] not in OUTCOMES | {"handoffNotObserved"}:
            continue
        src = previous["companies"].get(code)
        if src is not None and not src.get("discovery"):
            continue
        records[code] = {k: row[k] for k in ("name", "track", "rank")} | {
            "firstSeen": scan_day, "lastSeen": scan_day, "lastOutcome": None}
        if src:
            note_assignment(records[code], src, day)
    return records


def update(previous, seed, queue, docket, reviews, session):
    previous = previous or {}
    tracking = last_discovery(previous).get("candidateTracking", {})
    last = tracking.get("records") if tracking.get("schema") == 2 else None
    active = queue["status"] == "ready"
    choices = queue["available"] if active else {}
    observed = (queue.get("scanSession") or queue["screenedAt"][:10]) if active else None
    records = {code: row.copy() for code, row in (last if isinstance(last, dict) else bootstrap(seed, previous)).items()
               if code not in docket and CODE.fullmatch(code)}
    for code, source in choices.items():
        row = records.setdefault(code, {"firstSeen": observed, "lastOutcome": None})
        row.update({k: source[k] for k in ("name", "track", "rank")}, lastSeen=observed)
    for code, review in reviews.items():
        if code not in records or not review.get("discovery"):
            continue
        note_assignment(records[code], review, session)
    day = date.fromisoformat(session)
    ranks = {code: index for index, code in enumerate(choices, 1)}
    for code, row in sorted(records.items()):
        age = (day - date.fromisoformat(row["lastSeen"])).days
        if code not in choices and age > KEEP_INACTIVE_DAYS:
            del records[code]
            continue
        for label in MILESTONES:
            row.setdefault("first" + label, None)
            row.setdefault("last" + label, None)
        row["scanOrder"] = ranks.get(code)
        row["waitingForFirstOriginalRequestDays"] = (day - date.fromisoformat(row["firstSeen"])).days if not row["firstOriginalRequest"] else None
        if not active:
            row["stage"] = "currentShortlistUnknown"
        elif code not in choices:
            row["stage"] = ("outsideShortlistValued" if row["firstValuation"] else
                            "outsideShortlistOriginalsRequested" if row["firstOriginalRequest"] else "outsideShortlistUnreviewed")
        else:
            row["stage"] = row["lastOutcome"] or "awaitingFirstReview"
    today = {label[0].lower() + label[1:]: sum(r["last" + label] == session for r in records.values()) for label in MILESTONES}
    return {"schema": 2, "asOf": session, "screenedAt": queue.get("screenedAt"), "executionEnabled": False,
            "observedStagesToday": today, "unconfirmedOriginalRequestsToday": sum(r["lastAssignment"] == session and
                r["lastAssignmentProgress"]["originalRequestIssued"] is None for r in records.values()),
            "inactiveRetentionCalendarDays": KEEP_INACTIVE_DAYS,
            "counts": dict(Counter(r["stage"] for r in records.values())), "records": records}
