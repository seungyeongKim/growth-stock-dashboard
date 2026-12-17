"""Build matched, non-executable single-metric watchlists from a rotating research sample."""

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
import re

from growth_selection_audit import ACTIVE, digest


SCHEMA = 1
SAMPLE_LIMIT = 160
MAX_PER_CELL = 6
SLOTS = 10
KEYS = ("salesGrowthOnly", "operatingMarginOnly")
MARKETS = {"KOSPI", "KOSDAQ"}
RECEIPT = re.compile(r"[0-9]{14}")
DATE_TOKEN = re.compile(r"([0-9]{4})[./-]\s*([0-9]{1,2})[./-]\s*([0-9]{1,2})(?![0-9])")


def amount(value):
    cell = str(value).strip()
    return int(cell.replace(",", "")) if re.fullmatch(r"-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", cell) else None


def period_end(value):
    tokens = DATE_TOKEN.findall(value) if isinstance(value, str) else []
    try:
        return date(*map(int, tokens[-1])) if tokens else None
    except ValueError:
        return None


def dated_receipt(receipt, end, cutoff):
    if not isinstance(receipt, str) or not RECEIPT.fullmatch(receipt):
        return False
    try:
        return end <= date(int(receipt[:4]), int(receipt[4:6]), int(receipt[6:8])) < cutoff
    except ValueError:
        return False


def comparable(records, scope, end, cutoff, form, *, needs_prior):
    current_key, prior_key = ("thstrm_amount", "frmtrm_amount") if form in {"11011", "11013"} else (
        "thstrm_add_amount", "frmtrm_add_amount")
    known = [(r, vals) for (basis, r), vals in records.items() if basis == scope and dated_receipt(r, end, cutoff)]
    if not known:
        return None
    receipt, values = max(known, key=lambda t: t[0])
    sales, op = (values.get(k, {}) for k in ("sales", "operating"))
    if period_end(sales.get("thstrm_dt")) != end or period_end(op.get("thstrm_dt")) != end:
        return None
    revenue, operating = amount(sales.get(current_key)), amount(op.get(current_key))
    if revenue is None or revenue <= 0 or operating is None:
        return None
    out = {"scope": scope, "salesWon": revenue, "operatingProfitWon": operating, "receipt": receipt,
           "periodEnd": end.isoformat(), "source": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt}
    if not needs_prior:
        return out
    prior = amount(sales.get(prior_key))
    if prior is None or prior <= 0 or period_end(sales.get("frmtrm_dt")) != end.replace(year=end.year - 1):
        return None
    return out | {"priorSalesWon": prior}


def cells(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["market"], row["industry"], row["scope"]].append(row)
    for group in sorted(groups):
        run = []
        for row in sorted(groups[group], key=lambda r: (r["salesWon"], r["code"])):
            if run and row["salesWon"] > 2 * run[0]["salesWon"]:
                yield run
                run = []
            run.append(row)
        yield run


