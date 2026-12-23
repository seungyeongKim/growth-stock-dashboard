"""Read reported material external-customer exposure without inferring customer identity."""

from datetime import date
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_asset_efficiency as asset
import growth_filing_notes as notes
import growth_momentum as momentum
from growth_cash_drivers import unit, UNITS
from growth_shareholder_growth import number
from growth_value_scenarios import MAX_SAFE


SEED = Path(__file__).resolve().parents[2]/"research/growth-customer-originals-2026-12-23.json"
PERIOD = {"당분기":"current","당반기":"current","전분기":"comparative","전반기":"comparative"}
CAPTION = re.compile(r"주요고객에대한공시|(?:\(\d+\))?(?:주요고객에대한정보)?(?:당분기(?:와|및)전분기|당반기(?:와|및)전반기)중.{0,30}?(?:매출액|수익)의10%이상을차지하는(?:외부|주요)?고객(?:의내역|은|에대한(?:정보|매출액))?(?:은|는)?다음과같습니다\.?")
NONE = re.compile(r"(?:\(\d+\)|[가-힣]\.|\*)?(?:(?:당분기(?:와|및|,)전분기|당반기(?:와|및|,)전반기)(?:중|에)(?:연결실체의?|연결회사의?|당사의?|회사의?)?매출액의?10%이상을차지하는(?:외부|주요)?고객은없습니다|연결실체의고객중총매출액대비비중이10%이상인고객은당분기,전분기모두없습니다)\.?")
PROSE_CLAUSE = r"단일외부고객으로부터의매출액이연결회사전체매출액의10%를상회하는고객(\([A-Z가-힣]\)(?:,\([A-Z가-힣]\))*)로부터발생한매출액은각각((?:[0-9,]+(?:백만원|천원|원))(?:,[0-9,]+(?:백만원|천원|원))*)"
PROSE = re.compile(r"(?:\(\d+\))?당분기중"+PROSE_CLAUSE+r"이며,전분기중"+PROSE_CLAUSE+r"입니다\.?")
CUSTOMER = re.compile(r"(?:[A-Z]사|(?:주요)?고객(?:사)?(?:\([A-Z가-힣]\)|[A-Z가-힣])|고객사\d+)")
SALES = {"수익","매출액"}
TOTAL_LABELS = SALES|{"합계","총계","외부고객으로부터의수익","외부고객으로부터의매출액","고객과의계약에서생기는수익"}
RATIO_LABEL = "기업전체수익에대한비율"
MISSING = {"","-","—","–"}


class NestedBlocks(notes.Blocks):
    """Recover nested note tables without changing the shared filing parser."""
    def __init__(self):
        super().__init__()
        self.outer=[]
        self.next_table=0
        self.paragraph=None

    def handle_starttag(self,tag,attrs):
        if tag=="table" and not self.hidden:
            if self.table_depth:
                self.outer.append((self.row,self.cell,self.text,self.table_no,self.table_depth))
                self.row=self.cell=self.text=None
                self.table_depth=0
            self.table_no=self.next_table
            super().handle_starttag(tag,attrs)
            self.next_table=self.table_no
            return
        if tag=="p" and self.table_depth and not self.hidden:
            self.paragraph=[]
        super().handle_starttag(tag,attrs)

    def handle_data(self,data):
        if self.paragraph is not None and not self.hidden:
            self.paragraph.append(data)
        super().handle_data(data)

    def handle_endtag(self,tag):
        if tag=="p" and self.paragraph is not None:
            caption=notes.compact("".join(self.paragraph))
            if CAPTION.fullmatch(caption) or NONE.fullmatch(caption) or PROSE.fullmatch(caption):
                self.add("text",[caption])
            self.paragraph=None
        super().handle_endtag(tag)
        if tag=="table" and self.table_depth==0 and self.outer:
            self.row,self.cell,self.text,self.table_no,self.table_depth=self.outer.pop()


