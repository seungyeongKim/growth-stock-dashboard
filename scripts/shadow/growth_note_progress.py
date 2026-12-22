"""Resume bounded filing-note extraction; checkpoints are never approvals."""

from collections import Counter
from datetime import date
import json
import re

import growth_filing_notes as notes


SCHEMA = 1
INDEX_VERSION = "dart-note-findings-v1"
RESOLUTION_VERSION = "explicit-review-v1"
# The complete actionable index is already extracted from the current original.
# Bound checkpoint work independently of the smaller display/semantic sample.
PAGE_SIZE = 256
MAX_REVIEWED_FINDINGS = 1500
KEEP_DAYS = 45
ISSUER_LIMIT = 40
RESERVE_ISSUER_LIMIT = 4
RECEIPT = re.compile(r"[0-9]{14}")
REVIEW_TOPICS = ("earnings", "scope", "dilution")
AUTO_RESOLUTIONS = {"explicitZeroReportedLine"}


def digest(items):
    return notes.sha(json.dumps(items, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def decisions(index, offset):
    return [{"id": row["id"], "category": row["category"], "block": row["block"],
             "decision": row["automaticResolution"] if row.get("automaticResolution") in AUTO_RESOLUTIONS
             else "requiresEvidence"} for row in index[:offset]]


def review_index(document, checkpoint, day):
    """Only current originals and revalidated decisions can clear the index gate."""
    index = document["actionableIndex"]
    ids = [item["id"] for item in index]
    saved = checkpoint or {}
    offset = saved.get("offset")
    compatible = (all(saved.get(k) == document[k] for k in ("receipt", "scope", "documentSha256")) and
                  saved.get("indexVersion") == INDEX_VERSION and saved.get("indexSha256") == digest(ids) and
                  saved.get("resolutionVersion") == RESOLUTION_VERSION and type(offset) is int and
                  0 <= offset <= len(ids) and saved.get("total") == len(ids) and
                  saved.get("prefixSha256") == digest(ids[:offset]) and saved.get("lastIndexedOn", "9999-12-31") <= day and
                  saved.get("decisionSha256") == digest(decisions(index, offset)) and
                  saved.get("reviewedFindings") == decisions(index, min(offset, MAX_REVIEWED_FINDINGS)))
    # The uncapped old path already reads all of its findings on each capture.
    up_to = len(ids) if not document["truncatedActionable"] else offset if compatible else 0
    recorded = decisions(index, up_to)
    topics = {}
    for topic in {item["category"] for item in index}:
        total = sum(row["category"] == topic for row in index)
        reviewed = [row for row in recorded if row["category"] == topic]
        resolved = sum(row["decision"] != "requiresEvidence" for row in reviewed)
        topics[topic] = {"total": total, "reviewed": len(reviewed), "resolved": resolved,
                         "unresolved": len(reviewed) - resolved, "unindexed": total - len(reviewed)}
    return {"indexComplete": up_to == len(ids), "reviewedCount": up_to, "totalCount": len(ids),
            "checkpointValidated": bool(compatible), "topics": topics, "decisions": recorded,
            "retainedPreviewLimited": len(ids) > MAX_REVIEWED_FINDINGS}


def retained_event(document, receipt, scope, day):
    """Use only a completed, receipt-bound event manifest already read from a verified archive."""
    if not isinstance(document, dict):
        return None
    rows, total = document.get("reviewedFindings"), document.get("total")
    if (document.get("receipt") != receipt or document.get("scope") != scope or
            document.get("indexVersion") != INDEX_VERSION or document.get("resolutionVersion") != RESOLUTION_VERSION or
            not re.fullmatch(r"[a-f0-9]{64}", document.get("documentSha256") or "") or
            type(total) is not int or not 0 <= total <= MAX_REVIEWED_FINDINGS or document.get("offset") != total or
            not isinstance(rows, list) or len(rows) != total or not isinstance(document.get("lastIndexedOn"), str) or
            document["lastIndexedOn"] > day):
        return None
    if any(not isinstance(r, dict) or not re.fullmatch(r"[a-f0-9]{64}", r.get("id") or "") or
           r.get("category") not in REVIEW_TOPICS or not isinstance(r.get("decision"), str) or
           r["decision"] not in AUTO_RESOLUTIONS | {"requiresEvidence"} or
           type(r.get("block")) is not int or r["block"] < 1
           for r in rows):
        return None
    ids = [r["id"] for r in rows]
    if (len(set(ids)) != total or document.get("prefixSha256") != digest(ids) or document.get("indexSha256") != digest(ids) or
            document.get("decisionSha256") != digest(rows)):
        return None
    return rows


def event_requests(receipts, previous, limit=2):
    docs = (previous or {}).get("documents", {})
    # New events first, then unfinished documents, then the least recently verified originals.
    return sorted(set(receipts), key=lambda r: (r in docs, docs.get(r, {}).get("offset") == docs.get(r, {}).get("total"),
                                               docs.get(r, {}).get("lastReadOn") or docs.get(r, {}).get("lastIndexedOn") or "", r))[:limit]


def advance(document, previous, day):
    index = document["actionableIndex"]
    ids = [row["id"] for row in index]
    identity = {k: document[k] for k in ("receipt", "scope", "documentSha256")}
    identity.update(indexVersion=INDEX_VERSION, indexSha256=digest(ids))
    previous = previous or {}
    offset = previous.get("offset")
    reusable = (all(previous.get(k) == value for k, value in identity.items()) and
                type(offset) is int and 0 <= offset <= len(ids) and previous.get("prefixSha256") == digest(ids[:offset]) and
                isinstance(previous.get("lastIndexedOn"), str) and previous["lastIndexedOn"] <= day)
    offset = offset if reusable else 0
    already_today = reusable and previous["lastIndexedOn"] == day
    end = offset if already_today else min(offset + PAGE_SIZE, len(ids))
    batch = index[offset:end]
    indexed = Counter(row["category"] for row in index[:end])
    resolved = Counter(row["category"] for row in index[:end] if row.get("automaticResolution") in AUTO_RESOLUTIONS)
    first_indexed, first_unresolved = {}, {}
    for row in index[:end]:
        first_indexed.setdefault(row["category"], row["block"])
        if row.get("automaticResolution") not in AUTO_RESOLUTIONS:
            first_unresolved.setdefault(row["category"], row["block"])
    pending, first_pending = Counter(), {}
    for position, row in enumerate(index[end:], end + 1):
        topic = row["category"]
        pending[topic] += 1
        first_pending.setdefault(topic, position)
    topics = {topic: {"indexed": indexed[topic], "remaining": pending[topic],
                      "resolved": resolved[topic], "interpretationPending": indexed[topic] - resolved[topic],
                      "firstIndexedBlock": first_indexed.get(topic),
                      "firstUnresolvedBlock": first_unresolved.get(topic),
                      "nextIndexPosition": first_pending.get(topic)} for topic in REVIEW_TOPICS}
    reviewed = decisions(index, end)
    state = identity | {"offset": end, "prefixSha256": digest(ids[:end]), "total": len(ids),
                        "lastIndexedOn": day if batch or not reusable else previous["lastIndexedOn"],
                        "lastReadOn": day,
                        "resolutionVersion": RESOLUTION_VERSION, "decisionSha256": digest(reviewed),
                        "reviewedFindings": reviewed[:MAX_REVIEWED_FINDINGS]}
    if reusable and previous.get("lastReservedOn") == day:
        state["lastReservedOn"] = day
    summary = {"status": "awaitingSemanticReview" if end == len(ids) else "extractionPending",
               "source": document["source"], "scope": document["scope"], "documentSha256": identity["documentSha256"],
               "indexSha256": identity["indexSha256"], "totalActionable": len(ids), "indexedBefore": offset,
               "indexedNow": len(batch), "remainingUnindexed": len(ids) - end,
               "statementNotesLocated": document["statementNotesLocated"], "priorCheckpointReused": reusable,
               "resetCheckpoint": bool(previous) and not reusable, "sameSessionReuse": already_today,
               "page": batch, "topicIndex": topics, "requiresSemanticReview": any(
                   row["decision"] == "requiresEvidence" for row in reviewed) or end != len(ids), "clearedForValuation": False}
    return state, summary


def read_archives(docs, scope, day, *, inspect=notes.inspect_item):
    values = {}
    for receipt in sorted(docs):
        if not RECEIPT.fullmatch(receipt) or receipt[:8] >= day.replace("-", ""):
            continue
        try:
            values[receipt] = inspect(docs, receipt, scope, include_actionable_index=True)
        except (OSError, TypeError, ValueError):
            values[receipt] = None
    return values


def update(raw, facts, previous, day):
    """A missing capture never advances a checkpoint or claims that material is resolved."""
    if not raw or not facts or not facts.get("ttm") or facts.get("scope") not in {"CFS", "OFS"}:
        return previous, None
    scope = facts["scope"]
    regular_receipts = {facts.get(key) for key in ("annualReceipt", "recentReceipt", "priorPeriodReceipt")}
    captured = raw.get("originalDocuments") or {}
    originals = {r: captured.get(r, {}) for r in regular_receipts
                 if isinstance(r, str) and RECEIPT.fullmatch(r)}
    events = raw.get("materialEventDocuments") or {}
    documents = read_archives(originals | events, scope, day)
    if not documents:
        return previous, None
    old = (previous or {}).get("documents", {})
    # An older receipt must not carry its progress over to a new or corrected receipt.
    current, summary = {}, {}
    for receipt, doc in documents.items():
        if doc is None:
            prior = old.get(receipt, {})
            if prior.get("scope") == scope:
                current[receipt] = prior
            summary[receipt] = {"status": "sourceUnavailable", "indexedNow": 0, "remainingUnindexed": None,
                                "source": notes.PUBLIC + receipt, "requiresSemanticReview": True,
                                "clearedForValuation": False}
        else:
            current[receipt], summary[receipt] = advance(doc, old.get(receipt), day)
    for event in (facts.get("eventFlags") or []):
        receipt = event.get("receipt")
        if (isinstance(receipt, str) and RECEIPT.fullmatch(receipt) and receipt[:8] < day.replace("-", "") and
                receipt not in current and old.get(receipt, {}).get("scope") == scope):
            current[receipt] = old[receipt]
    return {"lastSeenOn": day, "documents": current}, summary


def load(previous):
    ledger = (previous or {}).get("filingNoteCheckpoint") or {}
    if ((previous or {}).get("executionEnabled") is not False or ledger.get("schema") != SCHEMA or
            ledger.get("executionEnabled") is not False or not isinstance(ledger.get("issuers"), dict)):
        return {}
    return ledger["issuers"].copy()


def seal(issuers, day):
    """Keep unfinished work even outside the completed-checkpoint cache budget."""
    today = date.fromisoformat(day)
    pending = {code for code, _, _ in unfinished(issuers)
               if date.fromisoformat(issuers[code]["lastSeenOn"]) <= today}
    recent = {code: row for code, row in issuers.items()
              if code not in pending and 0 <= (today - date.fromisoformat(row["lastSeenOn"])).days <= KEEP_DAYS}
    order = sorted(recent, key=lambda code: (-date.fromisoformat(recent[code]["lastSeenOn"]).toordinal(), code))
    retained = sorted(pending) + order[:max(0, ISSUER_LIMIT - len(pending))]
    return {"schema": SCHEMA, "executionEnabled": False, "issuers": {code: issuers[code] for code in retained}}


def unfinished(issuers):
    for code, issuer in sorted(issuers.items()):
        if not isinstance(issuer, dict) or not isinstance(issuer.get("documents"), dict):
            continue
        for receipt, document in sorted(issuer.get("documents", {}).items()):
            if not RECEIPT.fullmatch(receipt) or not isinstance(document, dict):
                continue
            offset, total = document.get("offset"), document.get("total")
            if type(offset) is int and type(total) is int and 0 <= offset < total:
                yield code, receipt, document


def reserve_issuers(previous, roster, active, day):
    """Select a bounded set for filing identity checks only, separate from price review."""
    old = load(previous)
    today = date.fromisoformat(day)
    eligible = []
    for code, receipt, document in unfinished(old):
        if code not in roster or code in active:
            continue
        try:
            seen = date.fromisoformat(old[code]["lastSeenOn"])
            last = max(date.fromisoformat(document.get("lastReservedOn") or document["lastIndexedOn"]),
                       date.fromisoformat(old[code].get("lastIdentityCheckedOn") or old[code]["lastSeenOn"]))
        except (KeyError, TypeError, ValueError):
            continue
        if seen <= today and last < today and receipt[:8] < day.replace("-", ""):
            eligible.append((last, code))
    return list(dict.fromkeys(code for _, code in sorted(eligible)))[:RESERVE_ISSUER_LIMIT]


def continuation_state(old, report, saved, *, attempted, day):
    if report is None:
        if not saved and not attempted:
            return "checkpointNotRetained"
        return "receiptNotInCurrentCapture" if attempted else "notSelectedThisRun"
    if report.get("status") == "sourceUnavailable":
        return "originalUnavailable"
    if any(old.get(k) != report.get(k) for k in ("documentSha256", "scope")):
        return "documentOrScopeChanged"
    if old.get("indexSha256") != report.get("indexSha256") or (saved and old.get("indexVersion") != saved.get("indexVersion")):
        return "indexChanged"
    if not saved:
        return "checkpointNotRetained"
    count = report.get("indexedNow")
    if (report.get("priorCheckpointReused") is not True or report.get("indexedBefore") != old["offset"] or
            type(count) is not int or not 0 <= count <= min(PAGE_SIZE, old["total"] - old["offset"]) or
            any(saved.get(k) != old.get(k) for k in ("documentSha256", "scope", "indexSha256", "total")) or
            saved.get("offset") != old["offset"] + count or
            report.get("remainingUnindexed") != old["total"] - old["offset"] - count):
        return "continuityMismatch"
    if count > 0 and saved.get("lastIndexedOn") == day:
        return "resumed"
    if count == 0 and report.get("sameSessionReuse") is True and old.get("lastIndexedOn") == day:
        return "alreadyIndexedThisSession"
    return "continuityMismatch"


def resume_reserved(previous, rows, updates, ledger, day, fetch_original, *, captures=None):
    """Spend at most one extra original check; never promote evidence or change a valuation."""
    old = load(previous)
    parked = list(unfinished(old))
    if not parked:
        return {"state": "noUnfinishedDocuments"}
    if any(doc.get("lastReservedOn") == day for issuer in ledger.values()
           for doc in issuer.get("documents", {}).values()):
        return {"state": "reservedAlreadyAttemptedThisSession"}
    eligible = []
    normal_resumed = False
    today = date.fromisoformat(day)
    for code, receipt, document in parked:
        report = updates.get(code, {}).get(receipt)
        saved = ledger.get(code, {}).get("documents", {}).get(receipt)
        if continuation_state(document, report, saved, attempted=False, day=day) == "resumed":
            normal_resumed = True
        row = rows.get(code, {})
        metrics = row.get("metrics") or {}
        try:
            seen = date.fromisoformat(old[code]["lastSeenOn"])
            last = date.fromisoformat(document.get("lastReservedOn") or document["lastIndexedOn"])
        except (KeyError, TypeError, ValueError):
            continue
        if (report is None and row.get("dartCorpCode") and seen <= today and last < today and
                document.get("scope") in {"CFS", "OFS"} and metrics.get("scope") == document["scope"] and
                receipt in (metrics.get("annualReceipt"), metrics.get("recentReceipt"), metrics.get("priorPeriodReceipt"))
                and receipt[:8] < day.replace("-", "")):
            eligible.append((last, code, receipt, document))
    if not eligible:
        return {"state": "normalQueueResumed" if normal_resumed else "noEligibleCurrentReceipt"}
    _, code, receipt, prior = min(eligible, key=lambda entry: entry[:3])
    result = {"code": code, "receipt": receipt, "previousOffset": prior["offset"],
              "previousRemaining": prior["total"] - prior["offset"], "clearedForValuation": False}
    try:
        item = ((captures or {}).get(code, {}).get("originalDocuments") or {}).get(receipt)
        if item is None:
            item = fetch_original(receipt)
        doc = notes.inspect_item({receipt: item}, receipt, prior["scope"], include_actionable_index=True)
        proposed, report = advance(doc, prior, day)
        state = continuation_state(prior, report, proposed, attempted=True, day=day)
    except (OSError, RuntimeError, KeyError, TypeError, ValueError):
        report = {"status": "sourceUnavailable", "source": notes.PUBLIC + receipt,
                  "requiresSemanticReview": True, "clearedForValuation": False}
        state = "originalUnavailable"
    issuer = ledger.get(code) or old[code]
    current = issuer["documents"].copy()
    if state == "resumed":
        current[receipt] = proposed | {"lastReservedOn": day}
        issuer = issuer | {"lastSeenOn": day}
    else:
        current[receipt] = (current.get(receipt) or prior) | {"lastReservedOn": day}
        # A changed identity is reported as such; its first page is not published as a continuation.
        report.pop("page", None)
        report.pop("topicIndex", None)
        report.update(indexedNow=0, remainingUnindexed=result["previousRemaining"], reservedCheckState=state)
    ledger[code] = issuer | {"documents": current}
    updates.setdefault(code, {})[receipt] = report
    return result | {"state": state, "indexedNow": report["indexedNow"], "remainingUnindexed": report["remainingUnindexed"],
                     "priorCheckpointReused": state == "resumed", "indexedBefore": report.get("indexedBefore")} | (
                         {"topicIndex": report["topicIndex"]} if state == "resumed" else {})


def review_work(progress, audit):
    """Report extraction and evidence adjudication separately; neither one implies the other."""
    progress, audit = progress or {}, audit or {}
    basis = audit.get("receiptBasis") or {}
    roles = {doc.get("receipt"): period for period, doc in basis.items()}
    sources = {}
    for receipt, report in progress.items():
        if report.get("status") == "sourceUnavailable" or report.get("reservedCheckState"):
            sources[receipt] = report.get("reservedCheckState") or "sourceUnavailable"
        elif not report.get("statementNotesLocated"):
            sources[receipt] = "statementNotesNotLocated"
    for receipt, doc in ((d.get("receipt"), d) for d in basis.values()):
        if isinstance(receipt, str) and RECEIPT.fullmatch(receipt) and doc.get("issue"):
            sources.setdefault(receipt, doc["issue"])
    checks = audit.get("checks") or {}
    topics = {}
    for topic in REVIEW_TOPICS:
        docs = []
        for receipt, report in progress.items():
            index = report.get("topicIndex", {}).get(topic)
            if not index or not (index["indexed"] or index["remaining"]):
                continue
            docs.append({"receipt": receipt, "period": roles.get(receipt),
                         "documentSha256": report["documentSha256"], **index})
        first = next((doc for doc in docs if doc["nextIndexPosition"] is not None), None)
        checked = checks.get(topic) is True
        pending_count = sum(d.get("interpretationPending", d["indexed"]) for d in docs)
        state = ("reconciled" if checked else "indexPending" if first else
                 "interpretationPending" if pending_count else "basisUnverified" if topic in checks or docs else "notReviewed")
        topics[topic] = {"state": state, "indexed": sum(d["indexed"] for d in docs),
                         "remaining": sum(d["remaining"] for d in docs), "documents": docs,
                         "resolved": sum(d.get("resolved", 0) for d in docs),
                         "interpretationPending": pending_count}
        if first:
            topics[topic]["nextIndex"] = {"receipt": first["receipt"], "position": first["nextIndexPosition"]}
        elif state == "interpretationPending":
            doc = next((doc for doc in docs if doc.get("firstUnresolvedBlock", doc["firstIndexedBlock"]) is not None), None)
            if doc:
                topics[topic]["nextComparison"] = {"receipt": doc["receipt"],
                                                   "block": doc.get("firstUnresolvedBlock", doc["firstIndexedBlock"])}
    if not (progress or basis):
        return None
    return {"schema": 1, "usedForValuation": False, "topics": topics,
            "sourceGaps": [{"receipt": receipt, "state": state} for receipt, state in sources.items()]}


def continuity(previous, updates, checkpoint, attempted, day):
    """Report what happened to previously unfinished notes without rescheduling or reading any filing."""
    states, examples = Counter(), []
    candidate_issuers = checkpoint["issuers"]
    old_pending = {(code, receipt): doc for code, receipt, doc in unfinished(load(previous))}
    resumed_items, completed_documents = 0, 0
    for (code, receipt), old in old_pending.items():
        report = updates.get(code, {}).get(receipt)
        saved = candidate_issuers.get(code, {}).get("documents", {}).get(receipt)
        state = continuation_state(old, report, saved, attempted=code in attempted, day=day)
        states[state] += 1
        if state == "resumed":
            resumed_items += report["indexedNow"]
            completed_documents += report["remainingUnindexed"] == 0
        if state not in {"resumed", "notSelectedThisRun", "alreadyIndexedThisSession"} and len(examples) < 8:
            examples.append({"code": code, "receipt": receipt, "state": state, "previousOffset": old["offset"]})
    pending = list(unfinished(candidate_issuers))
    open_documents = [doc for _, _, doc in pending]
    new_pending = [doc for code, receipt, doc in pending
                   if any((old_pending.get((code, receipt)) or {}).get(k) != doc.get(k)
                          for k in ("documentSha256", "scope", "indexVersion", "indexSha256", "total"))]
    today = date.fromisoformat(day)
    return {"asOf": day, "executionEnabled": False, "previouslyOpenDocuments": states.total(),
            "states": dict(states), "examples": examples,
            "indexedItemsThisRun": sum(doc["indexedNow"] for docs in updates.values() for doc in docs.values()),
            "remainingDocuments": len(open_documents),
            "remainingIssuers": len({code for code, _, _ in pending}),
            "olderThanRetentionWindowDocuments": sum(
                (today - date.fromisoformat(doc["lastIndexedOn"])).days > KEEP_DAYS for doc in open_documents),
            "queueFlow": {"previousRemainingItems": sum(doc["total"] - doc["offset"] for doc in old_pending.values()),
                          "resumedItems": resumed_items, "indexCompletedDocuments": completed_documents,
                          "newOrChangedPendingDocuments": len(new_pending),
                          "newOrChangedPendingItems": sum(doc["total"] - doc["offset"] for doc in new_pending)},
            "remainingItems": sum(doc["total"] - doc["offset"] for doc in open_documents)}
