"""Extract contemporaneous listing-market evidence from official OpenDART originals."""

import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

from compare_growth_selection_matched import cohort_rows
from compare_growth_wics_archived import MARKET_NAMES, canonical, previous_weekday
from scan_market_growth import DART, fetch, parallel

sys.path.insert(0, str(Path(__file__).with_name("shadow")))
from growth_filing_notes import Blocks, text_bytes, unwrap


MODE = "historicalDartListingMarketEvidence"
SOURCE = "https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019003"
DATE_CELL = re.compile(r"\s*(\d{4})\D+(\d{1,2})\D+(\d{1,2})[^\d]*")
PART_II = re.compile(r"(?:II|Ⅱ|2)\s*[.．]\s*사업의\s*(?:내용|개요)")
MARKET_WORD = r"유가증권시장|코스피시장|코스피|코스닥시장|코스닥"
SELF = r"당사(?:의(?:발행)?(?:주식|주권))?(?:는|은)|회사(?:의(?:발행)?(?:주식|주권))?(?:는|은)"
PRESENT = re.compile(rf"(?:^|[.。;])(?:{SELF})(?:(?!당사|종속회사|계열회사|자회사|상장폐지|상장예정|[.。]).){{0,96}}?"
                     rf"(?P<market>{MARKET_WORD})(?:에|에서|에현재)(?:이미|정식으로)?"
                     r"(?:상장되어(?:있습니다|거래되고있습니다)|거래되고있습니다)")
ENDED = re.compile(r"상장폐지|이전상장예정|등록취소")


def cleaned(value):
    return re.sub(r"[\s\u200b\xa0]", "", value)


def listing_evidence(markup, day):
    parser = Blocks()
    parser.feed(markup)
    reports, sentence_markets = {}, set()
    headers = set()
    for kind, cells, table in parser.blocks:
        if kind == "heading" and PART_II.search(cells[0]):
            break
        if kind == "row" and any("주권상장" in cleaned(c) and "여부" in c for c in cells) and any("일자" in c for c in cells):
            headers.add(table)
            continue
        if kind == "row" and table in headers and not any(ENDED.search(cleaned(c)) for c in cells):
            for i, cell in enumerate(cells[:-1]):
                board = MARKET_NAMES.get(canonical(cell))
                if not board:
                    continue
                raw = DATE_CELL.fullmatch(cells[i + 1])
                if raw:
                    try:
                        listed = date(*map(int, raw.groups()))
                    except ValueError:
                        continue
                    if listed <= day:
                        reports[board] = listed.isoformat()
        if kind == "text" and not ENDED.search(cleaned(cells[0])):
            for match in PRESENT.finditer(cleaned(cells[0])):
                board = "K" if match["market"].startswith("코스닥") else "Y"
                sentence_markets.add(board)
    if len(reports) == 1:
        (board, listed), = reports.items()
        return {"market": board, "method": "issuerListingTable", "listedDate": listed}
    if not reports and len(sentence_markets) == 1:
        return {"market": next(iter(sentence_markets)), "method": "issuerExplicitCurrentlyListed"}
    return None


def collect_one(row, trading_day, key):
    receipt = row["base"]["receipt"]
    if receipt[:8] > trading_day.strftime("%Y%m%d"):
        return None, "afterTradingDay"
    try:
        raw = fetch(DART + "/document.xml", {"crtfc_key": key, "rcept_no": receipt}, timeout=12, attempts=1)
    except (OSError, RuntimeError):
        return None, "documentTransportUnavailable"
    api = re.search(rb"<status>\s*([0-9]{3})\s*</status>", raw[:1024]) if not raw.startswith(b"PK") else None
    if api:
        return None, "dartStatus" + api[1].decode("ascii")
    try:
        xml = unwrap(raw, receipt)
        text = text_bytes(xml)
        # Only the issuer overview, before the main business and financial sections, can attest listing status.
        chapter = re.search(r"<TITLE\b[^>]*>\s*(?:I|Ⅰ|1)\s*[.．]\s*회사의\s*개요\s*</TITLE\s*>", text, re.I)
        if not chapter:
            return None, "overviewHeadingUnconfirmed"
        evidence = listing_evidence(text[chapter.start():chapter.start() + 1_200_000], trading_day)
    except ValueError as exc:
        return None, str(exc)
    if not evidence:
        return None, "marketNotExplicitInOriginal"
    identity = {"corp": row["corp"], "code": row["code"], "receipt": receipt,
                "documentSha256": sha256(xml).hexdigest()}
    return identity | evidence, "verified"


def collect(path, key, limit):
    data = path.read_bytes()
    cohort = json.loads(data)
    rows, _ = cohort_rows(cohort)
    day = previous_weekday(date.fromisoformat(cohort["cutoff"]))
    # A limited trial is chosen before inspecting outcomes or ranks.
    rows.sort(key=lambda row: sha256(f"dart-market-sample|{cohort['year']}|{row['corp']}".encode()).digest())
    if limit:
        rows = rows[:limit]
    evidence, counts = {}, Counter()
    for i in range(0, len(rows), 30):
        batch = parallel(lambda row: collect_one(row, day, key), rows[i:i + 30], workers=4)
        for record, state in batch:
            counts[state] += 1
            if record:
                evidence[record["corp"]] = record
        print(json.dumps({"cohort": cohort["year"], "processed": sum(counts.values()), "statuses": dict(counts)}), flush=True)
        if counts["dartStatus020"] or counts["dartStatus010"] or counts["dartStatus011"] or counts["dartStatus012"]:
            raise RuntimeError("OpenDART permission or request limit reached; stop this run")
    return {"schema": 1, "mode": MODE, "executionEnabled": False, "source": SOURCE, "tradeDate": day.isoformat(),
            "cohortSha256": sha256(data).hexdigest(), "checked": len(rows), "statuses": dict(counts), "records": evidence}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cohort", type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--sample-limit", type=int)
    args = p.parse_args()
    if args.sample_limit is not None and args.sample_limit < 1:
        p.error("--sample-limit must be positive")
    key = os.getenv("DART_API_KEY") or os.getenv("OPENDART_API_KEY")
    if not key:
        p.error("OpenDART API credential unavailable")
    report = collect(args.cohort, key, args.sample_limit)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
