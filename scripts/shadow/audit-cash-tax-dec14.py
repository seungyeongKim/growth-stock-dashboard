"""One-off, read-only audit of the OpenDART rows behind the December 14 report."""

import importlib
import json
import os
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scan_market_growth as scan

filings = importlib.import_module("build-growth-paper-evidence")
PERIODS = {"annual": (2025, "11011"), "recent": (2026, "11014"), "prior": (2025, "11014")}
# Issuer IDs from the public DART viewer of each published recent receipt.
CORPS = {"064760": "00245472", "099410": "00526678", "114450": "00532059", "166090": "00660750",
         "216050": "00819073", "396470": "00866451", "417840": "01383229", "419120": "01516368"}
ACCOUNT_FIELDS = ("account_id", "account_nm", "account_detail", "currency",
                  "thstrm_amount", "thstrm_add_amount", "frmtrm_amount", "frmtrm_add_amount")


def query(corp, year, form, scope, key):
    for base in (scan.DART, scan.DART_ENGLISH):
        try:
            return json.loads(scan.fetch(base + "/fnlttSinglAcntAll.json", {
                "crtfc_key": key, "corp_code": corp, "bsns_year": year, "reprt_code": form, "fs_div": scope,
            }, attempts=1, timeout=9))
        except (RuntimeError, ValueError):
            continue
    raise RuntimeError("Both OpenDART endpoints unavailable")


def request_case(case):
    code, corp, period, basis, key = case
    year, form = PERIODS[period]
    cash = basis["cashRows"]
    receipt = basis["receipt"]
    original = cash["cashTaxPaidWon"]["won"]
    result = []
    for scope in ("CFS", "OFS"):
        try:
            data = query(corp, year, form, scope, key)
            rows = data.get("list", [])
            attempt = {"scope": scope, "apiStatus": data.get("status"),
                       "apiReceipts": sorted({r["rcept_no"] for r in rows})}
            if data.get("status") == "000" and attempt["apiReceipts"] == [receipt]:
                current, previous = filings.statement(data, corp, year, form, scope, receipt)
                matched = [k for k in ("cfoWon", "pretaxWon")
                           if current[k] == cash.get(k, {}).get("won") and type(current[k]) is int]
                attempt.update(matchedScopeAnchors=matched, normalizedApiWon=current["cashTaxPaidWon"],
                               normalizedApiPreviousWon=previous["cashTaxPaidWon"],
                               originalPaidWon=original,
                               normalizedCashFields={k: [current[k], previous[k]]
                                                     for k in ("leaseSpendWon", "intangibleSpendWon")},
                               cashFlowRows=[{k: r.get(k) for k in ACCOUNT_FIELDS} for r in rows
                                             if r.get("sj_div") == "CF"])
        except (RuntimeError, ValueError, KeyError, TypeError, AttributeError) as exc:
            attempt = {"scope": scope, "error": type(exc).__name__}
        result.append(attempt)
    return {"code": code, "period": period, "receipt": receipt, "original": cash["cashTaxPaidWon"],
            "attempts": result}


def main():
    key = os.environ.get("DART_API_KEY")
    if not key:
        raise SystemExit("DART_API_KEY not configured")
    run = json.loads(Path("data/daily-valuation-review.json").read_text(encoding="utf-8"))
    assert run["asOf"] == "2026-12-14"
    cases = [(code, CORPS[code], period, b, key)
             for code, row in run["companies"].items() if code in {"396470", "099410"}
             for period, b in row.get("discovery", {}).get("automaticReview", {}).get("receiptBasis", {}).items()
             if "cashTaxPaidWon" in b.get("cashRows", {})]
    if len(cases) != 6:
        raise RuntimeError("Expected six original statements")
    output = list(scan.parallel(request_case, cases, workers=4))
    Path("growth-cash-flow-gaps-dec14.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"reports": len(output), "reportsWithScopeAnchors": sum(
        any(len(x.get("matchedScopeAnchors", [])) == 2 for x in r["attempts"]) for r in output)}))


if __name__ == "__main__":
    main()
