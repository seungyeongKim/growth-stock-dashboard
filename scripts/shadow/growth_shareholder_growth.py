"""Compare as-filed per-share earnings without inferring the share denominator."""

from datetime import date
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_filing_notes as notes
import growth_momentum as momentum
import growth_value_scenarios as scenarios


SEED = Path(__file__).resolve().parents[2]/"research/growth-shareholder-originals-2026-12-23.json"
LABEL = re.compile(r"(기본|희석)주당(?:분기순이익|반기순이익|순이익|이익|손익|순손실|손실)(?:\(손실\))?(?:\(단위[:：]원\))?(?:\(주[0-9,]+\))?")
HEADING = re.compile(r"(?:2|4)-[0-9]+\.(연결)?(?:포괄)?손익계산서(?:\(포괄손익계산서\))?")
PERIOD = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})부터(\d{4})\.(\d{2})\.(\d{2})까지")
KEYS = ("basic","diluted")
AMOUNTS=("quarterWon","ytdWon","comparisonQuarterWon","comparisonYtdWon")


def number(s):
    s=notes.compact(s)
    if re.fullmatch(r"\([0-9,]+\)",s):
        s="-"+s[1:-1]
    if not re.fullmatch(r"-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)",s):
        return None
    n=int(s.replace(",",""))
    return n if abs(n)<=scenarios.MAX_SAFE else None


def expected_dates(end):
    return [(date(y,1,1),end.replace(year=y)) for y in (end.year,end.year-1)]


def parse_statement(blocks,scope,end):
    """Require the actual scoped statement, dated columns and explicit won per share."""
    groups=[]; group=None
    for i,(kind,cells,table) in enumerate(blocks,1):
        values=[notes.compact(c) for c in cells]
        if kind=="heading" and len(values)==1:
            match=HEADING.fullmatch(values[0])
            if match and bool(match[1])==(scope=="CFS"):
                group={"dates":[],"unitWon":False,"tables":{}}
                groups.append(group)
            else:
                group=None
            continue
        if group is None or kind!="row":
            continue
        if len(values)==1:
            m=PERIOD.search(values[0])
            if m:
                try:
                    group["dates"].append((date(*map(int,m.groups()[:3])),date(*map(int,m.groups()[3:]))))
                except ValueError:
                    group["dates"].append(None)
            if re.fullmatch(r"\(단위[:：]원\)",values[0]):
                group["unitWon"]=True
        if table is not None:
            group["tables"].setdefault(table,[]).append((i,values))
    candidates=[]
    for g in groups:
        if g["dates"]!=expected_dates(end):
            continue
        for rows in g["tables"].values():
            headers=[i for i,v in rows if v==["3개월","누적","3개월","누적"]]
            if len(headers)!=1:
                continue
            entries={}
            for i,v in rows:
                if len(v)!=5 or i<=headers[0] or not (m:=LABEL.fullmatch(v[0])):
                    continue
                if not g["unitWon"] and not re.search(r"\(단위[:：]원\)",v[0]):
                    continue
                amounts=[number(k) for k in v[1:]]
                if any(n is None for n in amounts):
                    continue
                key="basic" if m[1]=="기본" else "diluted"
                entries.setdefault(key,[]).append({"sourceBlock":i,"caption":v[0],**dict(zip(AMOUNTS,amounts,strict=True))})
            if entries:
                candidates.append({k:r[0] for k,r in entries.items() if len(r)==1})
    return candidates[0] if len(candidates)==1 and candidates[0] else None


def read_report(raw,receipt,scope,period_end,observed):
    try:
        end=date.fromisoformat(period_end); filed=momentum.receipt_day(receipt); day=date.fromisoformat(observed)
        if scope not in {"CFS","OFS"} or (end.month,end.day) not in {(6,30),(9,30)} or not filed or not end<=filed<day:
            return None
        docs=(raw or {}).get("originalDocuments") or {}
        body=notes.verified_body(docs,receipt)
        parser=notes.Blocks(); parser.feed(notes.text_bytes(body)); parser.flush()
        if not (rows:=parse_statement(parser.blocks,scope,end)):
            return None
        return {"receipt":receipt,"documentSha256":notes.sha(body),"source":notes.PUBLIC+receipt,
                "periodEnd":period_end,"scope":scope,"observedOn":observed,"rows":rows}
    except (ValueError,KeyError,TypeError,OSError,AttributeError):
        return None


