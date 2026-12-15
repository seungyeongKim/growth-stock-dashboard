"""Read-only OpenDART diagnostics for the published December 15 incident."""

import argparse
import base64
from collections import Counter
import importlib
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import growth_note_progress as progress

publisher = importlib.import_module("publish-growth-review")
INCIDENT = "1933aa4c23268d94ac27d7cf4ddf2455de9acabe"


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def native_fetch(url, params, *, attempts, timeout):
    allowed = {f"{base}/document.xml" for base in (publisher.scan.DART, publisher.scan.DART_ENGLISH)}
    if url not in allowed or attempts != 1:
        raise ValueError("Unexpected native diagnostic request")
    try:
        request = Request(f"{url}?{urlencode(params)}", headers={"User-Agent": "growth-stock-dashboard/1.0"})
        with build_opener(NoRedirects()).open(request, timeout=timeout) as response:
            return response.read(publisher.filings.notes.MAX_ZIP + 1)
    except HTTPError as error:
        raise RuntimeError(f"{urlsplit(url).path}: HTTP {error.code}") from None
    except OSError:
        raise OSError("OpenDART native diagnostic transport failed") from None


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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume-pass", type=int, choices=(1, 2))
    parser.add_argument("--checkpoint", type=Path)
    args = parser.parse_args()
    if bool(args.resume_pass) != bool(args.checkpoint):
        parser.error("resume proof needs both arguments")
    checkpoint = {}
    if args.resume_pass:
        path = args.checkpoint.resolve()
        if path.is_relative_to(publisher.ROOT.resolve()):
            parser.error("proof checkpoint must not overwrite project files")
        if args.resume_pass == 2:
            checkpoint = json.loads(path.read_bytes())
            if checkpoint.get("incident") != INCIDENT or checkpoint.get("pass") != 1:
                raise ValueError("First pass is missing or from a different incident")
        elif path.exists():
            parser.error("first pass requires an unused checkpoint path")
    key = os.getenv("DART_API_KEY") or os.getenv("OPENDART_API_KEY")
    if not key and args.resume_pass != 2:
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
    if args.resume_pass == 2 and set(checkpoint["items"]) != set(receipts):
        raise ValueError("First pass did not cover the original incident roster")
    states = {}
    selected_client = "recordedArchive" if args.resume_pass == 2 else "scheduledClient"
    transport = publisher.scan
    preflight = {}
    if args.resume_pass == 1:
        receipt = min(receipts)
        fetched = publisher.filings.fetch_original(receipt, through, transport, key)
        preflight["scheduledClient"] = fetched.get("sourceAttempts", [])
        if fetched.get("issue") == "originalDocumentTransportFailed" and all(
                a.get("issue") == "originalDocumentTransportFailed" for a in preflight["scheduledClient"]):
            transport = SimpleNamespace(DART=publisher.scan.DART, DART_ENGLISH=publisher.scan.DART_ENGLISH,
                                        fetch=native_fetch)
            fetched = publisher.filings.fetch_original(receipt, through, transport, key)
            selected_client = "nativeDiagnosticClient"
            preflight[selected_client] = fetched.get("sourceAttempts", [])
        print(json.dumps({"stage": "originalTransportPreflight", "receipt": receipt, "attemptsByClient": preflight,
                          "client": selected_client, "result": fetched.get("issue", "verifiedArchive")}), flush=True)
        if "issue" in fetched:
            raise SystemExit("Cannot fetch one verified original; remaining requests were not made")

    def one(receipt):
        prior = checkpoint.get("items", {}).get(receipt, {})
        if args.resume_pass == 2:
            raw = prior["archive"]
        elif args.resume_pass == 1 and receipt == min(receipts):
            raw = fetched
        else:
            raw = publisher.filings.fetch_original(receipt, through, transport, key)
        observed = {"receipt": receipt, "source": publisher.filings.PUBLIC_DOC + receipt,
                    "attempts": [] if args.resume_pass == 2 else raw.get("sourceAttempts", []),
                    "transportClient": selected_client,
                    "archiveFromFirstPass": args.resume_pass == 2} | receipts[receipt]
        if "issue" in raw:
            return observed | {"result": raw["issue"]}
        try:
            zipped = base64.b64decode(raw["zipBase64"], validate=True)
            if publisher.filings.notes.sha(zipped) != raw["archiveSha256"]:
                raise ValueError("Original archive hash mismatch")
            body = publisher.filings.notes.unwrap(zipped, receipt)
            text = publisher.filings.notes.text_bytes(body)
        except (OSError, ValueError, TypeError):
            return observed | {"result": "originalTextUnreadable"}
        scope = scopes[observed["code"]]
        if scope not in {"CFS", "OFS"}:
            raise ValueError("Unexpected accounting scope")
        try:
            notes = publisher.filings.notes.inspect(text, receipt, observed["source"], scope,
                                                    include_actionable_index=bool(args.resume_pass))
        except (OSError, ValueError, TypeError):
            return observed | {"result": "originalNotesParserFailed"}
        if args.resume_pass:
            day = "2026-12-15" if args.resume_pass == 1 else "2026-12-16"
            identity = notes | {"documentSha256": publisher.filings.notes.sha(body)}
            state, page = progress.advance(identity, prior.get("state"), day)
            ids = {item["id"] for item in page.pop("page")}
            if args.resume_pass == 2 and (not page["priorCheckpointReused"] or set(prior["pageIds"]) & ids or
                                          (page["indexedBefore"] < page["totalActionable"] and not page["indexedNow"])):
                raise ValueError("Second pass did not continue the verified first pass")
            if not page["requiresSemanticReview"] or page["clearedForValuation"]:
                raise ValueError("Extraction must not authorize a valuation")
            states[receipt] = {"state": state, "pageIds": sorted(ids), "archive": raw}
            observed["resumptionProof"] = page
        return observed | {"result": "exactOriginalReadable", "documentSha256": publisher.filings.notes.sha(body),
                           "documentBytes": len(body), "scope": scope,
                           "statementNotesLocated": notes["statementNotesLocated"],
                           "truncatedActionable": notes["truncatedActionable"], "blocksRead": notes["blocksRead"]}

    results = publisher.scan.parallel(one, sorted(receipts), workers=2)
    for row in results:
        print(json.dumps(row), flush=True)
    if args.resume_pass:
        if set(states) != set(receipts):
            raise ValueError("Cannot claim two-pass proof with unreadable originals")
        if args.resume_pass == 1:
            with path.open("x", encoding="utf-8") as file:
                json.dump({"incident": INCIDENT, "pass": 1, "items": states, "originClient": selected_client}, file)
        pages = [row["resumptionProof"] for row in results]
        print(json.dumps({"stage": "realReceiptResumptionProof", "simulatedPass": args.resume_pass,
                          "receipts": len(pages), "indexedThisPass": sum(x["indexedNow"] for x in pages),
                          "receiptsWithNewItems": sum(x["indexedNow"] > 0 for x in pages),
                          "remainingUnindexed": sum(x["remainingUnindexed"] for x in pages),
                          "checkpointReused": sum(x["priorCheckpointReused"] for x in pages),
                          "originClient": checkpoint.get("originClient", selected_client),
                          "clearedForValuation": 0, "executionEnabled": False}), flush=True)
    print(json.dumps({"stage": "readOnlyOriginalDiagnosis", "incident": INCIDENT, "executionEnabled": False,
                      "runsValuation": False, "publishesData": False, "results": dict(Counter(r["result"] for r in results)),
                      "notRequestedByCutoff": excluded}), flush=True)


if __name__ == "__main__":
    main()
