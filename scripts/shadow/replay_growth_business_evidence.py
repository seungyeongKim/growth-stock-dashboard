"""Compare dated public filing archives against the frozen review without publication."""

import argparse
import base64
from datetime import datetime
import importlib
import json
from pathlib import Path
import subprocess

import growth_business_drivers as drivers
import growth_business_evidence as business
from probe_growth_business_evidence import BASELINE, RECEIPTS


ROOT = Path(__file__).resolve().parents[2]
DAY = "2026-12-22"


def archive(folder, receipt):
    binary = (folder / (receipt + ".zip")).read_bytes()
    return {"receipt": receipt, "archiveSha256": business.notes.sha(binary), "zipBase64": base64.b64encode(binary).decode("ascii")}


def replay(current, prior, valuation):
    feed = json.loads(subprocess.check_output(["git", "show", f"{BASELINE}:data/daily-valuation-review.json"], cwd=ROOT))
    results = {}
    for code, receipt in RECEIPTS.items():
        old = feed["filingNoteCheckpoint"]["issuers"][code]["documents"]
        raw = {"originalDocuments": {receipt: archive(current, receipt)}}
        t = (feed["companies"][code].get("thesisReview") or {}).get("quarterMomentum") or {}
        ytd = t.get("yearToDate") or {}
        sales = (ytd.get("current") or {}).get("salesWon")
        out = business.from_original(raw, receipt, old[receipt]["scope"], "2026-09-30", DAY, sales_won=sales)
        if not out or out.get("documentSha256") != old[receipt]["documentSha256"]:
            raise ValueError(f"Original identity differs: {code}")
        previous = t.get("priorReceipt")
        if prior and previous and (prior/(previous+".zip")).is_file() and t.get("basis") == "reconciledReportedQuarterAndCumulativeApi":
            raw["originalDocuments"][previous] = archive(prior, previous)
            p = business.from_original(raw, previous, t["scope"], "2025-09-30", DAY, sales_won=ytd["prior"]["salesWon"])
            if not p or p.get("documentSha256") != old[previous]["documentSha256"]:
                raise ValueError(f"Earlier original identity differs: {code}")
            facts = {"recentReceipt": receipt, "priorPeriodReceipt": previous, "scope": t["scope"], "periodEnd": t["periodEnd"],
                     "hasInterim": True, "recent": ytd["current"], "prior": ytd["prior"], "directPrior": ytd["prior"]}
            if comparison := business.compare_sales_mix(raw, facts, out, DAY):
                out["salesMixComparison"] = comparison
        results[code] = {"name": feed["companies"][code]["name"], **out}
    output = {"asOf": DAY, "mode": "readOnlyVerifiedBusinessEvidence", "executionEnabled": False, "publishesData": False,
              "companies": results}
    if valuation:
        paper = importlib.import_module("run-growth-paper")
        state = paper.read(valuation)
        when = datetime.fromisoformat("2026-12-10T21:30:00+09:00")
        result = paper.replay_valuation(state, paper.read(ROOT/"scripts/shadow/growth-paper-evidence.json"),
                                        paper.read(ROOT/"scripts/shadow/growth-paper-policy.json"), when)["results"]["005690"]
        facts = state["report"]["filingAudit"]["issuerFacts"]["005690"]
        req = drivers.requirements(result, facts, when, paper.engine)
        if not req or result["reviewCeilingWon"] != 2400 or req["recentReceipt"] != results["005690"]["receipt"]:
            raise ValueError("Archived price and business report are not bound to the same fiscal report")
        output["archivedPamcell"] = {"priceAsOf": "2026-12-10", "businessEvidenceCapturedOn": DAY,
                                    "closeWon": result["closeWon"], "reviewCeilingWon": result["reviewCeilingWon"],
                                    "assessment": business.assess({"businessPriceRequirement": req,
                                                                     "reportedGrowthDrivers": drivers.reported(facts, when)}, results["005690"])}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current-dir", type=Path, required=True)
    parser.add_argument("--prior-dir", type=Path)
    parser.add_argument("--valuation-archive", type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.current_dir, args.prior_dir, args.valuation_archive), ensure_ascii=True))


if __name__ == "__main__":
    main()
