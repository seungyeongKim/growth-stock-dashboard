"""Reconcile reported acquisition spending and assets, not acquired or organic profit forecasts."""
from datetime import date
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_asset_efficiency as asset
import growth_business_evidence as business
import growth_cash_drivers as cash
import growth_customer_exposure as customer
import growth_filing_notes as notes
import growth_momentum as momentum
from growth_shareholder_growth import PERIOD, expected_dates, number
from growth_value_scenarios import MAX_SAFE

SEED=Path(__file__).resolve().parents[2]/"research/growth-acquisition-originals-2026-12-24.json"
HEADING=re.compile(r"\d+\.사업결합\(연결\)")
DETAIL="사업결합에대한세부정보공시"
CASH_NOTE="사업결합으로인한현금흐름에대한공시"
ASSET_NOTE="유형자산(사용권자산포함)의변동내용에대한공시"
CONSIDERATION="총이전대가,취득일의공정가치"
NET={"취득한식별가능한순자산","취득한식별가능자산(인수한부채)"}
GOODWILL="취득일에인식한영업권"
TARGET={"피취득자에대한명칭","피인수회사명"}
STAKE={"취득한지분율","취득한의결권이있는지분율"}
ASSET_PREFIX="취득일현재인식한"
CASH_ROWS={"사업결합으로인한변동","사업결합에따른현금유출","사업결합으로인한순현금유출액","사업결합으로인한순현금유입액"}
PPE_TOTAL="사용권자산을포함하는유형자산합계"
PPE_OPEN="사용권자산을포함하는기초유형자산"
PPE_CLOSE="사용권자산을포함하는기말유형자산"
PPE_ACQUIRED="사업결합을통한취득,유형자산(사용권자산포함)"


def rows(proof):
    out=[(r["block"],r["cells"]) for r in proof]
    if not out or any(type(i) is not int or i<=0 or not isinstance(v,list) or not v or not all(isinstance(s,str) for s in v) for i,v in out):
        raise ValueError("Invalid rows")
    if [i for i,v in out]!=sorted(set(i for i,v in out)):raise ValueError("Invalid order")
    return out


def packed(rr):
    return [{"block":i,"cells":v} for i,v in rr]


def unit_row(v):
    return cash.unit(v[-1]) if len(v)<=2 else None


def same(a,b,units):
    return abs(a-b)*2<=sum(u-1 for u in units)


def one(fields,names):
    values=[v for k,v in fields.items() if k in names]
    return values[0] if len(values)==1 else None


def amounts(table):
    d={}
    for i,v in table:
        if len(v)<2 or (n:=number(v[-1])) is None:continue
        k=v[-2]
        # The date and ownership fields are not won.
        if k in TARGET|STAKE|{"취득일"}:continue
        if k in d:raise ValueError("Duplicate amount label")
        d[k]=n
    return d


