"""Compare the three research screens using dated WICS and the original DART report market."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import unicodedata
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from check_growth_strategy_gaps import expanded_selection
from compare_growth_selection_matched import SOURCE, cohort_rows, compare, earlier_issuer_rows, outcome
from scan_market_growth import CODE, KST, ListingTable


WICS_URL = "https://www.wiseindex.com/Index/GetIndexComponets"
DART_URL = "https://dart.fss.or.kr"
MIDDLE = tuple("G" + code for code in "1010 1510 2010 2020 2030 2510 2520 2530 2550 2560 3010 3020 3030 3510 3520 4010 4020 4030 4040 4050 4510 4520 4530 4535 4540 5010 5020 5510".split())
SECTION = re.compile(r"node\d+\['text'\]\s*=\s*\"1\.\s*회사의\s*개요\";(?P<fields>[\s\S]{1,750}?)node\d+\['dtd'\]\s*=\s*\"(?P<dtd>dart[0-9]+\.xsd)\"")
NEEDED = {"rcpNo", "dcmNo", "eleId", "offset", "length"}
MARKET_NAMES = {"유가증권시장": "Y", "유가증권시장상장": "Y", "코스피": "Y", "코스피상장": "Y",
                "코스닥": "K", "코스닥시장": "K", "코스닥상장": "K", "코스닥시장상장": "K", "주권상장코스닥상장": "K",
                "주권상장유가증권시장": "Y", "주권상장유가증권시장상장": "Y", "주권상장코스피상장": "Y",
                "유가증권": "Y", "유가증권상장": "Y", "주권상장유가증권상장": "Y"}
MANUAL_BOARD = {("00564562", "097520", "20191115000290"): (
    "K", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20191115000290")}


def get(url, cache, tag):
    path = cache / tag
    if path.exists():
        return path.read_bytes()
    with urlopen(Request(url, headers={"User-Agent": "growth-stock-dashboard research (read-only)"}), timeout=12) as r:
        data = r.read(3_000_001)
    if len(data) > 3_000_000:
        raise ValueError("Unexpected source response size")
    path.write_bytes(data)
    return data


def previous_weekday(cutoff):
    return cutoff - timedelta(days=max(0, cutoff.weekday() - 4))


def wics_date(value):
    legacy = re.fullmatch(r"/Date\((-?\d+)\)/", value)
    if legacy:
        return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=int(legacy[1]))).astimezone(KST).date()
    observed = datetime.fromisoformat(value)
    if observed.tzinfo is None:
        raise ValueError("WICS date has no offset")
    return observed.astimezone(KST).date()


def constituents(day, sector, cache):
    params = {"ceil_yn": 0, "dt": day.strftime("%Y%m%d"), "sec_cd": sector}
    url = WICS_URL + "?" + urlencode(params)
    data = get(url, cache, f"wics-{day}-{sector}.json")
    payload = json.loads(data)
    info, items = payload["info"], payload["list"]
    if info["CNT"] != len(items):
        raise ValueError(f"WICS count mismatch: {day} {sector}")
    if items and wics_date(info["TRD_DT"]) != day:
        raise ValueError(f"WICS date mismatch: {day} {sector}")
    if any(r["IDX_CD"] != sector or r["SEC_CD"] != sector[:3] or not CODE.fullmatch(r["CMP_CD"]) for r in items):
        raise ValueError(f"Unexpected WICS classification: {day} {sector}")
    return items, {"sector": sector, "rows": len(items), "sha256": sha256(data).hexdigest()}


def canonical(name):
    clean = unicodedata.normalize("NFKC", unescape(name)).casefold()
    clean = re.sub(r"주식회사|\(주\)", "", clean)
    return "".join(c for c in clean if c.isalnum())


class ReportTable(ListingTable):
    def handle_starttag(self, tag, attrs):
        super().handle_starttag("td" if tag == "th" else tag, attrs)

    def handle_endtag(self, tag):
        super().handle_endtag("td" if tag == "th" else tag)


def market_from_table(html, day):
    table = ReportTable()
    table.feed(html)
    found = set()
    for i, row in enumerate(table.rows):
        if not any("주권상장" in c and "여부" in c for c in row) or not any("일자" in c for c in row):
            continue
        for cells in table.rows[i + 1:i + 4]:
            for j, cell in enumerate(cells[:-1]):
                board = MARKET_NAMES.get(canonical(cell))
                match = re.fullmatch(r"\s*(\d{4})\D+(\d{1,2})\D+(\d{1,2})[^\d]*", cells[j + 1])
                if board and match:
                    try:
                        if date(*map(int, match.groups())) <= day:
                            found.add(board)
                    except ValueError:
                        pass
    return next(iter(found)) if len(found) == 1 else None


def dart_market(row, member, day, cache, *, offline=False):
    receipt = row["base"]["receipt"]
    if offline and any(not (cache / f"dart-{stem}{receipt}.html").is_file() for stem in ("", "about-")):
        return None, "originalUnavailable"
    try:
        raw = get(f"{DART_URL}/dsaf001/main.do?rcpNo={receipt}", cache, f"dart-{receipt}.html")
        html = raw.decode("utf-8")
        title = re.search(r"<title>([^/<>]+)\s*/", html)
        if not title or f"openCorpInfoNew('{row['corp']}'" not in html or canonical(title[1]) != canonical(member[0]):
            return None, "issuerIdentityUnconfirmed"
        section = SECTION.search(html)
        if not section:
            return None, "issuerSectionMissing"
        fields = dict(re.findall(r"node\d+\['(\w+)'\]\s*=\s*\"(\d+)\"", section["fields"]))
        if not NEEDED <= fields.keys() or fields["rcpNo"] != receipt:
            return None, "issuerSectionMissing"
        query = {k: fields[k] for k in sorted(NEEDED)} | {"dtd": section["dtd"]}
        doc = get(f"{DART_URL}/report/viewer.do?" + urlencode(query), cache, f"dart-about-{receipt}.html")
        board = market_from_table(doc.decode("utf-8"), day)
        return (board, "verified") if board else (None, "marketNotExplicitInFiling")
    except (URLError, OSError, ValueError):
        return None, "originalUnavailable"


def attach(row, members, day, cache, *, cached_only):
    hits = members.get(row["code"], [])
    if len(hits) != 1:
        return None, None, "wicsMemberMissing" if not hits else "wicsMembershipAmbiguous"
    member = hits[0]
    classified = row | {"industry": member[1], "industrySource": "WICS_DATED"}
    manual = MANUAL_BOARD.get((row["corp"], row["code"], row["base"]["receipt"]))
    board, reason = (manual[0], "verified") if manual and canonical(row["name"]) == canonical(member[0]) else (
        dart_market(row, member, day, cache, offline=cached_only))
    if reason == "issuerIdentityUnconfirmed" or (not board and canonical(row["name"]) != canonical(member[0])):
        return None, None, "issuerIdentityUnconfirmed"
    if not board:
        return None, classified, reason
    confirmed = classified | {"market": board}
    return confirmed, confirmed, "verified"


def summarize(rows, ratio=Fraction(2)):
    matched = compare(rows, ratio)
    return {"equalQuota": matched, "includingAbstentions": expanded_selection(rows, ratio)}


def study(paths, cache, *, cached_only=False):
    reports, verified, provisional = [], [], []
    controls = {}
    cache.mkdir(parents=True, exist_ok=True)
    for path in paths:
        data = path.read_bytes()
        cohort = json.loads(data)
        rows, _ = cohort_rows(cohort)
        day = previous_weekday(date.fromisoformat(cohort["cutoff"]))
        members, records = defaultdict(list), []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for items, metadata in pool.map(lambda code: constituents(day, code, cache), MIDDLE):
                records.append(metadata)
                for item in items:
                    members[item["CMP_CD"]].append((item["CMP_KOR"], item["IDX_CD"]))
        if sum(r["rows"] > 0 for r in records) < 20:
            raise ValueError(f"Too few dated WICS sector responses: {day}")
        controls[day.isoformat()] = [sector for _, sector in members.get("005290", [])]
        print(f"{day}: checking filing identities and contemporaneous trading boards for {sum(r['code'] in members for r in rows)} candidates", flush=True)
        with ThreadPoolExecutor(max_workers=5) as pool:
            decisions = list(pool.map(lambda row: attach(row, members, day, cache, cached_only=cached_only), rows))
        kept = [r for r, _, _ in decisions if r is not None]
        pool = [r for _, r, _ in decisions if r is not None]
        report = {"cutoff": cohort["cutoff"], "wicsSession": day.isoformat(), "cohortSha256": sha256(data).hexdigest(),
                  "filingRows": len(rows), "reasonCounts": dict(Counter(reason for _, _, reason in decisions)),
                  "datedIndustryMatched": len(pool), "confirmedBoard": len(kept),
                  "marketCorrections": sum(a is not None and a["market"] != b["market"] for (a, _, _), b in zip(decisions, rows, strict=True)),
                  "verifiedGrowthWinners": sum(bool(o and o["hit"]) for o in map(outcome, kept)),
                  "wicsResponses": records}
        reports.append(report)
        verified.extend(kept)
        provisional.extend(pool)
        print(json.dumps({k: v for k, v in report.items() if k != "wicsResponses"}), flush=True)
    if not provisional:
        raise ValueError("No issuer identities matched the dated WICS")
    return {"mode": "datedWicsResearchOnly", "executionEnabled": False, "pricePerformanceMeasured": False,
            "filingSourceRun": SOURCE, "wicsSource": "https://www.wiseindex.com/About/WICS", "inputs": reports,
            "manualDartBoardChecks": [url for _, url in MANUAL_BOARD.values()],
            "datedClassificationControl": {"notice": "https://www.wiseindex.com/konannas/2020/20200605/%5BFnGuide%5D%20WICS%20%EC%97%85%EC%A2%85%EB%B3%80%EA%B2%BD%20%EB%AA%A9%EB%A1%9D.pdf",
                                          "matchesKnownChange": controls.get("2019-11-20") == ["G4520"] and controls.get("2021-11-19") == ["G4530"]},
            "strictDatedMarket": summarize(verified) if verified else None,
            "provisionalMarketGrouping": summarize(provisional),
            "withoutMarketGrouping": summarize([r | {"market": "Y"} for r in provisional]),
            "provisionalSizeSensitivity": [summarize(provisional, Fraction(3, 2)), summarize(provisional, Fraction(3))],
            "provisionalIssuerSensitivity": summarize(earlier_issuer_rows(provisional))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohorts", nargs="+", type=Path)
    parser.add_argument("--cache", required=True, type=Path, help="Store source material outside the public checkout")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cached-dart-only", action="store_true", help="Do not retry public originals; report missing market evidence separately")
    args = parser.parse_args()
    result = study(args.cohorts, args.cache, cached_only=args.cached_dart_only)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(json.dumps(result["provisionalMarketGrouping"]["equalQuota"]["methods"], ensure_ascii=False))


if __name__ == "__main__":
    main()
