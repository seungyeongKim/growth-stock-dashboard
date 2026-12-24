"""Compare explicitly reported consolidation rosters without attributing subsidiary sales."""
from datetime import date
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_acquisition_evidence as acquisition
import growth_asset_efficiency as asset
import growth_business_evidence as business
import growth_customer_exposure as customer
import growth_filing_notes as notes
import growth_momentum as momentum
from growth_shareholder_growth import number
from growth_value_scenarios import MAX_SAFE

SEED=Path(__file__).resolve().parents[2]/"research/growth-scope-roster-originals-2026-12-24.json"
SUMMARY_HEADER=["매출","분기순이익(손실)","매출","분기순이익(손실)"]
MISSING={"","-","–","—"}
CONTEXT={"1.일반사항(연결)","(2)연결재무제표작성대상종속기업의현황","보고기간종료일현재연결대상종속기업현황은다음과같습니다."}


def name_key(v):
    return re.sub(r"\(\*\d+\)$","",v).rstrip(".").casefold()


def share(v):
    if v in MISSING:return None
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?",v):raise ValueError("Invalid reported ownership")
    n=Fraction(v)*100
    if not 0<n<=10000 or n.denominator!=1:raise ValueError("Invalid reported ownership")
    return int(n)


def roster(proof):
    try:
        r=acquisition.rows(proof)
        h=r[0][1]
        if len(h)!=4 or h[:2]!=["종속기업명","영업소재지"] or h[2] not in {"지분율(%)","지분율(%)(*)"} or h[3]!="주요영업활동" or r[1][1]!=["당분기말","전기말"]:return None
        out={}
        for i,v in r[2:]:
            if len(v)!=5 or not all(v[k] for k in (0,1,4)) or (key:=name_key(v[0])) in out or (stake:=share(v[2])) is None:return None
            out[key]={"reportedName":v[0],"location":v[1],"reportedBusiness":v[4],"currentStakeBps":stake,"previousYearEndStakeBps":share(v[3])}
        return out if out else None
    except (KeyError,TypeError,ValueError,IndexError):return None


def summary(proof,entities):
    try:
        r=acquisition.rows(proof["rows"]);u=acquisition.unit_row(proof["unit"]["cells"])
        if not u or not proof["unit"]["block"]<r[0][0] or r[0][1]!=["구분","당분기","전분기"] or r[1][1] not in (SUMMARY_HEADER,["매출","당기순이익","매출","당기순이익"]):return None
        out={}
        for i,v in r[2:]:
            if len(v)!=5 or (key:=name_key(v[0])) in out:return None
            amounts=[number(x) for x in v[1:]]
            if any(a is None and text not in MISSING or a is not None and abs(a)*u>MAX_SAFE for a,text in zip(amounts,v[1:],strict=True)) or any(a is not None and a<0 for a in amounts[::2]):return None
            if key in entities:out[key]=dict(zip(("salesWon","netIncomeWon","comparativeSalesWon","comparativeNetIncomeWon"),(x*u if x is not None else None for x in amounts)))
        return out if out else None
    except (ValueError,KeyError,TypeError,IndexError):return None


def parse(blocks):
    sr=customer.scoped_rows(blocks,"CFS")
    tables=business.group_tables(sr);eligible=[]
    for t in tables:
        if not (s:=roster(acquisition.packed(t))):continue
        first=t[0][0]
        ctx=[(i,v) for i,k,v,tt in sr if first-40<=i<first and len(v)==1 and v[0] in CONTEXT]
        if ctx:eligible.append((acquisition.packed(t),s,acquisition.packed([ctx[-1]])[0]))
    if len(eligible)!=1:return None
    p,entities,ctx=eligible[0];out={"rosterProof":p,"scopeContext":ctx};summaries=[]
    for table in tables:
        first=table[0][0]
        if not p[-1]["block"]<first<=p[-1]["block"]+100 or table[0][1]!=["구분","당분기","전분기"]:continue
        units=[(i,v) for i,k,v,t in sr if first-3<=i<first and acquisition.unit_row(v)]
        if len(units)!=1:continue
        proof={"unit":acquisition.packed(units)[0],"rows":acquisition.packed(table)}
        if summary(proof,entities):summaries.append(proof)
    if len(summaries)==1:out["summaryProof"]=summaries[0]
    return out


def read_report(raw,receipt,scope,end,day):
    try:
        e=date.fromisoformat(end);filed=momentum.receipt_day(receipt)
        if scope!="CFS" or not filed or not e<=filed<date.fromisoformat(day) or (e.month,e.day) not in {(6,30),(9,30)}:return None
        body=notes.verified_body((raw or {}).get("originalDocuments") or {},receipt);source=notes.text_bytes(body)
        if "종속기업명" not in notes.compact(source):return None
        n=customer.NestedBlocks();n.feed(source);n.flush()
        if not (p:=parse(n.blocks)):return None
        f=notes.Blocks();f.feed(source);f.flush()
        financial={"receipt":receipt,"scope":scope,"periodEnd":end,"observedOn":day,"source":notes.PUBLIC+receipt,"documentSha256":notes.sha(body),
                   "balance":asset.parse_balance(f.blocks,scope,e),"income":asset.parse_income(f.blocks,scope,e)}
        r=p|{"financial":financial}
        return r if valid_report(r) else None
    except (ValueError,KeyError,TypeError,OSError,AttributeError):return None


