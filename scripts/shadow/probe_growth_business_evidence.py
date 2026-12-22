"""Reopen six existing operating-review originals for a read-only business-evidence check."""

import argparse
import base64
from datetime import datetime
import importlib
import json
import os
from pathlib import Path
import subprocess

import growth_business_evidence as business


BASELINE = "4bd2c7f"
RECEIPTS = {"000660": "20261116001715", "005690": "20261112000058", "053610": "20261113000134",
            "071970": "20261116001343", "128940": "20261113001605", "252990": "20261113000516"}
PRIOR_RECEIPTS = {"005690": "20251113000199", "252990": "20251114000749"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path)
    parser.add_argument("--prior-only", action="store_true")
    args = parser.parse_args()
    if args.archive_dir:
        args.archive_dir.mkdir(parents=True, exist_ok=True)
    publisher = importlib.import_module("publish-growth-review")
    key = os.environ.get("DART_API_KEY") or os.environ.get("OPENDART_API_KEY")
    if not key:
        raise ValueError("OpenDART credential not configured")
    baseline = json.loads(subprocess.check_output(["git", "show", f"{BASELINE}:data/daily-valuation-review.json"], cwd=publisher.ROOT))
    day = datetime.now(publisher.scan.KST).date().isoformat()
    receipts = PRIOR_RECEIPTS if args.prior_only else RECEIPTS
    period = "2025-09-30" if args.prior_only else "2026-09-30"

    def one(code):
        receipt = receipts[code]
        saved = baseline["filingNoteCheckpoint"]["issuers"][code]["documents"][receipt]
        item = publisher.filings.fetch_original(receipt, day.replace("-", ""), publisher.scan, key,
                                                 fetcher=publisher.filings.fetch_original_native)
        amounts = ((baseline["companies"][code].get("thesisReview") or {}).get("quarterMomentum") or {}).get("yearToDate") or {}
        sales = (amounts.get("prior" if args.prior_only else "current") or {}).get("salesWon")
        result = business.from_original({"originalDocuments": {receipt: item}}, receipt, saved["scope"], period, day, sales_won=sales)
        identical = bool(result and result.get("documentSha256") == saved["documentSha256"])
        if not identical:
            return {"code": code, "receipt": receipt, "state": "originalIdentityNotVerified",
                    "sourceIssue": item.get("issue"), "matchesPublishedHash": False}
        if args.archive_dir:
            (args.archive_dir / (receipt + ".zip")).write_bytes(base64.b64decode(item["zipBase64"], validate=True))
        return {"code": code, "name": baseline["companies"][code]["name"], "matchesPublishedHash": True, **result}

    rows = publisher.scan.parallel(one, sorted(receipts), workers=3)
    if args.archive_dir:
        (args.archive_dir / "manifest.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    for row in rows:
        print(json.dumps({"stage": "businessOriginalProbe", "executionEnabled": False, "publishesData": False, **row}, ensure_ascii=True), flush=True)
    print(json.dumps({"stage": "businessProbeSummary", "requested": len(rows),
                      "verified": sum(r.get("matchesPublishedHash") is True for r in rows),
                      "withNumericCapacity": sum(bool(r.get("capacity")) for r in rows),
                      "withQuantifiedBacklog": sum(bool((r.get("orders") or {}).get("tables")) for r in rows),
                      "publishesData": False, "executionEnabled": False}), flush=True)


if __name__ == "__main__":
    main()