def scoped_rows(blocks,scope):
    result=[]
    active=False
    parent="3.연결재무제표주석" if scope=="CFS" else "5.재무제표주석"
    for i,(kind,cells,t) in enumerate(blocks,1):
        v=[notes.compact(s) for s in cells]
        if kind=="heading" and len(v)==1:
            if v[0] in {"3.연결재무제표주석","5.재무제표주석"}:
                active=v[0]==parent
            elif re.fullmatch(r"(?:2|4)\.((?:연결)?재무제표)|(?:6|7|8|9)\.(?:기타재무에관한사항|배당에관한사항|증권의발행을통한자금조달에관한사항|재무제표등)",v[0]):
                active=False
        if active:
            result.append((i,kind,v,t))
    return result


def as_income(blocks,scope,end):
    d=asset.parse_income(blocks,scope,end)
    if not d:
        return None
    row=d["rows"]["sales"]; u=d["unitWon"]; v=[notes.compact(s) for s in blocks[row["block"]-1][1]]
    if len(v)!=5:
        return None
    values=[number(x) for x in v[1:]]
    if any(x is None or x<=0 for x in values):
        return None
    return {"block":row["block"],"caption":v[0],"unitWon":u,"amounts":values}


def printed_ratio(s):
    if not isinstance(s,str) or not re.fullmatch(r"\d+(?:\.\d+)?%?",s):
        return None
    pct=s.endswith("%"); x=s.removesuffix("%"); digits=len(x.partition(".")[2])
    return Fraction(x)/(100 if pct else 1),Fraction(1,2*10**digits*(100 if pct else 1))


def line(label,s,block,ratio=None):
    if not CUSTOMER.fullmatch(label):
        return None
    amount=number(s)
    if amount is None and s not in MISSING or amount is not None and amount<0:
        return None
    if ratio in MISSING:
        ratio=None
    if ratio is not None and not printed_ratio(ratio):
        return None
    return {"label":label,"printed":s,"amount":amount,"block":block,"printedRatio":ratio}


def table_after(rows,j):
    for k in range(j+1,min(j+7,len(rows))):
        i,kind,v,t=rows[k]
        if kind=="row" and t is not None:
            table=[(a,b) for a,_,b,nt in rows[k:] if nt==t]
            return table
        if kind=="heading":
            break
    return []


def legacy_pair(rows,j):
    u=None; table=[]
    for k in range(j+1,min(j+7,len(rows))):
        _,kind,v,t=rows[k]
        if len(v)==1 and unit(v[0]):
            u=unit(v[0])
        if kind=="row" and len(v)==3 and v[0] in {"고객","구분","지역",""} and v[1] in {"당분기","당반기"} and v[2] in {"전분기","전반기"}:
            table=[(a,b) for a,_,b,nt in rows[k+1:] if nt==t]
            break
    if not u or not table:
        return None
    ratio=table[0][1]==["매출액","비율","매출액","비율"]
    if ratio:
        table=table[1:]
    result={k:{"unitWon":u,"rows":[]} for k in ("current","comparative")}
    for i,v in table:
        if len(v)!=(5 if ratio else 3):
            return None
        for p,idx in (("current",1),("comparative",3 if ratio else 2)):
            entry=line(v[0],v[idx],i,v[idx+1] if ratio else None)
            if entry is None:
                return None
            result[p]["rows"].append(entry)
    return result