def valid_report(r):
    try:
        filed=momentum.receipt_day(r["receipt"]); end=date.fromisoformat(r["periodEnd"]); day=date.fromisoformat(r["observedOn"])
        return (r["scope"] in {"CFS","OFS"} and (end.month,end.day) in {(6,30),(9,30)} and filed and end<=filed<day and
                r["source"]==notes.PUBLIC+r["receipt"] and re.fullmatch(r"[0-9a-f]{64}",r["documentSha256"]) and
                isinstance(r["rows"],dict) and bool(r["rows"]) and set(r["rows"])<=set(KEYS) and
                all(type(v["sourceBlock"]) is int and v["sourceBlock"]>0 and (m:=LABEL.fullmatch(v["caption"])) and
                    ("basic" if m[1]=="기본" else "diluted")==key and
                    all(type(v[k]) is int and abs(v[k])<=scenarios.MAX_SAFE for k in AMOUNTS) for key,v in r["rows"].items()))
    except (ValueError,KeyError,TypeError):
        return False


def rate(now,old):
    return round(Fraction((now-old)*10000,old)) if old>0 else None


def compare(current,prior,operating=None):
    if not valid_report(current):
        return None
    end=date.fromisoformat(current["periodEnd"])
    if not (valid_report(prior) and prior["scope"]==current["scope"] and
            prior["periodEnd"]==end.replace(year=end.year-1).isoformat() and prior["receipt"]<current["receipt"]):
        prior=None
    rows={}
    for k,v in current["rows"].items():
        direct=(prior or {}).get("rows",{}).get(k)
        matched=direct is not None and direct["ytdWon"]==v["comparisonYtdWon"]
        qmatch=matched and direct["quarterWon"]==v["comparisonQuarterWon"]
        item={"ytdState":"directMatched" if matched else "directMismatch" if direct else "priorOriginalPending",
              "quarterState":"directMatched" if qmatch else "directMismatch" if direct else "priorOriginalPending"}
        if matched:
            item["ytdGrowthBps"]=rate(v["ytdWon"],v["comparisonYtdWon"])
        if qmatch:
            item["quarterGrowthBps"]=rate(v["quarterWon"],v["comparisonQuarterWon"])
        rows[k]=item
    out={"schema":1,"basis":"asFiledBasicAndDilutedEps","usedForValuation":False,"forecastVerified":False,
         "normalizedEpsVerified":False,"shareCountAttributionVerified":False,"current":current,"prior":prior,"comparison":rows}
    if (isinstance(operating,dict) and operating.get("basis")=="reportedYtdOperatingBridge" and
            operating.get("scope")==current["scope"] and operating.get("periodEnd")==current["periodEnd"] and
            operating.get("recentReceipt")==current["receipt"] and prior and operating.get("priorReceipt")==prior["receipt"]):
        op=operating.get("operating") or {}
        if all(type(op.get(k)) is int for k in ("priorOperatingWon","currentOperatingWon")):
            out["reportedOperatingGrowthBps"]=rate(op["currentOperatingWon"],op["priorOperatingWon"])
        owner=operating.get("ownerBridge") or {}
        if all(type(owner.get(k)) is int for k in ("priorOwnerWon","currentOwnerWon")):
            out["reportedOwnerGrowthBps"]=rate(owner["currentOwnerWon"],owner["priorOwnerWon"])
    return out


@lru_cache(maxsize=1)
def seeds():
    try:
        data=json.loads(SEED.read_bytes())
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):
        return {}


def build(facts,raw,when,operating=None,previous=None):
    try:
        receipt,scope,end=(facts[k] for k in ("recentReceipt","scope","periodEnd")); session=when.date().isoformat()
        if not facts.get("hasInterim") or not isinstance(facts.get("eventFlags"),list):
            return None
        direct_receipt=facts.get("priorPeriodReceipt")
        current=read_report(raw,receipt,scope,end,session)
        prior=read_report(raw,direct_receipt,scope,date.fromisoformat(end).replace(year=date.fromisoformat(end).year-1).isoformat(),session)
        current_new=current is not None
        prior_new=prior is not None
        docs=(raw or {}).get("originalDocuments") or {}
        for old in (previous,seeds().get(receipt)):
            if not isinstance(old,dict) or old.get("usedForValuation") is not False:
                continue
            c,p=old.get("current"),old.get("prior")
            if (not valid_report(c) or c["receipt"]!=receipt or c["scope"]!=scope or c["periodEnd"]!=end or c["observedOn"]>session or
                    (current and current["documentSha256"]!=c["documentSha256"])):
                continue
            if not current and not (docs.get(receipt) or {}).get("zipBase64"):
                current=c
            if current and not prior and not (docs.get(direct_receipt) or {}).get("zipBase64") and valid_report(p) and p["receipt"]==direct_receipt and p["observedOn"]<=session:
                prior=p
        if current and (out:=compare(current,prior,operating)):
            return out|{"currentOriginalRechecked":current_new,"priorOriginalRechecked":prior_new}
    except (KeyError,TypeError,ValueError,AttributeError):
        return None
    return None
