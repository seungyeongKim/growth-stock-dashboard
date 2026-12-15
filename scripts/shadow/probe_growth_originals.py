"""Read-only OpenDART diagnostics for the published December 15 incident."""

import base64
from collections import Counter
import importlib
import json
import os
import subprocess


publisher = importlib.import_module("publish-growth-review")
INCIDENT = "1933aa4c23268d94ac27d7cf4ddf2455de9acabe"


def published(name):
    return json.loads(subprocess.check_output(["git", "show", f"{INCIDENT}:{name}"], cwd=publisher.ROOT))


def recoverable_receipts(feed, handoff):
    day = feed["asOf"]
    if day != "2026-12-15" or feed["executionEnabled"] is not False or handoff["executionEnabled"] is not False or (
            handoff["scanAt"] != feed["discovery"]["screenedAt"] or handoff["matchedReviewDates"] != [day]):
        raise ValueError("Unexpected incident evidence")
    rows, excluded = {}, {}
    for code, row in handoff["shortlisted"].items():
        if row["handoff"] != "reviewCollectionFailed":
            continue
        for receipt in feed["companies"][code]["discovery"]["missingOriginalReceipts"]:
            if not publisher.scan.RECEIPT.fullmatch(receipt):
                raise ValueError("Invalid original receipt")
            destination = rows if receipt[:8] < day.replace("-", "") else excluded
            if receipt in destination:
                raise ValueError("Unexpected duplicate incident receipt")
            destination[receipt] = {"code": code, "name": row["name"]}
    if len(rows) != 7 or len(excluded) != 1:
        raise ValueError("Unexpected incident receipt roster")
    return rows, excluded


def main():
    key = os.getenv("DART_API_KEY") or os.getenv("OPENDART_API_KEY")
    if not key:
        raise SystemExit("OpenDART credential is unavailable")
    feed = published("data/daily-valuation-review.json")
    handoff = published("research/growth-selection-handoff-latest.json")
    scan = published("data/market-growth-scan.json")
    if scan["updatedAt"] != feed["discovery"]["screenedAt"]:
        raise ValueError("Market scan does not match incident")
    scopes = {r["code"]: r["scope"] for code in publisher.paper.read(publisher.paper.ROOT / "growth-paper-policy.json")["entryTracks"]
              for r in scan["tracks"][code]["items"]}
    receipts, excluded = recoverable_receipts(feed, handoff)
    through = feed["asOf"].replace("-", "")

    def one(receipt):
        raw = publisher.filings.fetch_original(receipt, through, publisher.scan, key)
        observed = {"receipt": receipt, "source": publisher.filings.PUBLIC_DOC + receipt,
                    "attempts": raw.get("sourceAttempts", [])} | receipts[receipt]
        if "issue" in raw:
            return observed | {"result": raw["issue"]}
        try:
            body = publisher.filings.notes.unwrap(
                base64.b64decode(raw["zipBase64"], validate=True), receipt)
            text = publisher.filings.notes.text_bytes(body)
        except (OSError, ValueError, TypeError):
            return observed | {"result": "originalTextUnreadable"}
        scope = scopes[observed["code"]]
        if scope not in {"CFS", "OFS"}:
            raise ValueError("Unexpected accounting scope")
        try:
            notes = publisher.filings.notes.inspect(text, receipt, observed["source"], scope)
        except (OSError, ValueError, TypeError):
            return observed | {"result": "originalNotesParserFailed"}
        return observed | {"result": "exactOriginalReadable", "documentSha256": publisher.filings.notes.sha(body),
                           "documentBytes": len(body), "scope": scope,
                           "statementNotesLocated": notes["statementNotesLocated"],
                           "truncatedActionable": notes["truncatedActionable"], "blocksRead": notes["blocksRead"]}

    results = publisher.scan.parallel(one, sorted(receipts), workers=2)
    for row in results:
        print(json.dumps(row), flush=True)
    print(json.dumps({"stage": "readOnlyOriginalDiagnosis", "incident": INCIDENT, "executionEnabled": False,
                      "runsValuation": False, "publishesData": False, "results": dict(Counter(r["result"] for r in results)),
                      "notRequestedByCutoff": excluded}), flush=True)


if __name__ == "__main__":
    main()