def period_table(table,u):
    # Wide customer columns or row-spanned "주요 고객" followed by customer name and sales.
    headers=[(j,i,v[1:]) for j,(i,v) in enumerate(table) if len(v)>=2 and v[0]=="" and all(CUSTOMER.fullmatch(x) for x in v[1:])]
    if len(headers)==1:
        j,i,labels=headers[0]
        sales=[(b,v[1:]) for b,v in table[j+1:] if len(v)==len(labels)+1 and v[0] in SALES]
        ratios=[v[1:] for _,v in table[j+1:] if len(v)==len(labels)+1 and v[0]==RATIO_LABEL]
        if len(sales)!=1 or len(ratios)>1:
            return None
        block,amounts=sales[0]
        entries=[line(l,s,block,r) for l,s,r in zip(labels,amounts,ratios[0] if ratios else [None]*len(labels),strict=True)]
    elif table and table[0][1] in (["","","매출액"],["","","수익"]):
        entries=[]
        for i,v in table[1:]:
            if len(v)==3 and v[0]=="주요고객":
                v=v[1:]
            if len(v)!=2:
                return None
            entries.append(line(v[0],v[1],i))
    else:
        return None
    return {"unitWon":u,"rows":entries} if entries and all(r is not None for r in entries) else None


def separate_pair(rows,j):
    result={}
    for k in range(j+1,min(j+35,len(rows))):
        i,kind,v,t=rows[k]
        if kind=="heading":
            break
        if len(v)==2 and v[0] in PERIOD and (u:=unit(v[1])):
            p=PERIOD[v[0]]
            if p in result:
                break
            if data:=period_table(table_after(rows,k),u):
                result[p]=data|{"periodBlock":i,"periodLabel":v[0]}
            else:
                return None
            if len(result)==2:
                return result
    return None


def prose_pair(caption,block):
    m=PROSE.fullmatch(caption)
    if not m:
        return None
    out={}
    for p,offset in (("current",1),("comparative",3)):
        labels=["고객"+s for s in re.findall(r"\([A-Z가-힣]\)",m[offset])]
        amounts=re.findall(r"([0-9][0-9,]*?)(백만원|천원|원)(?:,|$)",m[offset+1])
        if len(labels)!=len(amounts) or len({u for _,u in amounts})!=1:
            return None
        entries=[line(label,a,block) for label,(a,_) in zip(labels,amounts,strict=True)]
        if not all(entries):
            return None
        out[p]={"unitWon":UNITS[amounts[0][1]],"rows":entries}
    return out


def sales_amounts(income,p):
    q,y=income["amounts"][:2] if p=="current" else income["amounts"][2:]
    return q*income["unitWon"],y*income["unitWon"]


def witness(rows,anchor,income,p):
    """Find a separate, identifiably dated revenue total in the surrounding note."""
    _,sales=sales_amounts(income,p)
    tables={}
    area=[r for r in rows if abs(r[0]-anchor)<=180 and r[3] is not None]
    for i,kind,v,t in area:
        if kind=="row":
            tables.setdefault(t,[]).append((i,v))
    for table in tables.values():
        first=table[0][0]; context=[(i,v) for i,_,v,_ in rows if first-7<=i<first]
        ctx=context+table[:4]
        marks=[(i,PERIOD.get(v[0].strip("<>()"))) for i,v in ctx if v and v[0].strip("<>()") in PERIOD and len(v)<=2]
        units=[(i,unit(s)) for i,v in ctx for s in v if unit(s)]
        if not units:
            continue
        ub,u=units[-1]
        for i,v in table:
            if len(v)<2 or v[0] not in TOTAL_LABELS:
                continue
            h=[(b,w) for b,w in table if b<i]
            marker=None; col=None
            for b,w in h:
                if len(w)==3 and w[1] in {"당분기","당반기"} and w[2] in {"전분기","전반기"} and len(v)==3:
                    marker=(b,w);col=1 if p=="current" else 2
                elif w==["3개월","누적","3개월","누적"] and len(v)==5:
                    marker=(b,w);col=2 if p=="current" else 4
            if col is None and marks and marks[-1][1]==p:
                marker=(marks[-1][0],[next(v0[0] for i0,v0 in ctx if i0==marks[-1][0])]);col=len(v)-1
            if col is not None and (amount:=number(v[col])) is not None and abs(amount*u-sales)*2<=u+income["unitWon"]:
                return {"block":i,"caption":v[0],"printed":v[col],"unitWon":u,"unitBlock":ub,"periodBlock":marker[0],"periodPrinted":marker[1],"column":col}
    return None