def valid_report(r):
    try:
        ctx=r["scopeContext"];first=r["rosterProof"][0]["block"]
        return (asset.valid_report(r["financial"]) and r["financial"]["scope"]=="CFS" and (entities:=roster(r["rosterProof"]))
                and len(ctx["cells"])==1 and ctx["cells"][0] in CONTEXT and type(ctx["block"]) is int and 0<first-ctx["block"]<=40
                and ("summaryProof" not in r or r["rosterProof"][-1]["block"]<r["summaryProof"]["rows"][0]["block"]<=r["rosterProof"][-1]["block"]+100 and summary(r["summaryProof"],entities)))
    except (KeyError,TypeError,IndexError):return False


def compare(current,prior):
    if not valid_report(current) or not valid_report(prior):return None
    c,p=current["financial"],prior["financial"];e=date.fromisoformat(c["periodEnd"])
    if p["periodEnd"]!=e.replace(year=e.year-1).isoformat() or p["receipt"]>=c["receipt"]:return None
    a,b=roster(current["rosterProof"]),roster(prior["rosterProof"])
    x=summary(current["summaryProof"],a) if "summaryProof" in current else {}
    y=summary(prior["summaryProof"],b) if "summaryProof" in prior else {}
    new=[]
    for k,v in a.items():
        if k not in b:
            new.append(v|({"reportedSubsidiaryResults":x[k]} if k in x else {}))
    losses=[v["reportedSubsidiaryResults"]["netIncomeWon"] for v in new if type((v.get("reportedSubsidiaryResults") or {}).get("netIncomeWon")) is int]
    common=set(a)&set(b);matches=mismatches=0
    for k in common:
        if k in x and k in y:
            pairs=[(x[k][f"comparative{field[0].upper()}{field[1:]}"],y[k][field]) for field in ("salesWon","netIncomeWon")]
            if all(type(v) is int and type(w) is int for v,w in pairs):
                if all(v==w for v,w in pairs):matches+=1
                else:mismatches+=1
    out={"schema":1,"basis":"reportedConsolidationRoster","usedForValuation":False,"organicGrowthVerified":False,
         "consolidatedContributionVerified":False,"legalIdentityVerified":False,"current":current,"prior":prior,
         "currentNames":len(a),"directPriorNames":len(b),"matchedNames":len(common),"newReportedNames":new,
         "removedReportedNames":[v for k,v in b.items() if k not in a],
         "sameNameStakeChanges":[{"reportedName":a[k]["reportedName"],"currentStakeBps":a[k]["currentStakeBps"],"priorStakeBps":b[k]["currentStakeBps"]} for k in sorted(common) if a[k]["currentStakeBps"]!=b[k]["currentStakeBps"]],
         "directComparativeSubsidiaryResults":{"matched":matches,"mismatched":mismatches,"unconfirmed":len(common)-matches-mismatches},
         "newNamesWithNetIncome":len(losses),"newNamesWithLoss":sum(n<0 for n in losses)}
    if new and len(losses)==len(new) and abs(sum(losses))<=MAX_SAFE:out["newNamesReportedNetIncomeSubtotalWon"]=sum(losses)
    return out


@lru_cache(maxsize=1)
def seeds():
    try:return json.loads(SEED.read_bytes())
    except (OSError,ValueError):return {}


def build(facts,raw,when,previous=None):
    try:
        receipt,pr,scope,end=(facts[k] for k in ("recentReceipt","priorPeriodReceipt","scope","periodEnd"));day=when.date().isoformat()
        if scope!="CFS" or facts.get("hasInterim") is not True or not isinstance(facts.get("eventFlags"),list) or not all(type((facts.get(k) or {}).get(f)) is int for k in ("recent","prior","directPrior") for f in ("salesWon","operatingWon")):return None
        e=date.fromisoformat(end)
        c=read_report(raw,receipt,scope,end,day);p=read_report(raw,pr,scope,e.replace(year=e.year-1).isoformat(),day)
        docs=(raw or {}).get("originalDocuments") or {};fresh=bool(c and p)
        for old in (previous,seeds().get(receipt)):
            if not isinstance(old,dict) or old.get("usedForValuation") is not False:continue
            for k,rc in (("current",receipt),("prior",pr)):
                record=old.get(k)
                if not valid_report(record) or record["financial"]["receipt"]!=rc or record["financial"]["observedOn"]>day or (docs.get(rc) or {}).get("zipBase64"):continue
                if k=="current" and c is None:c=record
                if k=="prior" and p is None:p=record
        out=compare(c,p)
        if not out or c["financial"]["periodEnd"]!=end or not asset.matches_facts(c["financial"],facts,"current","recent") or not asset.matches_facts(c["financial"],facts,"comparative","prior") or not asset.matches_facts(p["financial"],facts,"current","directPrior") or not asset.matches_facts(p["financial"],facts,"current","prior"):return None
        return out|{"bothOriginalsRechecked":fresh}
    except (ValueError,KeyError,TypeError,AttributeError):return None
