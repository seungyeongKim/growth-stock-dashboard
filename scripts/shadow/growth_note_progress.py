"""Resume bounded filing-note extraction; checkpoints are never approvals."""

from collections import Counter
from datetime import date
import json
import re

import growth_filing_notes as notes


SCHEMA = 1
INDEX_VERSION = "dart-note-findings-v1"
PAGE_SIZE = 24
KEEP_DAYS = 45
ISSUER_LIMIT = 40
RECEIPT = re.compile(r"[0-9]{14}")


def digest(items):
    return notes.sha(json.dumps(items, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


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
    state = identity | {"offset": end, "prefixSha256": digest(ids[:end]), "total": len(ids),
                        "lastIndexedOn": day if batch or not reusable else previous["lastIndexedOn"]}
    summary = {"status": "awaitingSemanticReview" if end == len(ids) else "extractionPending",
               "source": document["source"], "scope": document["scope"], "documentSha256": identity["documentSha256"],
               "indexSha256": identity["indexSha256"], "totalActionable": len(ids), "indexedBefore": offset,
               "indexedNow": len(batch), "remainingUnindexed": len(ids) - end,
               "statementNotesLocated": document["statementNotesLocated"], "priorCheckpointReused": reusable,
               "resetCheckpoint": bool(previous) and not reusable, "sameSessionReuse": already_today,
               "page": batch, "requiresSemanticReview": True, "clearedForValuation": False}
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
    return {"lastSeenOn": day, "documents": current}, summary


def load(previous):
    ledger = (previous or {}).get("filingNoteCheckpoint") or {}
    if ((previous or {}).get("executionEnabled") is not False or ledger.get("schema") != SCHEMA or
            ledger.get("executionEnabled") is not False or not isinstance(ledger.get("issuers"), dict)):
        return {}
    return ledger["issuers"].copy()


def seal(issuers, day):
    today = date.fromisoformat(day)
    recent = {code: row for code, row in issuers.items()
              if 0 <= (today - date.fromisoformat(row["lastSeenOn"])).days <= KEEP_DAYS}
    order = sorted(recent, key=lambda code: (-date.fromisoformat(recent[code]["lastSeenOn"]).toordinal(), code))
    return {"schema": SCHEMA, "executionEnabled": False, "issuers": {code: recent[code] for code in order[:ISSUER_LIMIT]}}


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


def continuation_state(old, report, saved, *, attempted, day):
    if report is None:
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
    eligible = []
    today = date.fromisoformat(day)
    for code, receipt, document in parked:
        report = updates.get(code, {}).get(receipt)
        saved = ledger.get(code, {}).get("documents", {}).get(receipt)
        if continuation_state(document, report, saved, attempted=False, day=day) == "resumed":
            return {"state": "normalQueueResumed"}
        row = rows.get(code, {})
        metrics = row.get("metrics") or {}
        try:
            seen = date.fromisoformat(old[code]["lastSeenOn"])
            last = date.fromisoformat(document.get("lastReservedOn") or document["lastIndexedOn"])
        except (KeyError, TypeError, ValueError):
            continue
        if (report is None and row.get("dartCorpCode") and 0 <= (today - seen).days <= KEEP_DAYS and last < today and
                document.get("scope") in {"CFS", "OFS"} and metrics.get("scope") == document["scope"] and
                receipt in (metrics.get("annualReceipt"), metrics.get("recentReceipt")) and receipt[:8] < day.replace("-", "")):
            eligible.append((last, code, receipt, document))
    if not eligible:
        return {"state": "noEligibleCurrentReceipt"}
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
        current[receipt] = proposed
        issuer = issuer | {"lastSeenOn": day}
    else:
        current[receipt] = (current.get(receipt) or prior) | {"lastReservedOn": day}
        # A changed identity is reported as such; its first page is not published as a continuation.
        report.pop("page", None)
        report.update(indexedNow=0, remainingUnindexed=result["previousRemaining"], reservedCheckState=state)
    ledger[code] = issuer | {"documents": current}
    updates.setdefault(code, {})[receipt] = report
    return result | {"state": state, "indexedNow": report["indexedNow"], "remainingUnindexed": report["remainingUnindexed"],
                     "priorCheckpointReused": state == "resumed", "indexedBefore": report.get("indexedBefore")}


def continuity(previous, updates, checkpoint, attempted, day):
    """Report what happened to previously unfinished notes without rescheduling or reading any filing."""
    states, examples = Counter(), []
    candidate_issuers = checkpoint["issuers"]
    for code, receipt, old in unfinished(load(previous)):
        report = updates.get(code, {}).get(receipt)
        saved = candidate_issuers.get(code, {}).get("documents", {}).get(receipt)
        state = continuation_state(old, report, saved, attempted=code in attempted, day=day)
        states[state] += 1
        if state not in {"resumed", "notSelectedThisRun", "alreadyIndexedThisSession"} and len(examples) < 8:
            examples.append({"code": code, "receipt": receipt, "state": state, "previousOffset": old["offset"]})
    open_documents = [doc for _, _, doc in unfinished(candidate_issuers)]
    return {"asOf": day, "executionEnabled": False, "previouslyOpenDocuments": states.total(),
            "states": dict(states), "examples": examples,
            "indexedItemsThisRun": sum(doc["indexedNow"] for docs in updates.values() for doc in docs.values()),
            "remainingDocuments": len(open_documents),
            "remainingItems": sum(doc["total"] - doc["offset"] for doc in open_documents)}