def valid_witness(w,income,p):
    try:
        _,y=sales_amounts(income,p)
        a=number(w["printed"]); v=w["periodPrinted"]; col=w["column"]
        if len(v)==1:
            period=PERIOD.get(v[0].strip("<>()"))
        elif len(v)==3 and v[1] in {"당분기","당반기"} and v[2] in {"전분기","전반기"}:
            period={1:"current",2:"comparative"}.get(col)
        elif v==["3개월","누적","3개월","누적"]:
            period={2:"current",4:"comparative"}.get(col)
        else:
            period=None
        return (a is not None and w["caption"] in TOTAL_LABELS and w["unitWon"] in UNITS.values() and period==p and
                all(type(w[k]) is int and w[k]>0 for k in ("block","unitBlock","periodBlock","column")) and
                abs(a*w["unitWon"]-y)*2<=w["unitWon"]+income["unitWon"])
    except (KeyError,TypeError,ValueError):
        return False


def period_valid(d,income,p):
    q,y=sales_amounts(income,p); u=d["unitWon"]; rows=d["rows"]
    if d.get("explicitNone"):
        return rows==[] and d["periodBasis"]=="matchedRevenueTotal" and valid_witness(d["witness"],income,p)
    if type(u) is not int or u not in UNITS.values() or not rows or len(rows)>30 or len({r["label"] for r in rows})!=len(rows):
        return False
    amounts=[]; ratios=[]
    for r in rows:
        if (type(r["block"]) is not int or r["block"]<1 or line(r["label"],r["printed"],r["block"],r["printedRatio"])!=r):
            return False
        if r["amount"] is None:
            if r["printedRatio"] is not None:
                return False
            continue
        a=r["amount"]*u; amounts.append(a)
        if r["printedRatio"] is not None:
            reported,tolerance=printed_ratio(r["printedRatio"])
            if abs(reported-Fraction(a,y))>tolerance+Fraction(u+income["unitWon"],y):
                return False
            if a>0:
                ratios.append(abs(reported-Fraction(a,q))>tolerance+Fraction(u+income["unitWon"],q))
    if sum(amounts)>y:
        return False
    basis=d["periodBasis"]
    return (basis=="matchedRevenueTotal" and valid_witness(d["witness"],income,p) or
            basis=="reportedRatioMatchesCumulative" and any(ratios) or
            basis=="reportedCustomerSumExceedsStandalone" and sum(amounts)>q+u*len(amounts)+income["unitWon"])


def parse_exposure(blocks,scope,income):
    rows=scoped_rows(blocks,scope); results=[]
    for j,(i,kind,v,t) in enumerate(rows):
        if len(v)!=1:
            continue
        pieces=[s for s in re.split(r"&cr;|(?<=습니다\.)",v[0]) if s]
        caption=next((s for s in pieces if NONE.fullmatch(s) or PROSE.fullmatch(s)),v[0])
        explicit=bool(NONE.fullmatch(caption))
        prose=prose_pair(caption,i)
        if not explicit and not CAPTION.fullmatch(caption) and not prose:
            continue
        data={p:{"unitWon":1,"rows":[],"explicitNone":True} for p in PERIOD.values()} if explicit else (
            prose or (separate_pair(rows,j) if caption=="주요고객에대한공시" else legacy_pair(rows,j)))
        if not data:
            continue
        valid={}
        for p,d in data.items():
            w=witness(rows,i,income,p)
            for basis in (["matchedRevenueTotal"] if explicit else ["matchedRevenueTotal","reportedRatioMatchesCumulative","reportedCustomerSumExceedsStandalone"]):
                candidate=d|{"periodBasis":basis}
                if basis=="matchedRevenueTotal":
                    candidate["witness"]=w
                if period_valid(candidate,income,p):
                    valid[p]=candidate
                    break
        if valid:
            results.append({"captionBlock":i,"caption":caption,"periods":valid})
    return results[0] if len(results)==1 else None