def parse_transaction(proof,financial):
    try:
        e=date.fromisoformat(financial["periodEnd"]);h=proof["heading"]
        if not HEADING.fullmatch(h["cells"][0]) or type(h["block"]) is not int or h["block"]<=0:return None
        t=rows(proof["detail"]);u=unit_row(proof["unit"]["cells"])
        if not u or not h["block"]<proof["unit"]["block"]<t[0][0] or proof["caption"]["cells"]!=[DETAIL] or not h["block"]<proof["caption"]["block"]<t[0][0]:return None
        facts={}
        for i,v in t:
            if len(v)==2 and v[0] in TARGET|STAKE|{"취득일"}:
                if v[0] in facts:return None
                facts[v[0]]=v[1]
        name=one(facts,TARGET);stake=one(facts,STAKE);acquired=date.fromisoformat(facts["취득일"])
        if not name or not stake or not date(e.year,1,1)<=acquired<=e or t[0][1][-1] not in ("모든사업결합의합계",name):return None
        s=Fraction(stake)
        if not 0<s<=1:return None
        d=amounts(t);c=d.get(CONSIDERATION);net=one(d,NET);good=d.get(GOODWILL)
        cd={};cu=None
        if proof.get("cashNote"):
            cn=proof["cashNote"];cr=rows(cn["rows"]);cu=unit_row(cn["unit"]["cells"])
            if not cu or cn["caption"]["cells"]!=[CASH_NOTE] or not h["block"]<cn["caption"]["block"]<cn["unit"]["block"]<cr[0][0] or cr[0][1][-1]!="모든사업결합의합계":return None
            cd=amounts(cr)
            if CONSIDERATION not in cd or c is not None and not same(cd[CONSIDERATION]*cu,c*u,[u,cu]):return None
        c_won=c*u if c is not None else cd[CONSIDERATION]*cu if CONSIDERATION in cd else None
        c_unit=u if c is not None else cu
        if c_won is None or not 0<=c_won<=MAX_SAFE or net is None or good is not None and good<0:return None
        p={k:v for k,v in d.items() if k.startswith(ASSET_PREFIX)}
        at=p.pop(ASSET_PREFIX+"자산",None);lt=p.pop(ASSET_PREFIX+"부채",None)
        # Treat signed net tax balances as printed; other explicit liability captions are liabilities.
        assets={};liabilities={};net_other={}
        for k,v in p.items():
            if k.endswith("이연법인세자산(부채)"):net_other[k]=v
            elif re.search(r"부채|채무|차입금",k):liabilities[k]=-abs(v)
            elif re.search(r"자산|채권",k) and v>=0:assets[k]=v
            else:return None
        if not assets or not liabilities:return None
        if (at is None)!=(lt is None):return None
        if at is not None and (not same(sum(assets.values())*u,at*u,[u]*(len(assets)+1)) or not same(-sum(liabilities.values())*u,lt*u,[u]*(len(liabilities)+1))):return None
        computed=sum(assets.values())+sum(liabilities.values())+sum(net_other.values())
        if not same(computed*u,net*u,[u]*(len(p)+1)):return None
        if good is not None:
            if not same((net+good)*u,c_won,[u,u,c_unit]):return None
            allocation="netAssetsAndGoodwillMatched"
        elif same(net*u,c_won,[u,c_unit]):allocation="considerationMatchesNetAssetsGoodwillNotPrinted"
        else:return None
        if any(abs(v)*u>MAX_SAFE for v in [net,*p.values(),*([good] if good is not None else [])]):return None
        out={"target":name,"acquisitionDate":acquired.isoformat(),"acquiredStakeBps":round(s*10000),
             "allocationState":allocation,"considerationWon":c_won,"considerationUnitWon":c_unit,"identifiableNetAssetsWon":net*u,
             "acquiredAssetsWon":{k:v*u for k,v in assets.items()},"acquiredLiabilitiesSignedWon":{k:v*u for k,v in liabilities.items()},
             "otherSignedBalancesWon":{k:v*u for k,v in net_other.items()},"netAssetRoundingResidualWon":(net-computed)*u,
             "measurementProvisional":any(len(v)==2 and ("잠정" in v[1] or "최종가치평가" in v[1]) and
                 v[0] in {"사업결합에서인식된공정가치의잠정적측정에대한설명","최초의회계처리가완료되지못한자산,부채,지분또는대가항목에대한기술"} for i,v in t)}
        if good is not None:out["reportedGoodwillWon"]=good*u
        components={k:d[k]*u for k in ("이전된현금","미지급인수대가","취득자의지분","기존거래의정산") if k in d}
        scales=[u]*len(components)
        if cd:
            for k in ("이전된현금","미지급인수대가"):
                if k in cd:
                    if k in components and not same(cd[k]*cu,components[k],[u,cu]):return None
                    if k not in components:
                        components[k]=cd[k]*cu;scales.append(cu)
        if components:
            if any(v<0 or v>MAX_SAFE for v in components.values()) or not same(sum(components.values()),c_won,scales+[c_unit]):
                return None
            out["considerationComponentsWon"]=components
        return out
    except (KeyError,ValueError,TypeError,IndexError,ArithmeticError):return None


def acquisition_proof(blocks,financial):
    sr=customer.scoped_rows(blocks,"CFS");heads=[(i,v) for i,k,v,t in sr if k=="heading" and len(v)==1 and HEADING.fullmatch(v[0])]
    if len(heads)!=1:return None
    i,v=heads[0];end=next((j for j,k,w,t in sr if j>i and k=="heading"),10**9)
    region=[r for r in sr if i<r[0]<end];all_tables=business.group_tables(region);detail=[];cn=[]
    for table in all_tables:
        first=table[0][0];near=[(j,w) for j,k,w,t in region if first-5<=j<first]
        units=[(j,w) for j,w in near if unit_row(w)]
        if len(units)!=1:continue
        matches=[(j,w) for j,w in near if w in ([DETAIL],[CASH_NOTE])]
        if not matches:continue
        caption=matches[-1];u=units[0]
        if caption[1]==[DETAIL] and any(len(w)==2 and w[0] in TARGET for j,w in table):
            detail.append({"detail":packed(table),"unit":packed([u])[0],"caption":packed([caption])[0]})
        elif caption[1]==[CASH_NOTE] and any(CONSIDERATION in w for j,w in table):
            cn.append({"rows":packed(table),"unit":packed([u])[0],"caption":packed([caption])[0]})
    if len(detail)!=1 or len(cn)>1:return None
    proof=detail[0]|{"heading":packed([(i,v)])[0]}
    if cn:proof["cashNote"]=cn[0]
    return proof if parse_transaction(proof,financial) else None


