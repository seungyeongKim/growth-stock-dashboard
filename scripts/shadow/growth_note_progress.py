"""Resume bounded filing-note extraction; checkpoints are never approvals."""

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