def read_report(raw,receipt,scope,period_end,observed):
    try:
        end=date.fromisoformat(period_end);filed=momentum.receipt_day(receipt)
        if scope not in {"CFS","OFS"} or (end.month,end.day) not in {(6,30),(9,30)} or not filed or not end<=filed<date.fromisoformat(observed):
            return None
        body=notes.verified_body((raw or {}).get("originalDocuments") or {},receipt)
        source=notes.text_bytes(body)
        parser=notes.Blocks();parser.feed(source);parser.flush()
        income=as_income(parser.blocks,scope,end)
        evidence=parse_exposure(parser.blocks,scope,income) if income else None
        layout="flat"
        if income and (not evidence or "current" not in evidence["periods"]):
            nested=NestedBlocks();nested.feed(source);nested.flush()
            evidence=parse_exposure(nested.blocks,scope,income)
            layout="nested"
        if evidence and "current" in evidence["periods"]:
            return {"receipt":receipt,"scope":scope,"periodEnd":period_end,"observedOn":observed,"source":notes.PUBLIC+receipt,
                    "documentSha256":notes.sha(body),"income":income,"evidence":evidence,"noteLayout":layout}
    except (ValueError,KeyError,TypeError,OSError,AttributeError):
        return None
    return None


def valid_report(r):
    try:
        end=date.fromisoformat(r["periodEnd"]);filed=momentum.receipt_day(r["receipt"])
        i=r["income"];e=r["evidence"]
        return (r["scope"] in {"CFS","OFS"} and (end.month,end.day) in {(6,30),(9,30)} and filed and end<=filed<date.fromisoformat(r["observedOn"]) and
                r["source"]==notes.PUBLIC+r["receipt"] and re.fullmatch(r"[0-9a-f]{64}",r["documentSha256"]) and
                r["noteLayout"] in {"flat","nested"} and
                type(i["block"]) is int and i["block"]>0 and asset.matches(asset.INCOME_ROWS["sales"],i["caption"]) and i["unitWon"] in UNITS.values() and
                len(i["amounts"])==4 and all(type(v) is int and 0<v*i["unitWon"]<=MAX_SAFE for v in i["amounts"]) and
                i["amounts"][0]<=i["amounts"][1] and i["amounts"][2]<=i["amounts"][3] and
                type(e["captionBlock"]) is int and e["captionBlock"]>0 and (CAPTION.fullmatch(e["caption"]) or NONE.fullmatch(e["caption"]) or PROSE.fullmatch(e["caption"])) and
                "current" in e["periods"] and set(e["periods"])<={"current","comparative"} and
                all(bool(d.get("explicitNone"))==bool(NONE.fullmatch(e["caption"])) and period_valid(d,i,p) for p,d in e["periods"].items()) and
                (not PROSE.fullmatch(e["caption"]) or all({k:d[k] for k in ("unitWon","rows")}==prose_pair(e["caption"],e["captionBlock"])[p] for p,d in e["periods"].items())))
    except (KeyError,TypeError,ValueError,AttributeError):
        return False


def exposure(r,p):
    d=r["evidence"]["periods"].get(p)
    if not d:
        return None
    _,sales=sales_amounts(r["income"],p)
    u=d["unitWon"]
    observed=[x["amount"]*u for x in d["rows"] if x["amount"] is not None and x["amount"]>0]
    material=[a for a in observed if (a*2-(u-1))*10>=sales*2+(r["income"]["unitWon"]-1)]
    out={"salesWon":sales,"state":"explicitNoMaterialCustomer" if d.get("explicitNone") else "reportedMaterialAmounts" if material else "noQuantifiedMaterialAmount",
         "disclosedPositiveCount":len(observed),"materialAmountsWon":sorted(material,reverse=True)}
    if material:
        largest=max(material)
        out.update(materialShareBps=round(Fraction(sum(material)*10000,sales)),largestShareBps=round(Fraction(largest*10000,sales)),
                   largestCustomer10PctDeclineSalesEffectBps=round(Fraction(largest*1000,sales)),
                   otherSalesGrowthToOffsetBps=round(Fraction(largest*1000,sales-largest)) if largest<sales else None)
    return out


