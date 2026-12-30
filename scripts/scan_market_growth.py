"""Find new growth candidates independently of the researched watchlist."""

import concurrent.futures
import argparse
import datetime as dt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

import growth_selection_audit as audit
import growth_observation_lanes as observation
import growth_industry_archive as industry_archive
import growth_market_peer_snapshot as market_peer_reference


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "market-growth-scan.json"
KST = dt.timezone(dt.timedelta(hours=9))
MARKETS = {"KOSPI": "stockMkt", "KOSDAQ": "kosdaqMkt"}
DART = "https://opendart.fss.or.kr/api"
DART_ENGLISH = "https://engopendart.fss.or.kr/engapi"
KIND = "https://kind.krx.co.kr/corpgeneral/corpList.do"
NAVER = "https://m.stock.naver.com/api/stocks/marketValue"
BATCH_SIZE = 20
PAGE_SIZE = 100
RESULT_LIMIT = 20
MIN_GROWTH = 10
MIN_MARGIN = 10
MAX_MARGIN_DROP = -5
HIGH_MARGIN = 15
MIN_PROFIT_GROWTH = 10
HIGH_SALES_GROWTH = 20
MIN_MARGIN_IMPROVEMENT = 2
TRACKS = {
    "verified": ("성장·수익성 확인형", "최근 연간·누적 매출 증가율과 영업·순이익률 각각 10% 이상. 영업이익률 하락 5%p 미만."),
    "profitLed": ("고마진·이익 성장형", "최근 연간·누적 매출 증가, 영업이익률 15%·순이익률 10% 이상. 최근 영업이익 증가율 10% 이상이면서 매출 증가율보다 높고, 영업이익률 하락 5%p 미만."),
    "salesImproving": ("고매출 성장 · 마진 개선 확인", "최근 연간 매출 증가율 10%·누적 20% 이상. 이익률 10% 기준에는 못 미치지만 최근 영업·순이익 흑자 및 영업이익률 2%p 이상 개선."),
    "salesWatch": ("고매출 성장 · 마진 확인 대기", "최근 연간 매출 증가율 10%·누적 20% 이상. 이익률 10% 기준 미달이고 개선 확인 조건에도 미달. 영업이익률 하락 5%p 이상은 제외."),
}
CODE = re.compile(r"[0-9A-Z]{6}")
RECEIPT = re.compile(r"\d{14}")
CORP_CODE = re.compile(r"\d{8}")


def fetch(url, params=None, *, attempts=2, timeout=18):
    address = url + ("?" + urlencode(params) if params else "")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        # Use the same Node HTTPS client as the existing DART tracking job.
        # The address can contain a secret, so pass it through stdin.
        for attempt in range(attempts):
            try:
                result = subprocess.run(
                    ["node", str(ROOT / "scripts/fetch-market-scan-source.js")],
                    input=json.dumps({"url": address, "timeoutMs": timeout * 1000}).encode(),
                    capture_output=True, timeout=timeout + 4, check=False,
                )
            except subprocess.TimeoutExpired:
                result = None
            if result and result.returncode == 0:
                return result.stdout
            if result and result.returncode == 1:
                status = result.stderr.decode().strip()
                if status not in ("429", "500", "502", "503", "504") or attempt == attempts - 1:
                    raise RuntimeError(f"{urlsplit(url).path}: HTTP {status}")
            if attempt < attempts - 1:
                time.sleep(1)
        raise RuntimeError(f"{urlsplit(url).path}: connection failed")
    request = Request(address,
                      headers={"User-Agent": "growth-stock-dashboard/1.0"})
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                raise RuntimeError(f"{urlsplit(url).path}: HTTP {error.code}") from None
        except (URLError, TimeoutError):
            if attempt == attempts - 1:
                raise RuntimeError(f"{urlsplit(url).path}: connection failed") from None
        time.sleep(1 + attempt)


def parallel(fn, args, workers=4):
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = [pool.submit(fn, arg) for arg in args]
        done, pending = concurrent.futures.wait(jobs, return_when=concurrent.futures.FIRST_EXCEPTION)
        for job in done:
            if job.exception() is not None:
                for task in pending:
                    task.cancel()
                job.result()
        return [job.result() for job in jobs]


class ListingTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag == "td" and self.row is not None:
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def kind_html(raw):
    """KIND serves an HTML table as an Excel download. Never replace broken characters."""
    lead = raw[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if not lead.startswith((b"<html", b"<!doctype html", b"<table")):
        reason = "zip" if raw.startswith(b"PK") else "notHtml"
        raise RuntimeError("unexpectedPayload:" + reason)
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp949"), "cp949"


def kind_failure(exc):
    if isinstance(exc, UnicodeDecodeError):
        return {"cause":"decode","encoding":exc.encoding,"offset":exc.start}
    if isinstance(exc, HTTPError):
        return {"cause":"http","status":exc.code}
    if isinstance(exc, RuntimeError):
        status=re.search(r"HTTP (\d{3})$",str(exc))
        if status:
            return {"cause":"http","status":int(status[1])}
        if re.fullmatch(r"unexpectedPayload:[A-Za-z]+",str(exc)):
            return {"cause":str(exc)}
        coverage=re.fullmatch(r"unexpectedPayload:coverage:(KOSPI|KOSDAQ) (\d+)",str(exc))
        if coverage:
            return {"cause":"lowCoverage","count":int(coverage[2])}
        if isinstance(exc.__cause__,URLError):
            return {"cause":type(exc.__cause__.reason).__name__}
        if "connection failed" in str(exc):
            return {"cause":"connectionFailed"}
    return {"cause":type(exc).__name__}


def listings(market):
    params={"method":"download","marketType":MARKETS[market]}
    # Use the same official list on a different HTTP client before giving up.
    for attempt in (1,2):
        diag={"stage":"kindListings","market":market,"attempt":attempt,
              "client":"node" if os.environ.get("GITHUB_ACTIONS")=="true" and attempt==1 else "urllib"}
        try:
            if attempt==1:
                raw=fetch(KIND,params)
            else:
                request=Request(KIND+"?"+urlencode(params), headers={
                    "User-Agent":"Mozilla/5.0","Accept":"text/html,application/vnd.ms-excel,*/*",
                    "Referer":KIND+"?method=loadInitPage","Cache-Control":"no-cache"})
                with urlopen(request,timeout=14) as response:
                    if urlsplit(response.geturl()).hostname!=urlsplit(KIND).hostname:
                        raise RuntimeError("unexpectedPayload:redirect")
                    raw=response.read(8000001)
            if not isinstance(raw,bytes):
                raise RuntimeError("unexpectedPayload:nonBinary")
            diag.update(bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest()[:16],
                        utf8Bom=raw.startswith(b"\xef\xbb\xbf"))
            if len(raw)>8000000:
                raise RuntimeError("unexpectedPayload:size")
            if not raw.strip():
                raise RuntimeError("unexpectedPayload:empty")
            html,codec=kind_html(raw)
            diag.update(encoding=codec,htmlTable="<table" in html.lower())
            parsed=read_kind_table(market,html)
            print(json.dumps(diag|{"status":"verified","count":len(parsed)}),flush=True)
            return parsed
        except (RuntimeError,UnicodeError,OSError,URLError) as exc:
            print(json.dumps(diag|kind_failure(exc)|{"status":"failed"}),flush=True)
            if attempt==2:
                raise RuntimeError(f"KIND roster not verified: {market}") from None
            time.sleep(1)


def read_kind_table(market,html):
    table = ListingTable()
    table.feed(html)
    rows = {}
    for row in table.rows:
        if len(row) < 7 or not CODE.fullmatch(row[2]):
            continue
        name, _, code, industry, _, _, fiscal_month = row[:7]
        if (row[1] != {"KOSPI":"유가","KOSDAQ":"코스닥"}[market] or code in rows or
                not name or not industry or not fiscal_month):
            raise RuntimeError("unexpectedPayload:identityOrColumns")
        excluded = "결산월 다름" if fiscal_month.replace(" ", "") != "12월" else (
            "금융·지주·스팩 등" if re.search(r"스팩|기업인수목적|리츠", name) or
            re.search(r"은행|보험|금융|신탁업", industry) else None)
        rows[code] = {"code": code, "name": name, "industry": industry, "market": market, "excluded": excluded}
    if len(rows) < (650 if market == "KOSPI" else 1400):
        raise RuntimeError(f"unexpectedPayload:coverage:{market} {len(rows)}")
    return rows


def try_kind():
    try:
        return dict(zip(MARKETS, parallel(listings, list(MARKETS), workers=2)))
    except (RuntimeError, UnicodeError) as error:
        print(f"KIND unavailable: {error}.", flush=True)
        return None


def listed_from_quotes(quote_sets, mappings):
    markets = {}
    for market, quotes in zip(MARKETS, quote_sets):
        rows = {}
        for code, quote in quotes.items():
            name = str(quote.get("stockName") or "").strip()
            if code not in mappings or not name:
                continue
            excluded = "금융·지주·스팩 등" if re.search(r"스팩|기업인수목적|리츠", name) else None
            rows[code] = {"code": code, "name": name, "industry": None, "market": market, "excluded": excluded}
        if len(rows) < (650 if market == "KOSPI" else 1400):
            raise RuntimeError(f"Listed issuer cross-check unexpectedly low: {market} {len(rows)}")
        markets[market] = rows
    return markets


def verify_issuer(code, key):
    data = json.loads(fetch(DART + "/company.json", {"crtfc_key": key, "corp_code": code}))
    if data.get("status") != "000":
        return None
    month, industry = str(data.get("acc_mt", "")), str(data.get("induty_code", ""))
    if not month.isdigit() or not industry.isdigit():
        return None
    return month == "12" and not industry.startswith(("64", "65", "66"))


def dart_codes(key):
    for base in (DART, DART_ENGLISH):
        try:
            raw = fetch(base + "/corpCode.xml", {"crtfc_key": key})
            with ZipFile(io.BytesIO(raw)) as archive:
                member, = [name for name in archive.namelist() if name.upper().endswith("CORPCODE.XML")]
                root = ET.fromstring(archive.read(member))
            codes = {item.findtext("stock_code", "").strip(): item.findtext("corp_code", "").strip()
                     for item in root.findall("list") if CODE.fullmatch(item.findtext("stock_code", "").strip())}
            if len(codes) >= 2000:
                return codes
            raise ValueError("Incomplete issuer mapping")
        except (RuntimeError, ValueError, BadZipFile, ET.ParseError) as error:
            print(f"OpenDART issuer map unavailable at {urlsplit(base).hostname}: {type(error).__name__}", flush=True)
    raise RuntimeError("Both official OpenDART identifier endpoints are unavailable")


def filing_codes(key, annual_year, interim, today):
    year = annual_year + 1
    windows = [(dt.date(year, 2, 1), dt.date(year, 4, 30), "A001")]
    if interim:
        year, code, _ = interim
        month = {"11013": 5, "11012": 8, "11014": 11}[code]
        windows.append((dt.date(year, month, 1), dt.date(year, month + 1, 15), "A002" if code == "11012" else "A003"))

    def collect(args):
        market, (begin, end, filing_type) = args

        def page(page_no):
            payload = json.loads(fetch(DART + "/list.json", {
                "crtfc_key": key, "bgn_de": begin.strftime("%Y%m%d"), "end_de": min(end, today).strftime("%Y%m%d"),
                "corp_cls": market, "pblntf_detail_ty": filing_type, "page_count": 100, "page_no": page_no,
            }))
            if payload.get("status") == "013":
                return {"total_page": 0, "list": []}
            if payload.get("status") != "000" or not isinstance(payload.get("list"), list):
                raise RuntimeError(f"OpenDART filing index failed: {payload.get('status')}")
            return payload

        first = page(1)
        total_pages = int(first.get("total_page", 0))
        if not 0 <= total_pages <= 90:
            raise RuntimeError(f"Unexpected OpenDART filing page count: {total_pages}")
        pages = [first, *parallel(page, range(2, total_pages + 1))]
        return [row for item in pages for row in item["list"]]

    tasks = [(market, window) for market in ("Y", "K") for window in windows]
    filings = [row for batch in parallel(collect, tasks, workers=2) for row in batch]
    codes = {}
    for row in sorted(filings, key=lambda filing: filing.get("rcept_dt", "")):
        ticker, corporate = row.get("stock_code") or "", row.get("corp_code") or ""
        if CODE.fullmatch(ticker) and CORP_CODE.fullmatch(corporate):
            codes[ticker] = corporate
    if len(codes) < 2000:
        raise RuntimeError(f"OpenDART filing-based company map incomplete: {len(codes)}")
    return codes


def period_plan(day):
    md = day.month * 100 + day.day
    if md >= 1116:
        return day.year - 1, (day.year, "11014", "Q3")
    if md >= 816:
        return day.year - 1, (day.year, "11012", "H1")
    if md >= 516:
        return day.year - 1, (day.year, "11013", "Q1")
    if md >= 401:
        return day.year - 1, None
    return day.year - 2, (day.year - 1, "11014", "Q3")


def number(value):
    try:
        parsed = float(str(value).replace(",", "").strip())
        return parsed if math.isfinite(parsed) else None
    except ValueError:
        return None


ACCOUNTS = {
    "매출액": "sales", "수익(매출액)": "sales", "영업수익": "sales",
    "영업이익": "operating", "영업이익(손실)": "operating",
    "당기순이익": "net", "당기순이익(손실)": "net", "분기순이익": "net", "반기순이익": "net",
    "부채총계": "debt", "자본총계": "equity",
}
FLOW = ("sales", "operating", "net")


def accounts_by_company(rows):
    by_company = defaultdict(dict)
    for row in rows:
        label = ACCOUNTS.get(str(row.get("account_nm", "")).replace(" ", ""))
        code, scope, receipt = (row.get(field, "") for field in ("stock_code", "fs_div", "rcept_no"))
        if (not label or not CODE.fullmatch(code) or scope not in ("CFS", "OFS")
                or row.get("currency") != "KRW" or not RECEIPT.fullmatch(receipt)
                or row.get("sj_div") != ("IS" if label in FLOW else "BS")):
            continue
        record = by_company[code].setdefault((scope, receipt), {})
        record.setdefault(label, row)
    return by_company


def fetch_financials(key, codes, year, report, *, bounded=False):
    batches = [codes[i:i + BATCH_SIZE] for i in range(0, len(codes), BATCH_SIZE)]

    def batch(corp_codes):
        try:
            data = json.loads(fetch(DART + "/fnlttMultiAcnt.json", {
                "crtfc_key": key, "corp_code": ",".join(corp_codes), "bsns_year": year, "reprt_code": report,
            }, attempts=1 if bounded or len(corp_codes) > 5 else 2, timeout=8 if bounded else 15))
        except RuntimeError as error:
            if bounded or len(corp_codes) <= 5 or "connection failed" not in str(error):
                raise
            midpoint = len(corp_codes) // 2
            return batch(corp_codes[:midpoint]) + batch(corp_codes[midpoint:])
        if data.get("status") == "013":
            return []
        if data.get("status") != "000" or not isinstance(data.get("list"), list):
            raise RuntimeError(f"OpenDART financial batch failed: {data.get('status')}")
        return data["list"]

    return accounts_by_company(row for rows in parallel(batch, batches, workers=8) for row in rows)


def divide(numerator, denominator):
    return numerator / denominator * 100 if numerator is not None and denominator is not None and denominator > 0 else None


def growth(current, prior):
    return divide(current - prior, prior) if current is not None and prior is not None else None


def annual_statement(records, scope):
    for (basis, receipt), a in sorted(records.items(), reverse=True):
        if basis != scope or not set(FLOW).issubset(a):
            continue
        sales, op, net = (number(a[account].get("thstrm_amount")) for account in FLOW)
        prior = number(a["sales"].get("frmtrm_amount"))
        older = number(a["sales"].get("bfefrmtrm_amount"))
        values = (growth(sales, prior), growth(prior, older), divide(op, sales), divide(net, sales))
        if all(value is not None for value in values):
            prior_op = number(a["operating"].get("frmtrm_amount"))
            return {"receipt": receipt, "net": net, "values": values,
                    "priorOpMargin": divide(prior_op, prior), "opGrowth": growth(op, prior_op),
                    "debtRatio": divide(number(a.get("debt", {}).get("thstrm_amount")), number(a.get("equity", {}).get("thstrm_amount")))}
    return None


def interim_statement(records, scope, report):
    for (basis, receipt), a in sorted(records.items(), reverse=True):
        if basis != scope or not set(FLOW).issubset(a):
            continue
        fields = ("thstrm_amount", "frmtrm_amount") if report == "11013" else ("thstrm_add_amount", "frmtrm_add_amount")
        sales, op, net = (number(a[account].get(fields[0])) for account in FLOW)
        prior = number(a["sales"].get(fields[1]))
        prior_op = number(a["operating"].get(fields[1]))
        op_margin, prior_margin = divide(op, sales), divide(prior_op, prior)
        values = (growth(sales, prior), op_margin, divide(net, sales), prior_margin)
        if all(value is not None for value in values):
            return {"receipt": receipt, "values": values, "opGrowth": growth(op, prior_op),
                    "debtRatio": divide(number(a.get("debt", {}).get("thstrm_amount")), number(a.get("equity", {}).get("thstrm_amount")))}
    return None


def passes_annual_screen(sales_growth, preceding_growth, op_margin, net_margin):
    if preceding_growth <= 0:
        return False
    return sales_growth >= MIN_GROWTH or (sales_growth > 0 and op_margin >= HIGH_MARGIN and net_margin >= MIN_MARGIN)


def annual_prefilter(annual):
    # Use consolidated statements whenever the relevant rows exist. Do not
    # rescue a failing consolidated company with a better separate statement.
    scope = "CFS" if any(basis == "CFS" for basis, _ in annual) else "OFS"
    yearly = annual_statement(annual, scope)
    if not yearly:
        return "annualMissing", None
    sales_growth, preceding_growth, op_margin, net_margin = yearly["values"]
    if not passes_annual_screen(sales_growth, preceding_growth, op_margin, net_margin):
        return "annualFail", None
    return scope, yearly


def ranking_baseline(facts, annual, quarterly, period, annual_year):
    scope, receipt = facts["scope"], facts["recentReceipt"]
    accounts = (quarterly if period else annual).get((scope, receipt), {})
    field = "thstrm_add_amount" if period and period[1] != "11013" else "thstrm_amount"
    values = {}
    for key, account in (("salesWon", "sales"), ("operatingWon", "operating")):
        raw = str(accounts.get(account, {}).get(field, "")).strip()
        if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)", raw) or int(raw.replace(",", "")) <= 0:
            return None
        values[key] = int(raw.replace(",", ""))
    year, kind = (period[0], period[2]) if period else (annual_year, "FY")
    month, day = {"Q1": (3, 31), "H1": (6, 30), "Q3": (9, 30), "FY": (12, 31)}[kind]
    return {"scope": scope, "receipt": receipt, "periodEnd": dt.date(year, month, day).isoformat(),
            "source": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}"} | values