def plan(eligible, annuals, annual_year, day, previous):
    state = (previous or {}).get("lastRequested") or {}
    if (not isinstance(state, dict) or (previous or {}).get("schema") != SCHEMA or
            (previous or {}).get("executionEnabled") is not False):
        state = {}
    last = {code: d for code, d in state.items() if code in eligible and isinstance(d, str) and
            re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", d) and d <= day.isoformat()}
    basis, end = [], date(annual_year, 12, 31)
    for code, company in sorted(eligible.items()):
        market, industry = company.get("market"), company.get("industry")
        if market not in MARKETS or not isinstance(industry, str) or industry.strip() in {"", "-", "미분류"}:
            continue
        raw = annuals.get(code, {})
        scope = "CFS" if any(s == "CFS" and dated_receipt(r, end, day) for s, r in raw) else "OFS"
        if row := comparable(raw, scope, end, day, "11011", needs_prior=False):
            basis.append({"code": code, "name": company["name"], "market": market, "industry": industry.strip()} | row)

    def priority(row):
        return last.get(row["code"], ""), row["code"]

    clustered = [sorted(cell, key=priority) for cell in cells(basis) if len(cell) >= 2]
    clustered.sort(key=lambda cell: (priority(cell[0]), priority(cell[1])))
    selected = []
    for cell in clustered:
        room = SAMPLE_LIMIT - len(selected)
        if room < 2:
            break
        selected.extend(cell[:min(room, MAX_PER_CELL)])
    return selected, last, len(basis)


def select_slots(measured, order):
    ready = [cell for cell in cells(measured) if len(cell) >= 2]
    ready.sort(key=lambda cell: min(order[r["code"]] for r in cell))
    routes = {route: [] for route in KEYS}
    matched = []
    for slot, cell in enumerate(ready[:SLOTS], 1):
        growth = lambda r: Fraction(r["salesWon"], r["priorSalesWon"])
        margin = lambda r: Fraction(r["operatingProfitWon"], r["salesWon"])
        for route, metric in zip(KEYS, (growth, margin), strict=True):
            picked = min(cell, key=lambda r: (-metric(r), r["code"]))
            routes[route].append({"slot": slot, "code": picked["code"]})
        matched.append({"slot": slot, "codes": sorted(r["code"] for r in cell)})
    return routes, matched


def collect(eligible, mapping, annuals, quarter, annual_year, interim, now, previous, fetch_more, screen):
    sampled, last, annual_coverage = plan(eligible, annuals, annual_year, now.date(), previous)
    form = interim[1] if interim else "11011"
    report_year = interim[0] if interim else annual_year
    month, day = {"11011": (12, 31), "11013": (3, 31), "11012": (6, 30), "11014": (9, 30)}[form]
    end = date(report_year, month, day)
    extra = {}
    missing = [r["code"] for r in sampled if r["code"] not in quarter] if interim else []
    if missing:
        extra = fetch_more([mapping[c] for c in missing], report_year, form)
        if not extra:
            raise ValueError("independent interim inputs unavailable")
    recent = quarter | extra if interim else annuals
    observed, failures = [], Counter()
    for row in sampled:
        code = row["code"]
        raw = recent.get(code, {})
        if row["scope"] == "OFS" and any(s == "CFS" and dated_receipt(r, end, now.date()) for s, r in raw):
            failures["scopeNotComparable"] += 1
            continue
        basis = comparable(raw, row["scope"], end, now.date(), form, needs_prior=True)
        if not basis:
            failures["comparableFilingMissing"] += 1
            continue
        if basis["operatingProfitWon"] <= 0:
            failures["startingOperatingProfitNotPositive"] += 1
            continue
        status, trace = screen(annuals.get(code, {}), recent.get(code, {}), form if interim else None)
        track = trace.get("track") if trace else None
        observed.append({k: row[k] for k in ("code", "name", "market", "industry")} | basis | {
            "salesGrowthPct": round((basis["salesWon"] / basis["priorSalesWon"] - 1) * 100, 2),
            "operatingMarginPct": round(basis["operatingProfitWon"] / basis["salesWon"] * 100, 2),
            "compositeStatus": "active" if track in ACTIVE else "watch" if track == "salesWatch" else status})
    routes, groups = select_slots(observed, {row["code"]: i for i, row in enumerate(sampled)})
    report = {"schema": SCHEMA, "mode": "matchedObservationOnly", "executionEnabled": False,
              "scanAt": now.isoformat(timespec="seconds"), "periodEnd": end.isoformat(), "slotsPerRoute": len(groups),
              "coverage": {"listedEligible": len(eligible), "sampleBasisReady": annual_coverage,
                           "sampled": len(sampled), "extraInterimRequested": len(missing), "compared": len(observed),
                           "notCompared": dict(failures)},
              "groups": groups, "routes": routes, "companies": {r["code"]: r for r in observed},
              "lastRequested": last | dict.fromkeys([r["code"] for r in sampled], now.date().isoformat())}
    return report | {"observationSha256": digest(report)}