def compare(current,prior):
    if not valid_report(current):
        return None
    end=date.fromisoformat(current["periodEnd"])
    if not (valid_report(prior) and prior["scope"]==current["scope"] and prior["periodEnd"]==end.replace(year=end.year-1).isoformat() and prior["receipt"]<current["receipt"]):
        prior=None
    a,b=exposure(current,"current"),exposure(current,"comparative")
    old=exposure(prior,"current") if prior else None
    state="priorOriginalPending" if not prior else "priorNotComparable"
    if b and old and all(v["state"] in {"reportedMaterialAmounts","explicitNoMaterialCustomer"} for v in (b,old)):
        state="directMatched" if b["state"]==old["state"] and b["salesWon"]==old["salesWon"] and b["materialAmountsWon"]==old["materialAmountsWon"] else "directMismatch"
    checks=["verifyRepeatOrdersAndAlternativeCustomers"] if a["state"]=="reportedMaterialAmounts" else ["verifyCustomerMixBelowDisclosureThreshold"]
    if state!="directMatched":
        checks.append("reconcileDirectPriorCustomerDisclosure")
    return {"schema":1,"basis":"asFiledMaterialCustomerExposure","usedForValuation":False,"forecastVerified":False,
            "customerIdentityVerified":False,"customerRetentionVerified":False,"allCustomerSalesVerified":False,
            "current":current,"prior":prior,"currentExposure":a,"comparativeExposure":b,"directPriorExposure":old,"comparisonState":state,
            "followupChecks":checks}


@lru_cache(maxsize=1)
def seeds():
    try:
        return json.loads(SEED.read_bytes())
    except (OSError,ValueError):
        return {}


def build(facts,raw,when,previous=None):
    try:
        receipt,scope,end=(facts[k] for k in ("recentReceipt","scope","periodEnd"));day=when.date().isoformat()
        if not facts.get("hasInterim") or not isinstance(facts.get("eventFlags"),list):
            return None
        pr=facts.get("priorPeriodReceipt");e=date.fromisoformat(end)
        current=read_report(raw,receipt,scope,end,day);prior=read_report(raw,pr,scope,e.replace(year=e.year-1).isoformat(),day)
        fresh=current is not None;docs=(raw or {}).get("originalDocuments") or {}
        for old in (previous,seeds().get(receipt)):
            if not isinstance(old,dict) or old.get("usedForValuation") is not False:
                continue
            c,p=old.get("current"),old.get("prior")
            if (not valid_report(c) or (c["receipt"],c["scope"],c["periodEnd"])!=(receipt,scope,end) or c["observedOn"]>day or
                    current and current["documentSha256"]!=c["documentSha256"]):
                continue
            if not current and not (docs.get(receipt) or {}).get("zipBase64"):
                current=c
            if current and not prior and not (docs.get(pr) or {}).get("zipBase64") and valid_report(p) and p["receipt"]==pr and p["observedOn"]<=day:
                prior=p
        if not current:
            return None
        for p,k in (("current","recent"),("comparative","prior")):
            amount=(facts.get(k) or {}).get("salesWon")
            if type(amount) is int and abs(amount-sales_amounts(current["income"],p)[1])*2>current["income"]["unitWon"]:
                return None
        if prior:
            amount=(facts.get("directPrior") or {}).get("salesWon")
            if type(amount) is int and abs(amount-sales_amounts(prior["income"],"current")[1])*2>prior["income"]["unitWon"]:
                return None
        if out:=compare(current,prior):
            return out|{"currentOriginalRechecked":fresh}
    except (KeyError,TypeError,ValueError,AttributeError):
        return None
    return None