def parse_cash(proof,financial):
    try:
        end=date.fromisoformat(financial["periodEnd"]);h=proof["heading"]["cells"]
        if len(h)!=1 or not re.fullmatch(r"2-\d+\.연결현금흐름표",h[0]):return None
        ds=rows(proof["dates"]);periods=[]
        for i,v in ds:
            m=PERIOD.search(v[0]) if len(v)==1 else None
            if not m:return None
            periods.append((date(*map(int,m.groups()[:3])),date(*map(int,m.groups()[3:]))))
        u=unit_row(proof["unit"]["cells"]);header,anchor,row=(proof[k]["cells"] for k in ("header","investment","row"))
        suffix="3분기" if end.month==9 else "반기"
        if periods!=expected_dates(end) or not u or len(header)!=3 or header[0]!="":return None
        terms=[re.fullmatch(r"제(\d+)기"+suffix,p) for p in header[1:]]
        if not all(terms) or int(terms[0][1])!=int(terms[1][1])+1:return None
        if len(anchor)!=3 or not anchor[0].startswith("투자활동") or anchor[0] not in {"투자활동현금흐름","투자활동으로인한현금흐름"} or len(row)!=3 or row[0] not in CASH_ROWS:return None
        ordering=[proof["heading"]["block"],*[i for i,v in ds],proof["unit"]["block"],proof["header"]["block"],proof["investment"]["block"],proof["row"]["block"]]
        if not all(type(i) is int and i>0 for i in ordering) or ordering!=sorted(set(ordering)):return None
        n=number(row[1]);prior=number(row[2])
        if n is None or prior is None or max(abs(n),abs(prior))*u>MAX_SAFE:return None
        return {"label":row[0],"signedCurrentWon":n*u,"signedComparativeWon":prior*u,"unitWon":u}
    except (ValueError,KeyError,TypeError,IndexError):return None


def cash_proof(blocks,financial):
    groups=[];g=None;table=None;invest=None
    for i,(kind,cells,t) in enumerate(blocks,1):
        v=[notes.compact(s) for s in cells];row=packed([(i,v)])[0]
        if kind=="heading":
            g={"heading":row,"dates":[]} if len(v)==1 and re.fullmatch(r"2-\d+\.연결현금흐름표",v[0]) else None
            table=None;invest=None
        if g is None or kind!="row":continue
        if len(v)==1 and PERIOD.search(v[0]):g["dates"].append(row)
        if unit_row(v):g["unit"]=row
        if len(v)==3 and v[0]=="" and re.fullmatch(r"제\d+기(?:3분기|반기)",v[1]):g["header"]=row;table=t
        if t!=table or len(v)!=3:continue
        if v[0] in {"투자활동현금흐름","투자활동으로인한현금흐름"}:invest=row
        elif v[0].startswith("재무활동"):invest=None
        if invest and v[0] in CASH_ROWS:
            p=g|{"investment":invest,"row":row}
            if parse_cash(p,financial):groups.append(p)
    return groups[0] if len(groups)==1 else None


def parse_subsidiary(proof,transaction,end):
    try:
        r=rows(proof);u=unit_row(r[0][1]);h=r[1][1];columns=r[2][1];v=r[3][1]
        if len(r)!=4 or not u or h!=["구분","당분기("+end.replace("-",".")+")"] or columns!=["자산총계","부채총계","자본총계","매출액","분기순손익","총포괄손익"] or len(v)!=7 or v[0]!=transaction["target"]:return None
        nums=[number(x) for x in v[1:]]
        if any(n is None or abs(n)*u>MAX_SAFE for n in nums) or min(nums[:2])<0 or nums[3]<0 or not same((nums[0]-nums[1])*u,nums[2]*u,[u]*3):return None
        return dict(zip(("assetsWon","liabilitiesWon","equityWon","salesWon","netIncomeWon","comprehensiveIncomeWon"),(n*u for n in nums)))|{"consolidatedContributionVerified":False}
    except (KeyError,ValueError,TypeError,IndexError):return None