def financial_track(sales_growth, op_margin, net_margin, recent_growth, recent_op, recent_net, margin_delta, op_growth):
    if margin_delta <= MAX_MARGIN_DROP:
        return None
    if min(sales_growth, recent_growth) >= MIN_GROWTH and min(op_margin, net_margin, recent_op, recent_net) >= MIN_MARGIN:
        return "verified"
    if (recent_growth > 0 and min(op_margin, recent_op) >= HIGH_MARGIN and min(net_margin, recent_net) >= MIN_MARGIN
            and op_growth is not None and op_growth >= MIN_PROFIT_GROWTH and op_growth > recent_growth):
        return "profitLed"
    if sales_growth >= MIN_GROWTH and recent_growth >= HIGH_SALES_GROWTH:
        return "salesImproving" if margin_delta >= MIN_MARGIN_IMPROVEMENT and min(recent_op, recent_net) > 0 else "salesWatch"
    return None


def financial_screen(annual, interim, report):
    scope, yearly = annual_prefilter(annual)
    if not yearly:
        return scope, None
    sales_growth, preceding_growth, op_margin, net_margin = yearly["values"]
    current = interim_statement(interim, scope, report) if report else {
        "receipt": yearly["receipt"], "values": (sales_growth, op_margin, net_margin, yearly["priorOpMargin"]),
        "debtRatio": yearly["debtRatio"], "opGrowth": yearly["opGrowth"],
    }
    if not current or current["values"][-1] is None:
        return "recentMissing", None
    recent_growth, recent_op, recent_net, prior_margin = current["values"]
    margin_delta = recent_op - prior_margin
    op_growth = current["opGrowth"]
    track = financial_track(sales_growth, op_margin, net_margin, recent_growth, recent_op, recent_net, margin_delta, op_growth)
    if track is None:
        return "recentFail", None
    return "financialPass", {
        "track": track,
        "scope": scope, "annualReceipt": yearly["receipt"], "recentReceipt": current["receipt"],
        "annualGrowth": sales_growth, "priorAnnualGrowth": preceding_growth,
        "annualOperatingMargin": op_margin, "annualNetMargin": net_margin,
        "recentGrowth": recent_growth, "recentOperatingMargin": recent_op, "recentNetMargin": recent_net,
        "marginDelta": margin_delta, "recentOperatingGrowth": op_growth, "debtRatio": current["debtRatio"],
        "annualTotalNet": yearly["net"],
    }


