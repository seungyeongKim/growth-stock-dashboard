"""Reconstruct only a matching, previously published price basis; never create a new approval."""

import argparse
from datetime import datetime
import json
from pathlib import Path

import growth_first_entry_ledger as ledger
import growth_value_scenarios as scenarios


ROOT = Path(__file__).resolve().parents[2]
PRICE_KEYS = ("valuationBaseWon", "reviewCeilingWon", "rawReviewCeilingWon", "dilutedShares", "assumptions")
MANUAL_KEYS = (*scenarios.ASSUMPTION_KEYS, "cashTaxStressBps", "cashTaxRationale", "valuationRationale")


def matches_old_basis(row, case, docket, observed):
    basis = case.get("reviewBasis") or {}
    if (docket.get("status") != "reviewed" or not all(k in basis and basis[k] == row.get(k) for k in PRICE_KEYS) or
            sorted(basis.get("sources") or []) != sorted(row.get("sources") or []) or
            sorted(docket.get("sources") or []) != sorted(row.get("sources") or []) or
            case.get("closeWon") != row.get("closeWon") or case.get("issuedShares") != docket.get("issuedShares") or
            docket.get("dilutedShares") != row.get("dilutedShares") or
            any(docket.get(k) != row["assumptions"].get(k) for k in MANUAL_KEYS)):
        return None
    try:
        if datetime.fromisoformat(docket["reviewedAt"]) > observed:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    issued, diluted, step = (docket.get(k) for k in ("issuedShares", "dilutedShares", "roundDownWon"))
    if not scenarios.integer(issued, 1) or not scenarios.integer(diluted, issued) or not scenarios.integer(step, 1) or step > 1000:
        return None
    if row["rawReviewCeilingWon"] // step * step != row["reviewCeilingWon"]:
        return None
    # An archived compact feed did not preserve the cash-settlement branches.
    # Only an all-share-award/no-instrument case has a unique, reconstructible branch here.
    instruments = docket.get("capitalInstruments")
    if not isinstance(instruments, dict):
        return None
    increments = []
    for instrument in instruments.values():
        if (instrument.get("kind") != "incrementalShareAward" or instrument.get("outstandingBalanceVerified") is not True or
                instrument.get("receiptBasis") != docket.get("recentReceipt") or not scenarios.integer(instrument.get("incrementalShares"), 1) or
                not instrument.get("sources") or not set(instrument["sources"]) <= set(docket["sources"])):
            return None
        increments.append(instrument["incrementalShares"])
    if issued + sum(increments) != diluted:
        return None
    return {"issuedShares": issued, "scenarioBranches": [{"name": "archivedShareOnlyBasis", "shares": diluted, "grossCashStressWon": 0,
                                                          "settlements": dict.fromkeys(instruments, "shareAward")}]}


def replay(feed, registry, journal):
    if feed.get("schema") != 1 or feed.get("mode") != "dailyCollection" or feed.get("executionEnabled") is not False:
        raise ValueError("Expected a dated non-executable review feed")
    _, archive = ledger.read(journal)
    observed = datetime.fromisoformat(feed["observedAt"])
    cases, unavailable = {}, []
    for code, row in feed["companies"].items():
        if row.get("status") != "calculated":
            continue
        docket = registry.get("valuationReviews", {}).get(code, {})
        candidates = [c for c in archive.values() if c["code"] == code and c["signalDate"] == feed["asOf"] and
                      c["observedAt"] == feed["observedAt"]]
        match = matches_old_basis(row, candidates[0], docket, observed) if len(candidates) == 1 else None
        if not match or not (report := scenarios.build(row | match | {"executionEligible": False})):
            unavailable.append(code)
            continue
        old = (row.get("thesisReview") or {}).get("priceRequirement")
        low = report["requiredGrowthAtClose"][0]
        if old and any(low.get(k) != v for k, v in old.items()):
            unavailable.append(code)
            continue
        cases[code] = {"name": row["name"], "archivedStatusUnchanged": "calculated", "basisAsOf": feed["asOf"],
                       "caseId": candidates[0]["caseId"], "registryReviewedAt": docket["reviewedAt"], "scenarioReport": report}
    return {"schema": 1, "mode": "archivedConditionalValueOnly", "asOf": feed["asOf"], "executionEnabled": False,
            "changesValuation": False, "reconstructedCount": len(cases), "unavailablePricedCodes": unavailable, "companies": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path, default=ROOT / "data/daily-valuation-review.json")
    parser.add_argument("--registry", type=Path, default=ROOT / "scripts/shadow/growth-paper-evidence.json")
    parser.add_argument("--journal", type=Path, default=ROOT / "research/growth-first-entry-ledger.json")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(replay(*(json.loads(p.read_bytes()) for p in (args.review, args.registry, args.journal))), ensure_ascii=True, indent=2)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)


if __name__ == "__main__":
    main()