def parse_ppe(proof,transaction):
    try:
        r=rows(proof);u=unit_row(r[0][1]);h=r[1][1];v=r[2][1]
        if len(r)!=3 or not u or r[0][1][0]!="당분기" or h[4]!=PPE_OPEN or h[-2]!=PPE_CLOSE or h.count(PPE_ACQUIRED)!=1 or v[0]!=PPE_TOTAL:return None
        nums=[number(n) for n in v[1:-1]];labels=h[4:-1]
        if len(nums)!=len(labels) or any(n is None or abs(n)*u>MAX_SAFE for n in nums) or not same(sum(nums[:-1])*u,nums[-1]*u,[u]*len(nums)):return None
        opening,closing=nums[0]*u,nums[-1]*u;acquired=nums[labels.index(PPE_ACQUIRED)]*u
        observed=one(transaction["acquiredAssetsWon"],{ASSET_PREFIX+"유형자산",ASSET_PREFIX+"유형자산및사용권자산"})
        if acquired<=0 or min(opening,closing)<0 or observed is None or acquired!=observed:return None
        change=closing-opening
        return {"openingWon":opening,"closingWon":closing,"netChangeWon":change,"acquiredWon":acquired,
                "acquiredShareOfPositiveNetChangeBps":round(Fraction(acquired*10000,change)) if change>0 else None,
                "reconciliationResidualWon":closing-sum(nums[:-1])*u,"basis":"reportedPpeIncludingRightOfUse"}
    except (KeyError,ValueError,TypeError,IndexError,ArithmeticError):return None


def optional_proofs(blocks,transaction,end):
    sr=customer.scoped_rows(blocks,"CFS");by_i={i:v for i,k,v,t in sr};found={"subsidiary":[],"ppe":[]}
    for table in business.group_tables(sr):
        first=table[0][0];v=[w for i,w in table]
        targets=[(i,w) for i,w in table if len(w)==7 and w[0]==transaction["target"]]
        if len(targets)==1 and len(table)>=4 and unit_row(v[0]):
            proof=packed([*table[:3],targets[0]])
            if parse_subsidiary(proof,transaction,end):found["subsidiary"].append(proof)
        totals=[(i,w) for i,w in table if w[0]==PPE_TOTAL and len(w)>3]
        if len(totals)==1 and PPE_ACQUIRED in v[0]:
            near=[(i,by_i[i]) for i in range(first-4,first) if i in by_i]
            periods=[(i,w) for i,w in near if len(w)==2 and w[0]=="당분기" and unit_row(w)]
            if len(periods)==1 and any(w==[ASSET_NOTE] for i,w in near):
                proof=packed([periods[0],table[0],totals[0]])
                if parse_ppe(proof,transaction):found["ppe"].append(proof)
    return {k:v[0] for k,v in found.items() if len(v)==1}


def analyze(report):
    try:
        current=report["current"]
        if not asset.valid_report(current) or current["scope"]!="CFS" or not (t:=parse_transaction(report["transactionProof"],current)):return None
        result={"schema":1,"basis":"reportedBusinessCombination","usedForValuation":False,"organicGrowthVerified":False,
                "acquiredProfitContributionVerified":False,"investmentReturnVerified":False,"current":current,
                "transactionProof":report["transactionProof"],"transaction":t}
        if "cashProof" in report:
            if not (c:=parse_cash(report["cashProof"],current)):return None
            result["cashProof"]=report["cashProof"];result["reportedAcquisitionCashFlow"]=c
            acquired_cash=t["acquiredAssetsWon"].get(ASSET_PREFIX+"현금및현금성자산")
            if acquired_cash is not None:
                transferred=t.get("considerationComponentsWon",{}).get("이전된현금")
                reference=transferred if transferred is not None else t["considerationWon"]
                expected=acquired_cash-reference
                unit=unit_row(report["transactionProof"]["unit"]["cells"])
                transfer_unit=t["considerationUnitWon"]
                if transferred is not None:
                    detail_has_cash=any(len(v["cells"])>=2 and v["cells"][-2]=="이전된현금" for v in report["transactionProof"]["detail"])
                    transfer_unit=unit if detail_has_cash else unit_row(report["transactionProof"]["cashNote"]["unit"]["cells"])
                result["cashReconciliation"]={"asFiledNetCashWon":c["signedCurrentWon"],"calculatedNetCashWon":expected,
                    "residualWon":c["signedCurrentWon"]-expected,"basis":"reportedAcquiredCashLessTransferredCash" if transferred is not None else "acquiredCashLessConsiderationOnly",
                    "matched":same(c["signedCurrentWon"],expected,[unit,transfer_unit,c["unitWon"]]),"cashIsNotProfit":True}
        if "subsidiaryProof" in report:
            if not (s:=parse_subsidiary(report["subsidiaryProof"],t,current["periodEnd"])):return None
            result["subsidiaryProof"]=report["subsidiaryProof"];result["reportedSubsidiary"]=s
        if "ppeProof" in report:
            if not (p:=parse_ppe(report["ppeProof"],t)):return None
            result["ppeProof"]=report["ppeProof"];result["assetExpansion"]=p
        result["followupChecks"]=["reconcileAcquiredRevenueProfitAndEliminations","verifyAcquisitionCashReturn"]
        if t["measurementProvisional"]:result["followupChecks"].append("verifyFinalPurchasePriceAllocation")
        return result
    except (KeyError,ValueError,TypeError,AttributeError):return None


