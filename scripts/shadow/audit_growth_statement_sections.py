"""Cross-check dated statement rows in the public DART viewer, never in place of the full-original gate."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlencode

import growth_auto_review as auto
from probe_growth_originals import INCIDENT, published, publisher, recoverable_receipts


VIEWER = "https://dart.fss.or.kr/report/viewer.do"
NODE = re.compile(r"""node\d+\['(text|rcpNo|dcmNo|eleId|offset|length|dtd)'\]\s*=\s*"([^"\r\n]+)"\s*;""")
NUMERIC = ("dcmNo", "eleId", "offset", "length")
CAPEX_CASH = ("cfoWon", "tangibleSpendWon", "intangibleSpendWon", "leaseSpendWon")


def sections(page, receipt, scope):
    found = {}
    for block in re.split(r"var node\d+\s*=\s*\{\};", page):
        item = dict(NODE.findall(block))
        heading = auto.STATEMENT.fullmatch(auto.notes.compact(item.get("text", "")))
        if not heading or bool(heading[1]) != (scope == "CFS") or item.get("rcpNo") != receipt:
            continue
        if item.get("dtd") != "dart4.xsd" or not all(re.fullmatch(r"[0-9]+", item.get(k, "")) for k in NUMERIC):
            continue
        kind = "cash" if heading[2] == "현금흐름표" else "income"
        params = {k: item[k] for k in ("rcpNo", *NUMERIC, "dtd")}
        found.setdefault(kind, []).append((item["text"], params))
    return {kind: nodes[0] for kind, nodes in found.items() if len(nodes) == 1}


def inspect(receipt, scope, interim):
    scan = publisher.scan
    catalog = scan.fetch("https://dart.fss.or.kr/dsaf001/main.do", {"rcpNo": receipt}, attempts=1, timeout=10)
    result = {}
    for kind, (heading, params) in sections(auto.notes.text_bytes(catalog), receipt, scope).items():
        raw = scan.fetch(VIEWER, params, attempts=1, timeout=12)
        parser = auto.notes.Blocks()
        parser.feed(f"<H1>{heading}</H1>" + auto.notes.text_bytes(raw))
        parser.flush()
        rows = auto.source_rows(parser.blocks, scope, interim, publisher.filings)
        result[kind] = {"rows": rows, "source": VIEWER + "?" + urlencode(params), "sectionSha256": sha256(raw).hexdigest()}
    return result


def compare(sections_read, receipt, archived):
    rows = {}
    for field in sorted(auto.CASH_KEYS):
        section = sections_read.get("income" if field == "pretaxWon" else "cash", {})
        current = section.get("rows", {}).get(field, {})
        witness = archived.get("cashRows", {}).get(field, {})
        archived_value = witness.get("won") if archived.get("cashMatch", {}).get(field) is True else None
        public_value = current.get("won")
        state = ("publicRowUnverified" if type(public_value) is not int else "archivedComparisonUnverified"
                 if type(archived_value) is not int else "matched" if archived_value == public_value else "amountMismatch")
        rows[field] = {"state": state, "viewerWon": public_value, "archivedMatchedWon": archived_value,
                       "receipt": receipt, **{k: section[k] for k in ("source", "sectionSha256") if k in section}}
    return rows


def incident_review():
    feed = published("data/daily-valuation-review.json")
    market = published("data/market-growth-scan.json")
    handoff = published("research/growth-selection-handoff-latest.json")
    receipts, _ = recoverable_receipts(feed, handoff)
    if market["updatedAt"] != handoff["scanAt"]:
        raise ValueError("Market data does not match published incident")
    roster = {item["code"]: item for kind in ("verified", "salesImproving", "profitLed")
              for item in market["tracks"][kind]["items"]}

    def one(code):
        row = feed["companies"][code]
        scope = roster[code]["scope"]
        if scope not in {"CFS", "OFS"}:
            raise ValueError("Unexpected reporting scope")
        basis = row["discovery"]["automaticReview"]["receiptBasis"]
        periods = {}
        for period in ("annual", "recent", "prior"):
            case = basis.get(period, {})
            receipt = case.get("receipt")
            if not isinstance(receipt, str) or not publisher.scan.RECEIPT.fullmatch(receipt):
                continue
            try:
                read = inspect(receipt, scope, period != "annual")
            except (OSError, RuntimeError, ValueError):
                read = {}
            periods[period] = {"receipt": receipt, "rows": compare(read, receipt, case)}
        cash = periods.get("recent", {}).get("rows", {})
        matched_cash = (cash[CAPEX_CASH[0]]["viewerWon"] - sum(cash[k]["viewerWon"] for k in CAPEX_CASH[1:])
                        if all(cash.get(k, {}).get("state") == "matched" for k in CAPEX_CASH) else None)
        return code, {"name": row["name"], "scope": scope, "periods": periods, "reviewStatus": row["status"],
                      "recentCashAfterInvestmentAndFinancingLeasesWon": matched_cash}

    companies = dict(publisher.scan.parallel(one, sorted({r["code"] for r in receipts.values()}), workers=3))
    counts = Counter(row["state"] for co in companies.values() for period in co["periods"].values()
                     for row in period["rows"].values())
    return {"mode": "readOnlyDartStatementSectionCrosscheck", "incident": INCIDENT, "asOf": feed["asOf"],
            "executionEnabled": False, "coversFullOriginals": False, "confirmsEarningsAdjustmentsOrDilution": False,
            "companyCount": len(companies), "rowCounts": dict(counts), "companies": companies}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True, type=Path)
    out = p.parse_args().output
    if out.resolve().is_relative_to(publisher.ROOT.resolve()):
        p.error("write the research output outside the publication repository")
    report = incident_review()
    with out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in ("asOf", "companyCount", "rowCounts", "executionEnabled")}))


if __name__ == "__main__":
    main()