def market_prices(market, expected_codes=None):
    def page(i):
        result = json.loads(fetch(f"{NAVER}/{market}", {"page": i, "pageSize": PAGE_SIZE}))
        if result.get("stockListCategoryType") != market or result.get("page") != i or not isinstance(result.get("stocks"), list):
            raise RuntimeError(f"Npay market page shape changed: {market} {i}")
        return result

    first = page(1)
    total = first.get("totalCount")
    if not isinstance(total, int) or not 0 < total < 8000:
        raise RuntimeError(f"Npay market count invalid: {market}")
    pages = [first, *parallel(page, range(2, math.ceil(total / PAGE_SIZE) + 1))]
    quotes = {row["itemCode"]: row for block in pages for row in block["stocks"]
              if CODE.fullmatch(row.get("itemCode") or "") and (expected_codes is None or row["itemCode"] in expected_codes)}
    if expected_codes is not None and len(quotes) < len(expected_codes) * 0.85:
        raise RuntimeError(f"Npay coverage unexpectedly low: {market} {len(quotes)}/{len(expected_codes)}")
    if expected_codes is None and len(quotes) < total * 0.85:
        raise RuntimeError(f"Npay page coverage unexpectedly low: {market} {len(quotes)}/{total}")
    return quotes


def price_candidate(facts, quote, now):
    if not quote or quote.get("tradableStatus") != "tradable":
        return None
    price, market_cap, volume = (number(quote.get(field)) for field in ("closePriceRaw", "marketValueRaw", "accumulatedTradingVolumeRaw"))
    traded = quote.get("localTradedAt")
    try:
        age = now.date() - dt.datetime.fromisoformat(traded).astimezone(KST).date()
    except (TypeError, ValueError):
        return None
    if not (price and price > 0 and market_cap and market_cap > 0 and volume and volume > 0 and 0 <= age.days <= 7):
        return None
    per = market_cap / facts["annualTotalNet"] if facts["annualTotalNet"] > 0 else None

    def factor(value, cap):
        return max(0, min(value / cap, 1))

    track = facts.get("track", "verified")
    value = min(15 / per, 1) if per else 0
    if track == "profitLed":
        score = (35 * factor(facts["recentOperatingGrowth"], 30) + 25 * factor(facts["recentOperatingMargin"], 30)
                 + 15 * factor(facts["recentNetMargin"], 25) + 10 * factor(facts["recentGrowth"], 15) + 15 * value)
    elif track in ("salesImproving", "salesWatch"):
        score = (35 * factor(facts["recentGrowth"], 60) + 20 * factor(facts["annualGrowth"], 40)
                 + 30 * factor(facts["marginDelta"] + 5, 12) + 15 * factor(facts["recentOperatingMargin"], 15))
    else:
        score = 30 * factor(facts["recentGrowth"], 40) + 25 * factor(facts["annualGrowth"], 40) + (
            20 * factor(facts["recentOperatingMargin"], 30) + 10 * factor(facts["recentNetMargin"], 25)) + 15 * value
    return {"price": int(price), "marketCap": int(market_cap), "priceTime": traded,
            "annualPer": round(per, 1) if per is not None else None, "score": round(score, 2)}