def read_report(raw,receipt,scope,period_end,observed):
    try:
        end=date.fromisoformat(period_end);filed=momentum.receipt_day(receipt)
        if scope!="CFS" or not filed or not end<=filed<date.fromisoformat(observed) or (end.month,end.day) not in {(6,30),(9,30)}:return None
        body=notes.verified_body((raw or {}).get("originalDocuments") or {},receipt);source=notes.text_bytes(body)
        flat=notes.Blocks();flat.feed(source);flat.flush()
        # Most issuers have no table of current-period acquisitions. Avoid a second parsing pass for those.
        if not any(k=="heading" and len(v)==1 and HEADING.fullmatch(notes.compact(v[0])) for k,v,t in flat.blocks):return None
        income=asset.parse_income(flat.blocks,scope,end);balance=asset.parse_balance(flat.blocks,scope,end)
        current={"receipt":receipt,"scope":scope,"periodEnd":period_end,"observedOn":observed,
                 "source":notes.PUBLIC+receipt,"documentSha256":notes.sha(body),"income":income,"balance":balance}
        if not asset.valid_report(current):return None
        nested=customer.NestedBlocks();nested.feed(source);nested.flush()
        if not (proof:=acquisition_proof(nested.blocks,current)):return None
        t=parse_transaction(proof,current)
        report={"current":current,"transactionProof":proof}
        if c:=cash_proof(flat.blocks,current):report["cashProof"]=c
        out=optional_proofs(nested.blocks,t,period_end)
        if "subsidiary" in out:report["subsidiaryProof"]=out["subsidiary"]
        if "ppe" in out:report["ppeProof"]=out["ppe"]
        return analyze(report)
    except (KeyError,ValueError,TypeError,OSError,AttributeError):return None


@lru_cache(maxsize=1)
def seeds():
    try:return json.loads(SEED.read_bytes())
    except (OSError,ValueError):return {}


def valid_report(r):
    return isinstance(r,dict) and r==analyze(r)


def build(facts,raw,when,previous=None):
    try:
        receipt,scope,end=(facts[k] for k in ("recentReceipt","scope","periodEnd"));day=when.date().isoformat()
        if scope!="CFS" or facts.get("hasInterim") is not True or not isinstance(facts.get("eventFlags"),list) or not all(type((facts.get(k) or {}).get(f)) is int for k in ("recent","prior") for f in ("salesWon","operatingWon")):return None
        r=read_report(raw,receipt,scope,end,day);fresh=r is not None
        if not r and not (((raw or {}).get("originalDocuments") or {}).get(receipt) or {}).get("zipBase64"):
            for old in (previous,seeds().get(receipt)):
                proof={k:v for k,v in old.items() if k!="currentOriginalRechecked"} if isinstance(old,dict) else None
                if valid_report(proof) and proof["current"]["observedOn"]<=day and (proof["current"]["receipt"],proof["current"]["scope"],proof["current"]["periodEnd"])==(receipt,scope,end):
                    r=proof;break
        if not r or not asset.matches_facts(r["current"],facts,"current","recent") or not asset.matches_facts(r["current"],facts,"comparative","prior"):return None
        return r|{"currentOriginalRechecked":fresh}
    except (KeyError,ValueError,TypeError,AttributeError):return None
