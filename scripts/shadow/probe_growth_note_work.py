"""Continue the December 17 BHI and TSE originals from the published offsets, without publication."""

from datetime import date, timedelta
import importlib
import json
import os
import subprocess

import growth_note_progress as progress


BASELINE = "0c8cfa6083f11625cf5c8410be0282f83639d075"
CODES = ("083650", "131290")


def main():
    publisher = importlib.import_module("publish-growth-review")
    feed = json.loads(subprocess.check_output(
        ["git", "show", f"{BASELINE}:data/daily-valuation-review.json"], cwd=publisher.ROOT))
    day = date.fromisoformat(feed["asOf"])
    old = progress.load(feed)
    key = os.environ.get("DART_API_KEY") or os.environ.get("OPENDART_API_KEY")
    if not key or day.isoformat() != "2026-12-17":
        raise ValueError("Missing OpenDART credential or unexpected replay baseline")
    for code in CODES:
        prior, row = old[code]["documents"], feed["companies"][code]
        audit = row["discovery"]["automaticReview"]
        if row["status"] != "held" or "reviewCeilingWon" in row:
            raise ValueError("Replay requires an unpublished price")
        roles = {v["receipt"]: v["documentSha256"] for v in audit["receiptBasis"].values()}
        if len(roles) != 3 or set(roles) != set(prior):
            raise ValueError("Unexpected report basis")

        def capture(receipt):
            raw = publisher.filings.fetch_original(receipt, day.strftime("%Y%m%d"), publisher.scan, key,
                                                  fetcher=publisher.filings.fetch_original_native)
            doc = progress.notes.inspect_item({receipt: raw}, receipt, prior[receipt]["scope"],
                                              include_actionable_index=True)
            if doc["documentSha256"] != roles[receipt]:
                raise ValueError(f"Verified archive differs from the published one: {receipt}")
            state = prior[receipt]
            rounds = []
            for step in (1, 2):
                before = state["offset"]
                state, report = progress.advance(doc, state, (day + timedelta(days=step)).isoformat())
                if not report["priorCheckpointReused"] or report["indexedBefore"] != before or report["clearedForValuation"]:
                    raise ValueError(f"Cannot confirm continuation: {receipt}")
                rounds.append(report)
            return receipt, rounds

        documents = dict(publisher.scan.parallel(capture, sorted(roles), workers=2))
        complete = {receipt: rounds[-1] for receipt, rounds in documents.items()}
        work = progress.review_work(complete, audit)
        remaining = sum(report["remainingUnindexed"] for report in complete.values())
        if remaining or work["usedForValuation"] or not any(
                topic["state"] == "interpretationPending" for topic in work["topics"].values()):
            raise ValueError("Extraction did not finish conservatively for the sampled reports")
        print(json.dumps({"stage": "publishedNoteWorkReplay", "code": code, "executionEnabled": False,
                          "publishesData": False, "priceStatus": row["status"],
                          "resumed": {r: [p["indexedNow"] for p in rounds] for r, rounds in documents.items()},
                          "remaining": remaining,
                          "topics": {k: v["state"] for k, v in work["topics"].items()}}), flush=True)


if __name__ == "__main__":
    main()
