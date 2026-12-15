"""Freeze comparable shortlist and rank-cutoff pairs without looking at outcomes."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
from fractions import Fraction
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from growth_selection_audit import ACTIVE, digest, summarize


GROUP_FIELDS = ("track", "market", "industry", "scope")
ROLE = {"shortlisted": "selected", "rankCutoff": "outside"}
PERIOD_END = {"Q1": (3, 31), "H1": (6, 30), "Q3": (9, 30), "FY": (12, 31)}
RECEIPT = re.compile(r"[0-9]{14}")


def period_end(label):
    match = re.fullmatch(r"(\d{4}) (Q1|H1|Q3|FY)(?: 누적)?", label)
    if not match:
        raise ValueError("unsupported scan reporting period")
    year, kind = match.groups()
    return date(int(year), *PERIOD_END[kind])


def group_for(row):
    group = tuple(row.get(k) for k in GROUP_FIELDS)
    return group if row.get("stage") in ROLE and group[0] in ACTIVE and all(group) else None


def comparable_groups(ledger):
    result = defaultdict(lambda: {"selected": [], "outside": []})
    for code, row in sorted(ledger["rows"].items()):
        group = group_for(row)
        if group:
            result[group][ROLE[row["stage"]]].append(code)
    return {group: sides for group, sides in result.items() if all(sides.values())}


def known_basis(row, data, measured_end, observed):
    if not data or data.get("scope") != row["scope"] or data.get("receipt") != row.get("recentReceipt"):
        return False
    try:
        receipt = data["receipt"]
        url = urlsplit(data["source"])
        return (bool(RECEIPT.fullmatch(receipt)) and measured_end <= date.fromisoformat(receipt[:8]) <= observed
                and data["periodEnd"] == measured_end.isoformat()
                and url.scheme == "https" and url.netloc == "dart.fss.or.kr"
                and parse_qs(url.query).get("rcpNo") == [receipt]
                and all(type(data.get(k)) is int and data[k] > 0 for k in ("salesWon", "operatingWon")))
    except (KeyError, TypeError, ValueError):
        return False


def sales_ratio(a, b):
    lhs, rhs = a["salesWon"], b["salesWon"]
    return Fraction(max(lhs, rhs), min(lhs, rhs))


def match_by_size(selected, outside, bases):
    def ratio(a, b):
        return sales_ratio(bases[a], bases[b])

    edges = {a: sorted((b for b in outside if ratio(a, b) <= 3), key=lambda b: (ratio(a, b), b))
             for a in selected}
    matched = {}

    def add(a, seen):
        for b in edges[a]:
            if b in seen:
                continue
            seen.add(b)
            if b not in matched or add(matched[b], seen):
                matched[b] = a
                return True
        return False

    for a in sorted(selected, key=lambda c: (len(edges[c]), c)):
        add(a, set())
    return sorted((a, b, ratio(a, b)) for b, a in matched.items())


def plan(scan, ledger, supplemental=None):
    summary = summarize(scan, [], ledger)
    if supplemental is not None and supplemental.get("auditSha256") != ledger["auditSha256"]:
        raise ValueError("baseline amounts must be tied to this frozen scan ledger")
    supplied = (supplemental or {}).get("baselines", {})
    observed = datetime.fromisoformat(summary["scanAt"]).date()
    measured_end = period_end(ledger["recentPeriod"])
    rows = ledger["rows"]
    groups = comparable_groups(ledger)
    pool = {c for sides in groups.values() for codes in sides.values() for c in codes}
    missing, bases, pairs = {}, {}, []
    for c in sorted(pool):
        row = rows[c]
        data = row.get("rankBaseline") or supplied.get(c)
        if known_basis(row, data, measured_end, observed):
            bases[c] = data
        else:
            missing[c] = "comparableBaselineUnverified"
    for group, sides in groups.items():
        selected, outside = ([c for c in sides[k] if c in bases] for k in ("selected", "outside"))
        for a, b, ratio in match_by_size(selected, outside, bases):
            pairs.append({"comparisonGroup": dict(zip(GROUP_FIELDS, group)), "shortlisted": a, "rankCutoff": b,
                          "salesRatio": round(float(ratio), 4), "shortlistedBaseline": bases[a],
                          "rankCutoffBaseline": bases[b]})
    matched = {pair[k] for pair in pairs for k in ROLE}
    unmatched = {}
    for c, row in rows.items():
        if row["stage"] not in ROLE or c in matched:
            continue
        if c in missing:
            reason = missing[c]
        elif c not in pool:
            reason = "noExactGroupMatch"
        else:
            other = "outside" if row["stage"] == "shortlisted" else "selected"
            peers = [bases[d] for d in groups[group_for(row)][other] if d in bases]
            reason = ("counterpartBaselineUnverified" if not peers else
                      "eligibleCounterpartAlreadyUsed" if any(sales_ratio(bases[c], d) <= 3 for d in peers) else
                      "revenueOutsideThreefold")
        unmatched[c] = {"name": row["name"], "stage": row["stage"], "reason": reason}
    plan = {
        "mode": "researchOnlyFrozenRankComparison", "scanAt": summary["scanAt"],
        "auditSha256": ledger["auditSha256"], "executionEnabled": False,
        "shortlistedCount": summary["activeShortlisted"], "rankCutoffCount": summary["activeOutsideRankCut"],
        "exactGroupsWithBothSides": len(groups),
        "maximumPairsBeforeSizeCheck": sum(min(map(len, sides.values())) for sides in groups.values()),
        "candidatesInSharedGroups": len(pool), "verifiedBaselines": len(bases), "pairs": pairs, "unmatched": unmatched,
        "unmatchedCounts": dict(Counter(r["reason"] for r in unmatched.values())),
        "futureOutcome": {"samePeriodEnd": measured_end.replace(year=measured_end.year+3).isoformat(),
                          "condition": "Both revenue and operating profit grow at least 10% CAGR.",
                          "status": "notMeasured"},
        "scope": "Exact route, board, industry and accounting basis; no reused controls; starting revenue within 3x.",
    }
    return plan | {"planSha256": digest(plan)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("scan", "audit", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--baselines", type=Path)
    args = parser.parse_args()
    if args.output.resolve() in {p.resolve() for p in (args.scan, args.audit, args.baselines) if p}:
        parser.error("output must not replace a source snapshot")

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    report = plan(read(args.scan), read(args.audit), read(args.baselines) if args.baselines else None)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in {"pairs", "unmatched"}} |
                     {"matchedPairs": len(report["pairs"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
