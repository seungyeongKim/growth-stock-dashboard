"""Re-run cash interpretation on a dated published audit without fetching or repricing."""

import argparse
from collections import Counter
import importlib
import json
from pathlib import Path

import growth_auto_review as auto


ROOT = Path(__file__).resolve().parents[2]
filing = importlib.import_module("build-growth-paper-evidence")


def archived_tax(audit):
    gaps, docs = audit.get("comparisonGaps") or {}, audit.get("receiptBasis") or {}
    prior, original = gaps.get("priorComparisonsNeedingReview"), gaps.get("cashRowsNeedingReview")
    if (gaps.get("clearanceImplied") is not False or not isinstance(prior, list) or not isinstance(original, list) or
            any(g.get("field") == "cashTaxPaidWon" for g in prior)):
        return None
    candidates = [g for g in original if g.get("period") == "prior" and g.get("field") == "cashTaxPaidWon" and
                  g.get("state") == "amountMismatch"]
    if len(candidates) != 1:
        return None
    gap = candidates[0]
    ref = auto.document_reference(docs.get("prior") or {})
    if not ref or any(gap.get(k) != v for k, v in ref.items()) or type(gap.get("statementWon")) is not int:
        return None
    expected = gap["statementWon"]
    if gap.get("originalWon") != -expected:
        return None
    # The original audit recorded every missing or mismatched direct/comparative API amount.
    # Their equality is only reused for this read-only replay, not a new valuation.
    return auto.reconcile_tax_presentation(docs, expected, expected, filing.numeral)


def replay(feed):
    if (feed.get("schema") != 1 or feed.get("mode") != "dailyCollection" or feed.get("executionEnabled") is not False or
            not isinstance(feed.get("companies"), dict)):
        raise ValueError("Expected the original dated, non-executable daily review")
    rows = {}
    for code, row in feed["companies"].items():
        audit = (row.get("discovery") or {}).get("automaticReview") or {}
        trend = auto.cash_trend(audit)
        tax = archived_tax(audit)
        if trend or tax:
            rows[code] = {"name": row["name"], "publishedStatusUnchanged": row["status"],
                          "cashTrend": trend, "taxPresentation": tax}
    return {"schema": 1, "mode": "archivedCashInterpretationOnly", "asOf": feed["asOf"], "executionEnabled": False,
            "changesValuation": False, "inputCompanyCount": len(feed["companies"]),
            "cashTrendCount": sum(r["cashTrend"] is not None for r in rows.values()),
            "taxPresentationCount": sum(r["taxPresentation"] is not None for r in rows.values()),
            "cashTrendStates": dict(Counter(r["cashTrend"]["state"] for r in rows.values() if r["cashTrend"])),
            "companies": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data/daily-valuation-review.json")
    args = parser.parse_args()
    print(json.dumps(replay(json.loads(args.input.read_bytes())), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