def ranked_tracks(qualified, previous):
    by_track = defaultdict(list)
    for row in qualified:
        by_track[row["track"]].append(row)
    results = {}
    for track, (label, criteria) in TRACKS.items():
        rows = sorted(by_track[track], key=lambda row: (-row["score"], -row["marketCap"], row["code"])
                      if track.startswith("sales") else (-row["score"], row["annualPer"], -row["marketCap"], row["code"]))
        prior_track = previous.get("tracks", {}).get(track)
        if prior_track is None and track == "verified" and previous.get("updatedAt"):
            prior_track = previous
        former = {row["code"]: row["name"] for row in (prior_track or {}).get("items", [])}
        items = [{"rank": i, **row, "newInTop": row["code"] not in former} for i, row in enumerate(rows[:RESULT_LIMIT], 1)]
        current_codes = {row["code"] for row in items}
        results[track] = {
            "label": label, "criteria": criteria, "qualified": len(rows), "items": items,
            "outsideWatchlist": sum(not row["inWatchlist"] for row in items),
            "previousRun": previous.get("updatedAt") if prior_track is not None else None,
            "removed": [name for code, name in former.items() if code not in current_codes],
        }
    return results


def publish_observations(path, eligible, mappings, annuals, quarterly, annual_year, interim, now, key):
    try:
        previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        stamp = previous.get("scanAt")
        if isinstance(stamp, str) and stamp[:10] >= now.date().isoformat():
            print(json.dumps({"stage": "observationLanes", "status": "alreadyFrozen"}), flush=True)
            return
        report = observation.collect(eligible, mappings, annuals, quarterly, annual_year, interim, now, previous,
                                     lambda codes, year, form: fetch_financials(key, codes, year, form, bounded=True), financial_screen)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temp = Path(file.name)
            json.dump(report, file, ensure_ascii=False, separators=(",", ":"))
            file.write("\n")
        temp.replace(path)
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(json.dumps({"stage": "observationLanes", "status": "unavailable", "failureType": type(error).__name__}), flush=True)
    else:
        print(json.dumps({"stage": "observationLanes", "slotsPerRoute": report["slotsPerRoute"],
                          "executionEnabled": False, **report["coverage"]}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true", help="Verify upstreams without publishing or scanning the full market")
    parser.add_argument("--probe-peer-basis", action="store_true", help="Verify a small annual peer input sample without publishing")
    parser.add_argument("--audit-output", type=Path, help="Record every screening decision separately from the dashboard")
    parser.add_argument("--observation-output", type=Path, help="Record an independent matched research sample")
    parser.add_argument("--industry-archive", type=Path, help="Archive the actual KIND industry observation date")
    parser.add_argument("--industry-only", action="store_true", help="Collect current industry evidence without a market scan")
    args = parser.parse_args()
    if args.probe_peer_basis and (args.probe or args.audit_output or args.observation_output or args.industry_archive or args.industry_only):
        parser.error("--probe-peer-basis is read-only and cannot be combined with publishing modes")
    if args.industry_only and (not args.industry_archive or args.probe or args.audit_output or args.observation_output):
        parser.error("--industry-only requires only --industry-archive")
    if args.probe and args.industry_archive:
        parser.error("--probe does not archive industry classifications")
    if args.audit_output and (args.probe or args.audit_output.resolve() == OUTPUT.resolve()):
        parser.error("--audit-output requires a full scan and a separate path")
    if args.observation_output and (args.probe or args.observation_output.resolve() in
                                    {p.resolve() for p in (OUTPUT, args.audit_output) if p is not None}):
        parser.error("--observation-output requires a full scan and a separate path")
    key = os.environ.get("DART_API_KEY") or os.environ.get("OPENDART_API_KEY")
    if not key:
        raise SystemExit("DART_API_KEY is required; prior scan is unchanged.")
    now = dt.datetime.now(KST)
    annual_year, interim = period_plan(now.date())
    if args.probe_peer_basis:
        sample = {"000660": "00164779", "005930": "00126380"}
        annual = fetch_financials(key, list(sample.values()), annual_year, "11011")
        market_rows = json.loads(fetch(f"{NAVER}/KOSPI", {"page": 1, "pageSize": PAGE_SIZE}))
        quotes = {r["itemCode"]: r for r in market_rows["stocks"] if r.get("itemCode") in sample}
        details = {code: {"annual": bool(market_peer_reference.annual_basis(code, corp, annual.get(code, {}), annual_year, now)),
                          "quote": bool(market_peer_reference.quote_basis(quotes.get(code), now))} for code, corp in sample.items()}
        print(json.dumps({"stage": "industryMultipleInputProbe", "executionEnabled": False, "inputs": details}), flush=True)
        if not all(all(v.values()) for v in details.values()):
            raise RuntimeError("The sample annual financial/quote basis could not be verified")
        return
    if args.probe:
        print("Checking OpenDART financial batch", flush=True)
        rows = fetch_financials(key, ["00164779", "00126380"], annual_year, "11011")
        print("Checking Npay market page", flush=True)
        quotes = json.loads(fetch(f"{NAVER}/KOSPI", {"page": 1, "pageSize": PAGE_SIZE}))
        if len(rows) < 2 or not quotes.get("stocks"):
            raise RuntimeError("Upstream sample has insufficient data")
        print(f"Upstream probe verified filings for {len(rows)} issuers and {len(quotes['stocks'])} quotes", flush=True)
        return
    print("Loading OpenDART identifiers", flush=True)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        mappings = filing_codes(key, annual_year, interim, now.date())
        mapping_source = "OpenDART 정기공시 검색"
    else:
        try:
            mappings = dart_codes(key)
            mapping_source = "OpenDART 회사코드"
        except RuntimeError:
            mappings = filing_codes(key, annual_year, interim, now.date())
            mapping_source = "OpenDART 정기공시 검색"
    print(f"Loaded {len(mappings)} OpenDART issuer identifiers", flush=True)
    print("Loading KIND market listings", flush=True)
    kind_started = dt.datetime.now(KST) if args.industry_archive else None
    markets = try_kind()
    used_kind = markets is not None
    if args.industry_archive:
        try:
            if not used_kind:
                raise ValueError("KIND unavailable; alternative quote feed cannot verify industry")
            report = industry_archive.freeze(markets, mappings, kind_started, dt.datetime.now(KST), mapping_source)
            status = industry_archive.save(args.industry_archive, report)
            details = {"snapshotSha256": report["snapshotSha256"], **report["coverage"]} if status == "archived" else {}
            print(json.dumps({"stage": "industryArchive", "status": status, "date": report["date"], **details}), flush=True)
        except (KeyError, OSError, TypeError, ValueError) as error:
            print(json.dumps({"stage": "industryArchive", "status": "unavailable", "reason": str(error)}), flush=True)
            if args.industry_only:
                raise
        if args.industry_only:
            return
    quote_sets = parallel(lambda market: market_prices(market, set(markets[market]) if used_kind else None), list(MARKETS), workers=2)
    if not used_kind:
        markets = listed_from_quotes(quote_sets, mappings)
    listings_by_code = {code: item for rows in markets.values() for code, item in rows.items()}
    quotes = {code: quote for market in quote_sets for code, quote in market.items()}
    watchlist = json.loads((ROOT / "data/growth-watchlist-20.json").read_text(encoding="utf-8"))
    known = {row["code"] for row in watchlist["targets"]}
    counts = Counter(item["excluded"] for item in listings_by_code.values() if item["excluded"])
    counts["dartMissing"] = sum(code not in mappings for code, row in listings_by_code.items() if not row["excluded"])
    eligible = {code: item for code, item in listings_by_code.items() if not item["excluded"] and code in mappings}
    observations = None
    if args.audit_output:
        observations = {c: {k: issuer[k] for k in ("name", "market", "industry")} | {
            "decision": "outOfScope" if issuer["excluded"] else "issuerUnmapped",
            "scopeExclusion": issuer["excluded"],
        } for c, issuer in listings_by_code.items()}
    print(f"Collecting {annual_year} audited filings for {len(eligible)} issuers", flush=True)
    annuals = fetch_financials(key, [mappings[code] for code in eligible], annual_year, "11011")
    if len(annuals.keys() & eligible.keys()) < len(eligible) * 0.65:
        raise RuntimeError(f"OpenDART annual coverage unexpectedly low: {len(annuals)}/{len(eligible)}")
    annual_pass = [code for code in eligible if annual_prefilter(annuals.get(code, {}))[1] is not None]
    print(f"Annual pass: {len(annual_pass)}. Collecting interim filings", flush=True)
    quarterly = fetch_financials(key, [mappings[code] for code in annual_pass], *interim[:2]) if interim and annual_pass else {}
    if interim and annual_pass and len(quarterly.keys() & set(annual_pass)) < len(annual_pass) * 0.6:
        raise RuntimeError("OpenDART interim coverage unexpectedly low")
    print(f"Loaded {len(quarterly)} interim records. Ranking issuers with verifiable prices", flush=True)
    qualified = []
    for code, issuer in eligible.items():
        status, facts = financial_screen(annuals.get(code, {}), quarterly.get(code, {}), interim[1] if interim else None)
        counts[status] += 1
        trace = observations[code] if observations is not None else None
        if trace is not None:
            trace.update(decision=status)
        if facts is None:
            continue
        quote = price_candidate(facts, quotes.get(code), now)
        if trace is not None:
            trace.update({k: facts[k] for k in ("track", "scope", "annualReceipt", "recentReceipt", "recentGrowth",
                                               "recentOperatingMargin")})
            trace.update(decision="qualified" if quote else "quoteMissing",
                         score=quote["score"] if quote else None)
            if quote:
                trace["rankBaseline"] = ranking_baseline(facts, annuals.get(code, {}), quarterly.get(code, {}),
                                                        interim, annual_year)
        if quote is None:
            counts["quoteMissing"] += 1
            continue
        rounded = {field: round(value, 2) if isinstance(value, float) else value for field, value in facts.items()}
        qualified.append({**{k: v for k, v in issuer.items() if k != "excluded"}, **rounded, **quote, "inWatchlist": code in known})
    if not used_kind:
        flags = parallel(lambda row: verify_issuer(mappings[row["code"]], key), qualified, workers=8)
        counts["issuerMissing"] = flags.count(None)
        counts["issuerExcluded"] = flags.count(False)
        if qualified and flags.count(None) > len(flags) * 0.25:
            raise RuntimeError("Too many issuers missing fiscal month or industry confirmation")
        if observations is not None:
            for row, flag in zip(qualified, flags):
                if not flag:
                    observations[row["code"]]["decision"] = "outOfScope" if flag is False else "issuerUnverified"
        qualified = [row for row, flag in zip(qualified, flags) if flag]
    previous = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    tracks = ranked_tracks(qualified, previous)
    verified = tracks["verified"]
    payload = {
        "updatedAt": now.isoformat(timespec="seconds"),
        "markets": {market: len(rows) for market, rows in markets.items()},
        "universeSource": "KRX KIND" if used_kind else "네이버 증권 시장 목록 × OpenDART 상장회사 코드",
        "mappingSource": mapping_source,
        "annualPeriod": f"{annual_year} FY", "recentPeriod": f"{interim[0]} {interim[2]} 누적" if interim else f"{annual_year} FY",
        "eligibleCount": len(eligible), "counts": dict(counts), "pricedPass": len(qualified),
        "outsideWatchlist": verified["outsideWatchlist"], "previousRun": verified["previousRun"],
        "removed": verified["removed"], "items": verified["items"], "tracks": tracks,
    }
    if observations is not None and used_kind:
        try:
            peer_reference, peer_rows = market_peer_reference.collect(eligible, mappings, annuals, quotes, annual_year, now)
            if peer_reference:
                payload["industryMultipleReference"] = {k: v for k, v in peer_reference.items() if k != "byCode"}
                for code, row in peer_rows.items():
                    observations[code]["annualPeerBasis"] = row
                    observations[code]["annualPeerReference"] = peer_reference["byCode"][code]
                print(json.dumps({"stage": "industryMultipleReference", "eligible": peer_reference["eligible"],
                                  "matched": peer_reference["matched"], "usedForValuation": False}), flush=True)
        except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
            print(json.dumps({"stage": "industryMultipleReference", "status": "unavailable"}), flush=True)
    if observations is not None:
        snapshot = audit.freeze(payload, observations, hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        args.audit_output.parent.mkdir(parents=True, exist_ok=True)
        args.audit_output.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n",
                                    encoding="utf-8")
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.observation_output:
        if used_kind:
            publish_observations(args.observation_output, eligible, mappings, annuals, quarterly, annual_year, interim, now, key)
        else:
            print(json.dumps({"stage": "observationLanes", "status": "kindIndustryUnavailable"}), flush=True)
    print(f"Listings: {sum(payload['markets'].values())}; DART batches targeted: {len(eligible)} companies; qualified: {len(qualified)}")
    for track, result in tracks.items():
        print(f"{track}: {result['qualified']} qualified, {len(result['items'])} selected, {result['outsideWatchlist']} outside watchlist")


if __name__ == "__main__":
    main()
