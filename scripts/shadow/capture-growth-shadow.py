"""Archive contemporaneous growth research inputs without changing the dashboard."""

from collections import Counter, defaultdict
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
scanner_scripts = ROOT.parent if (ROOT.parent / "scan_market_growth.py").is_file() else ROOT.parent / "github-repo" / "scripts"
sys.path.insert(0, str(scanner_scripts))
import scan_market_growth as scan


ACTIVE = {"verified", "profitLed", "salesImproving"}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf8")


def fingerprint(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def sealed(payload, protocol):
    content = {"protocol": protocol, "protocolSha256": fingerprint(protocol), "payload": payload}
    return {**content, "snapshotSha256": fingerprint(content)}


def verify(envelope):
    return isinstance(envelope, dict) and {"payload", "protocol"}.issubset(envelope) and envelope == sealed(envelope["payload"], envelope["protocol"])


def save_once(target, envelope):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        staging = Path(stream.name)
        stream.write(canonical(envelope) + b"\n")
    try:
        os.link(staging, target)
    finally:
        staging.unlink()


def mark(raw, now):
    if not raw:
        return {"status": "quoteMissing"}
    base = {"at": raw.get("localTradedAt"), "session": raw.get("marketStatus"),
            "priceWon": scan.number(raw.get("closePriceRaw")), "volume": scan.number(raw.get("accumulatedTradingVolumeRaw")),
            "tradability": raw.get("tradableStatus")}
    try:
        traded = dt.datetime.fromisoformat(base["at"])
        if traded.utcoffset() != dt.timedelta(hours=9):
            return dict(base, status="quoteTimeUnverified")
    except (TypeError, ValueError, OverflowError):
        return dict(base, status="quoteTimeUnverified")
    if traded.date() != now.date() or traded > now:
        return dict(base, status="quoteNotObservedToday")
    if base["tradability"] not in ("tradable", "notTradable"):
        return dict(base, status="tradabilityUnverified")
    if base["tradability"] == "notTradable":
        return dict(base, status="notTradable")
    if not all(n is not None and n > 0 for n in (base["priceWon"], base["volume"])):
        return dict(base, status="quoteNotExecutable")
    if base["session"] != "CLOSE" or traded.time() < dt.time(15, 30) or now.time() < dt.time(16):
        return dict(base, status="notVerifiedClose")
    return dict(base, status="closeObserved")


def as_filed(records, day):
    cutoff = day.strftime("%Y%m%d")
    # Date-only receipts on the capture day do not prove availability at the close.
    return {(basis, receipt): record for (basis, receipt), record in records.items() if receipt[:8] < cutoff}


def metrics(annual, interim, plan, today):
    annual, interim = as_filed(annual, today), as_filed(interim, today)
    scope = "CFS" if any(basis == "CFS" for basis, _ in annual) else "OFS"
    annual_report = scan.annual_statement(annual, scope)
    current = scan.interim_statement(interim, scope, plan[1]) if plan else annual_report
    status, facts = scan.financial_screen(annual, interim, plan[1] if plan else None)
    result = {"financialStatus": status, "metrics": None, "track": (facts or {}).get("track")}
    if annual_report and current:
        bucket = (interim if plan else annual)[(scope, current["receipt"])]
        amount = "thstrm_add_amount" if plan and plan[1] != "11013" else "thstrm_amount"
        recent = current["values"]
        result.update(metrics={"scope": scope, "annualReceipt": annual_report["receipt"], "recentReceipt": current["receipt"],
                               "sales": scan.number(bucket["sales"].get(amount)), "op": scan.number(bucket["operating"].get(amount)),
                               "net": scan.number(bucket["net"].get(amount)),
                               "recentGrowth": recent[0], "operatingMargin": recent[1]})
    return result, facts


def selection(rows):
    controls, unmatched = [], []
    groups = defaultdict(list)
    for r in rows:
        if r.get("industry") and r["marketQuote"]["status"] == "closeObserved" and r.get("metrics"):
            m = r["metrics"]
            if m["sales"] is not None and m["sales"] > 0 and r.get("excluded") is None:
                groups[r["market"], r["industry"], m["scope"]].append(r)
    usable = set()
    for group, peers in sorted(groups.items()):
        active = [r for r in peers if r["track"] in ACTIVE and r.get("score") is not None]
        if not active:
            continue
        usable.update(r["code"] for r in active)
        pure = lambda f: [r["code"] for r in sorted(peers, key=lambda v: (-v["metrics"][f], v["code"]))[:len(active)]]
        candidates = {r["code"]: [p for p in peers if p["track"] not in ACTIVE and
                       1 / 3 <= p["metrics"]["sales"] / r["metrics"]["sales"] <= 3] for r in active}
        unused = {r["code"] for r in peers}
        matched = []
        for r in sorted(active, key=lambda a: (len(candidates[a["code"]]), a["code"])):
            choices = [p for p in candidates[r["code"]] if p["code"] in unused]
            if not choices:
                unmatched.append(r["code"])
                continue
            size = r["metrics"]["sales"]
            pick = min(choices, key=lambda p: (max(p["metrics"]["sales"] / size, size / p["metrics"]["sales"]), p["code"]))
            matched.append([r["code"], pick["code"]])
            unused.remove(pick["code"])
        controls.append({"group": group, "active": sorted(r["code"] for r in active), "salesGrowthOnly": pure("recentGrowth"),
                         "operatingMarginOnly": pure("operatingMargin"), "matchedNonSelected": matched})
    return {"groups": controls, "unmatched": sorted(unmatched),
            "activeOutsideComparableGroups": sorted(r["code"] for r in rows if r["track"] in ACTIVE and r.get("score") is not None and r["code"] not in usable)}


def collect(protocol, allow_dart=False, paper_discovery=False, held_codes=()):
    started = dt.datetime.now(scan.KST)
    if started.date() <= dt.date.fromisoformat(protocol["frozenOn"]):
        raise ValueError("New observations must be after the frozen protocol date.")
    annual_year, interim_plan = scan.period_plan(started.date())
    listings = scan.try_kind()
    quotes = dict(zip(scan.MARKETS, scan.parallel(
        lambda market: scan.market_prices(market, set(listings[market]) if listings else None), scan.MARKETS, workers=2)))
    if not listings:
        listings = {board: {code: {"code": code, "name": q.get("stockName"), "market": board, "industry": None, "excluded": None}
                            for code, q in marks.items()} for board, marks in quotes.items()}
        listing_status = "vendorQuoteRosterOnly"
    else:
        listing_status = "kindObserved"
    key = (os.environ.get("DART_API_KEY") or os.environ.get("OPENDART_API_KEY")) if allow_dart else None
    dart_status = "keyUnavailable" if allow_dart and not key else "notRequested"
    mapping_source = None
    mappings, annual, interim = {}, {}, {}
    tickers = sorted({code for market in listings.values() for code, row in market.items() if not row["excluded"]})
    if key:
        try:
            try:
                mappings = scan.dart_codes(key)
                mapping_source = "OpenDART corpCode"
            except RuntimeError:
                mappings = scan.filing_codes(key, annual_year, interim_plan, started.date())
                mapping_source = "OpenDART regular filing index"
            mapped = [mappings[code] for code in tickers if code in mappings]
            annual = scan.fetch_financials(key, mapped, annual_year, "11011")
            interim_codes = [mappings[code] for code in tickers if code in mappings and
                              (not paper_discovery or code in held_codes or
                               scan.annual_prefilter(as_filed(annual.get(code, {}), started.date()))[1])]
            # Do not reuse the dashboard's annual pass list: it excludes valid controls.
            # Paper has no control comparison; reduce requests only in that mode.
            interim = scan.fetch_financials(key, interim_codes, *interim_plan[:2]) if interim_plan and interim_codes else {}
            dart_status = "fullRosterRequested"
        except (RuntimeError, ValueError) as error:
            dart_status = f"financialCollectionFailed:{type(error).__name__}"
    observed = dt.datetime.now(scan.KST)
    if observed.date() != started.date():
        raise ValueError("Collection crossed midnight; retry on the current date.")
    rows = []
    for board, issuers in listings.items():
        for code, issuer in sorted(issuers.items()):
            raw_quote = quotes[board].get(code)
            price = mark(raw_quote, observed)
            result = {"financialStatus": "scopeExcluded" if issuer["excluded"] else "dartUnmapped" if key and code not in mappings else dart_status,
                      "metrics": None, "track": None}
            scored = facts = None
            if not issuer["excluded"] and code in mappings:
                result, facts = metrics(annual.get(code, {}), interim.get(code, {}), interim_plan, observed.date())
                scored = scan.price_candidate(facts, raw_quote, observed) if facts and (paper_discovery or price["status"] == "closeObserved") else None
            rows.append({**issuer, **result, "dartCorpCode": mappings.get(code), "marketQuote": price, "screenFacts": facts,
                         "score": scored["score"] if scored else None})
    by_board = {board: Counter(r["marketQuote"]["status"] for r in rows if r["market"] == board) for board in scan.MARKETS}
    coverage = {"listedByBoard": {board: len(issuers) for board, issuers in listings.items()},
                "financial": dict(Counter(r["financialStatus"] for r in rows)), "price": dict(Counter(r["marketQuote"]["status"] for r in rows)),
                "priceByBoard": {board: dict(status) for board, status in by_board.items()},
                "comparableMetrics": sum(r["metrics"] is not None for r in rows), "scored": sum(r["score"] is not None for r in rows)}
    blockers = []
    if listing_status != "kindObserved":
        blockers.append("officialRosterUnverified")
    if dart_status != "fullRosterRequested" or not coverage["comparableMetrics"]:
        blockers.append("wholeRosterFinancialInputsIncomplete")
    if started.time() < dt.time(16) or not all(group["closeObserved"] for group in by_board.values()):
        blockers.append("noVerifiedSameDayClose")
    if not coverage["scored"]:
        blockers.append("noComparableScoredCandidates")
    return {"asOf": observed.date().isoformat(), "startedAt": started.isoformat(timespec="seconds"), "observedAt": observed.isoformat(timespec="seconds"),
            "mode": "researchOnly", "status": "captureIncomplete" if blockers else "baselineInputsRecorded",
            "blockers": blockers, "listingStatus": listing_status, "dartStatus": dart_status, "mappingSource": mapping_source, "coverage": coverage,
            "sources": {"listings": scan.KIND, "marketQuotes": scan.NAVER, "financials": scan.DART + "/fnlttMultiAcnt.json"},
            "rankingQuoteBasis": "discoveryOnlyNotForExecution" if paper_discovery else "aggregateObservation",
            "implementationSha256": {"capture": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                     "scanner": hashlib.sha256(Path(scan.__file__).read_bytes()).hexdigest()},
            "period": {"annual": annual_year, "interim": interim_plan}, "selection": selection(rows) if not blockers else None, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-dart", action="store_true", help="Request contemporaneous filings for every eligible listed issuer.")
    parser.add_argument("--directory", type=Path, default=ROOT / "growth-shadow-snapshots")
    parser.add_argument("--verify", type=Path, help="Verify a previously captured file without collecting fresh data.")
    parser.add_argument("--require-baseline", action="store_true", help="Save diagnostics but return failure if a qualifying baseline is unavailable.")
    options = parser.parse_args()
    if options.verify:
        parsed = json.loads(options.verify.read_text(encoding="utf8"))
        if not verify(parsed):
            raise SystemExit("Snapshot hash mismatch.")
        print("Verified:", parsed["payload"]["status"], parsed["snapshotSha256"])
        return
    protocol = json.loads((ROOT / "growth-strategy-validation-protocol.json").read_text(encoding="utf8"))
    payload = collect(protocol, options.with_dart)
    suffix = "" if not payload["blockers"] else "-incomplete-" + re.sub(r"[^0-9]", "", payload["observedAt"][11:19])
    path = options.directory / f"{payload['asOf']}{suffix}.json"
    save_once(path, sealed(payload, protocol))
    print(path)
    print(json.dumps({k: payload[k] for k in ("observedAt", "status", "blockers", "listingStatus", "dartStatus", "coverage")}, ensure_ascii=False))
    if options.require_baseline and payload["blockers"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
