"""Reconcile reported business-segment sales and operating profit, not organic growth."""

from datetime import date
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_asset_efficiency as asset
import growth_customer_exposure as customer
import growth_filing_notes as notes
import growth_momentum as momentum
from growth_cash_drivers import UNITS, unit
from growth_shareholder_growth import number
from growth_value_scenarios import MAX_SAFE


SEED=Path(__file__).resolve().parents[2]/"research/growth-segment-profit-originals-2026-12-23.json"
TOTAL={"합계","계","총계","연결후금액","연결조정후","연결","기업전체총계합계"}
ADJUST={"연결조정","내부거래","중요한조정사항","조정사항","연결조정금액"}
LEADING={"","구분","부문","보고부문","영업부문","지역","과목"}
GROSS={"총부문매출","총부문매출액","총매출액","부문매출액"}
SALES={"매출액","매출","수익","영업수익"}
EXTERNAL={"외부매출액","외부고객으로부터의매출액","외부고객으로부터의매출","외부고객으로부터의수익"}
OP=re.compile(r"(?:부문)?영업(?:이익|손익|손실)(?:\(손실\)|\(이익\)|\(손익\))?")
BUSINESS=re.compile(r"영업부문|사업부문|보고부문|부문별보고|부문별매출액|부문당기손익|부문정보")
GEOGRAPHY=re.compile(r"지역별부문|지역별.{0,12}재무현황|지역별영업수익|지역에대한공시")
MISSING={"","-","—","–"}
TECHNOLOGY={"기술수출수익","기술료수익","라이선스수익","라이선스매출"}


def key(v):
    return re.sub(r"\((?:\*\d+|주\d+(?:,\d+)*)\)$","",v)


def mark(v):
    v=v.strip().replace("&cr;","")
    if v.endswith("(당분기)"):return "current"
    if v.endswith("(전분기)"):return "comparative"
    v=v.strip("<>()")
    v=re.sub(r"^(?:[①②③④⑤]|[가-하]\.)","",v)
    if v in ("당분기","당반기") or re.fullmatch(r"제\d+\(당\)(?:3분기|반기)",v) or v.endswith("(당분기)"):
        return "current"
    if v in ("전분기","전반기") or re.fullmatch(r"제\d+\(전\)(?:3분기|반기)",v) or v.endswith("(전분기)"):
        return "comparative"
    return None


def business_rows(blocks,scope):
    if scope!="CFS":
        return []
    active=False;section=False;out=[]
    for i,(kind,cells,t) in enumerate(blocks,1):
        v=[notes.compact(x) for x in cells]
        if kind=="heading" and v:
            if re.fullmatch(r"(?:II|Ⅱ)\.사업의내용",v[0]):
                active=True
            elif re.fullmatch(r"(?:III|Ⅲ)\.재무에관한사항",v[0]):
                active=False
            if active and re.match(r"[1-9]\.",v[0]):
                section=v[0]=="1.사업의개요"
        if active and section:
            out.append((i,kind,v,t))
    return out


def period_context(rows,table,region):
    first=table[0][0]
    near=[(i,v) for i,kind,v,_ in rows if first-8<=i<first]+table[:5]
    units=[(i,v,s) for i,v in near for s in v if unit(s)]
    markers=[(i,v,mark(v[0])) for i,v in near if v and mark(v[0]) and len(v)<=2]
    combined=[(i,v) for i,v in table[:4] if len(v)==3 and tuple(v[1:]) in (("당분기","전분기"),("당반기","전반기"))]
    markers.extend((i,v,"both") for i,v in combined)
    if not units or not markers:
        # Some tables print the period in a two-cell row.
        markers.extend((i,v,mark(v[1])) for i,v in near if len(v)==2 and v[0] in LEADING and mark(v[1]))
    if not units or not markers:
        return None
    ub,uv,up=units[-1]
    pb,pv,p=max(markers,key=lambda x:x[0])
    cues=[(i,v[0]) for i,kind,v,_ in rows if first-80<=i<first and len(v)==1 and
          (BUSINESS.search(v[0]) or GEOGRAPHY.search(v[0]))]
    scope_proof={}
    if region=="business":
        # Only an explicitly consolidated business-section table of segment sales/profit.
        consolidated=[(i,v[0]) for i,_,v,_ in rows if first-35<=i<first and len(v)==1 and
                      "연결회사" in v[0] and ("부문" in v[0] or "운영" in v[0])]
        cues=[(i,v) for i,v in cues if "부문별매출액" in v and "손익" in v]
        if not consolidated:
            return None
        scope_proof={"scopeBlock":consolidated[-1][0],"scopeText":consolidated[-1][1]}
    if not cues or GEOGRAPHY.search(cues[-1][1]):
        return None
    cb,cv=cues[-1]
    return {"region":region,"contextBlock":cb,"contextText":cv,"periodBlock":pb,"periodPrinted":pv,"period":p,
            "unitBlock":ub,"unitPrinted":up,"unitWon":unit(up),**scope_proof}


def valid_context(d):
    try:
        v=d["periodPrinted"]
        p=("both" if len(v)==3 and tuple(v[1:]) in (("당분기","전분기"),("당반기","전반기")) else
           mark(v[1]) if len(v)==2 and v[0] in LEADING else mark(v[0]))
        return (d["region"] in {"notes","business"} and BUSINESS.search(d["contextText"]) and not GEOGRAPHY.search(d["contextText"]) and
                (d["region"]=="notes" or "부문별매출액" in d["contextText"] and "손익" in d["contextText"] and
                 type(d["scopeBlock"]) is int and d["scopeBlock"]>0 and "연결회사" in d["scopeText"] and
                 ("부문" in d["scopeText"] or "운영" in d["scopeText"])) and
                p==d["period"] and p in {"current","comparative","both"} and unit(d["unitPrinted"])==d["unitWon"] and
                all(type(d[k]) is int and d[k]>0 for k in ("contextBlock","periodBlock","unitBlock")))
    except (KeyError,TypeError,IndexError):
        return False


def segment_name(s):
    return (isinstance(s,str) and 0<len(s)<=80 and s not in LEADING|TOTAL|ADJUST and
            not re.search(r"당분기|전분기|3개월|누적|금액|합계|총계|매출액|영업이익|^기타조정|^\d|^\(",s))


def layouts(headers,width,period):
    """Resolve only explicit column headings, including gross/adjustment subtotals."""
    out=[]
    h=[v["cells"] for v in headers]
    # New XBRL layouts: gross and adjustment columns are named separately.
    for j,v in enumerate(h):
        if len(v)<2 or v[0]!="" or not any("중요한조정사항" in s for row in h[:j] for s in row):
            continue
        names=v[1:]
        if len(names)==1 and width==3 and segment_name(names[0]) and any("기업전체총계합계" in s for row in h[:j] for s in row):
            out.append({"kind":"singleAdjusted","segments":names,"columns":[0],"subtotal":None,"adjustment":1,"total":2})
        elif len(names)%2==0:
            n=len(names)//2
            if n>=2 and width==2*n+3 and names[:n]==names[n:] and all(segment_name(s) for s in names[:n]) and len(set(names[:n]))==n:
                out.append({"kind":"multiAdjusted","segments":names[:n],"columns":list(range(n)),"subtotal":n,
                            "adjustmentColumns":list(range(n+1,2*n+1)),"adjustment":2*n+1,"total":2*n+2})
    for j,v in enumerate(h):
        names=v[1:] if v and v[0] in LEADING else v
        if not names or names[-1] not in TOTAL:
            continue
        candidates=[]
        if period=="both" and len(names)==width and len(names)%2==0:
            half=len(names)//2
            candidates=[(names[:half],list(range(half)),"current"),(names[half:],list(range(half,width)),"comparative")]
        elif period!="both":
            if len(names)==width:
                candidates=[(names,list(range(width)),period)]
            elif 2*len(names)==width and j+1<len(h) and h[j+1]==["3개월","누적"]*len(names):
                candidates=[(names,list(range(1,width,2)),period)]
        for labels,cols,p in candidates:
            if labels[-1] not in TOTAL or len(set(labels))!=len(labels):
                continue
            adj=[i for i,s in enumerate(labels[:-1]) if s in ADJUST]
            items=[(s,k) for s,k in zip(labels[:-1],cols[:-1],strict=True) if s not in ADJUST]
            if len(adj)>1 or not items or not all(segment_name(s) for s,k in items):
                continue
            out.append({"kind":"simple","period":p,"segments":[s for s,k in items],"columns":[k for s,k in items],
                        "subtotal":None,"adjustment":cols[adj[0]] if adj else None,"total":cols[-1]})
    # Repeated headers that describe the same columns are not separate evidence.
    return list({json.dumps(x,sort_keys=True):x for x in out}.values())


def close_sum(values,total,u):
    return sum(values)==total if u==1 else abs(sum(values)-total)*2<=len(values)+1


def row_values(v,layout,u,financial,*,revenue=False,income_unit=1):
    if not v or len(v)<2:
        return None
    printed=v[1:];nums=[number(s) for s in printed]
    try:
        parts=[nums[j] for j in layout["columns"]];total=nums[layout["total"]]
        adj=nums[layout["adjustment"]] if layout["adjustment"] is not None else None
        if any(x is None or abs(x)*u>MAX_SAFE for x in parts+[total]) or revenue and (min(parts)<0 or total<=0):
            return None
        if layout["adjustment"] is not None and adj is None and printed[layout["adjustment"]] not in MISSING:
            return None
        if adj is not None and abs(adj)*u>MAX_SAFE:
            return None
        if layout["subtotal"] is not None:
            sub=nums[layout["subtotal"]]
            if sub is None or not close_sum(parts,sub,u):
                return None
            cols=layout["adjustmentColumns"]
            adjustments=[nums[k] for k in cols]
            if any(a is None and printed[k] not in MISSING for k,a in zip(cols,adjustments,strict=True)):
                return None
            if all(a is not None for a in adjustments) and (adj is None or not close_sum(adjustments,adj,u)):
                return None
            if adj is None or not close_sum([sub,adj],total,u):
                return None
        if not close_sum(parts+([adj] if adj is not None else []),total,u):
            return None
        # A segment table total can be the sum of individually rounded printed columns.
        if abs(total*u-financial)*2>(len(parts)+1)*(u-1)+(income_unit-1):
            return None
        return {"partWon":[x*u for x in parts],"adjustmentWon":adj*u if adj is not None else None,
                "reportedTotalWon":total*u,"roundingResidualWon":financial-total*u}
    except (IndexError,TypeError):
        return None


def interpret(proof,income,p):
    try:
        ctx=proof["context"]
        if not valid_context(ctx) or ctx["period"] not in (p,"both"):
            return None
        u=ctx["unitWon"];row=proof["salesRow"];sr=row["cells"];label=key(sr[0])
        if label not in GROSS|SALES|EXTERNAL:
            return None
        if any(type(r["block"]) is not int or r["block"]<=0 or not isinstance(r["cells"],list) or not all(isinstance(v,str) for v in r["cells"]) for r in [*proof["headers"],row,*[proof[k] for k in ("operatingRow","externalRow") if k in proof]]):
            return None
        choices=[x for x in layouts(proof["headers"],len(sr)-1,ctx["period"]) if x.get("period",p)==p]
        if len(choices)!=1:
            return None
        layout=choices[0];iu=income["unitWon"];fin_sales=income["rows"]["sales"][p]*iu;fin_op=income["rows"]["operating"][p]*iu
        sales=row_values(sr,layout,u,fin_sales,revenue=True,income_unit=iu)
        if not sales:
            return None
        op=None
        if r:=proof.get("operatingRow"):
            if not OP.fullmatch(key(r["cells"][0])):
                return None
            op=row_values(r["cells"],layout,u,fin_op,income_unit=iu)
        ext=None
        if r:=proof.get("externalRow"):
            if key(r["cells"][0]) not in EXTERNAL:
                return None
            # Complex reconciliation columns refer to gross revenue; do not infer external amounts.
            if layout["kind"]=="simple":
                ext=row_values(r["cells"],layout,u,fin_sales,revenue=True,income_unit=iu)
        basis="reportedExternalRevenue" if label in EXTERNAL else "reportedSegmentRevenueBeforeReconciliation"
        items=[]
        for j,n in enumerate(layout["segments"]):
            item={"label":n,"salesWon":sales["partWon"][j]}
            if ext:
                item["externalSalesWon"]=ext["partWon"][j]
            if op:
                item["operatingWon"]=op["partWon"][j]
                if item["salesWon"]>0:
                    item["operatingMarginBps"]=round(Fraction(item["operatingWon"]*10000,item["salesWon"]))
            items.append(item)
        out={"basis":basis,"layout":layout["kind"],"unitWon":u,"segments":items,"financialSalesWon":fin_sales,
             "reportedSalesTotalWon":sales["reportedTotalWon"],"reportedSalesAdjustmentWon":sales["adjustmentWon"],
             "salesRoundingResidualWon":sales["roundingResidualWon"],"operatingProof":"matched" if op else "unverified"}
        if op:
            vals=op["partWon"];positive=sum(x for x in vals if x>0);losses=-sum(x for x in vals if x<0)
            out.update(financialOperatingWon=fin_op,reportedOperatingTotalWon=op["reportedTotalWon"],
                       reportedOperatingAdjustmentWon=op["adjustmentWon"],operatingRoundingResidualWon=op["roundingResidualWon"],
                       positiveSegmentOperatingWon=positive,lossSegmentOperatingWon=losses)
            if positive:
                leader=max(items,key=lambda x:x["operatingWon"])
                out.update(largestPositiveSegment=leader["label"],largestPositiveProfitShareBps=round(Fraction(leader["operatingWon"]*10000,positive)),
                           lossOffsetOfPositiveProfitBps=round(Fraction(losses*10000,positive)))
        return out
    except (ValueError,KeyError,TypeError,ArithmeticError,IndexError):
        return None


def parse(blocks,scope,income):
    found={"current":[],"comparative":[]}
    for region,rows in (("notes",customer.scoped_rows(blocks,scope)),("business",business_rows(blocks,scope))):
        tables={}
        for i,k,v,t in rows:
            if k=="row" and t is not None:
                tables.setdefault(t,[]).append((i,v))
        for table in tables.values():
            if len(table)<2 or len(table)>50:
                continue
            possibles=[(j,i,v) for j,(i,v) in enumerate(table) if len(v)>=2 and key(v[0]) in GROSS|SALES|EXTERNAL]
            for labels in (GROSS,SALES,EXTERNAL):
                selected=[r for r in possibles if key(r[2][0]) in labels]
                if selected:
                    break
            if len(selected)!=1:
                continue
            j,i,v=selected[0]
            if j<1 or j>12 or (ctx:=period_context(rows,table,region)) is None:
                continue
            def packed(r):
                return {"block":r[0],"cells":r[1]}
            proof={"context":ctx,"headers":[packed(r) for r in table[:j]],"salesRow":packed((i,v))}
            ops=[r for r in table[j+1:] if OP.fullmatch(key(r[1][0]))]
            ext=[r for r in table[j+1:] if key(r[1][0]) in EXTERNAL]
            if len(ops)==1:
                proof["operatingRow"]=packed(ops[0])
            if len(ext)==1:
                proof["externalRow"]=packed(ext[0])
            for p in found:
                if d:=interpret(proof,income,p):
                    found[p].append((proof,d))
    result={}
    for p,candidates in found.items():
        full=[x for x in candidates if x[1]["operatingProof"]=="matched"]
        choices=full or candidates
        # Do not pick a conflicting reportable-segment table or substitute a geographical table.
        unique={json.dumps(d,sort_keys=True):(pr,d) for pr,d in choices}
        if len(unique)==1:
            result[p]=next(iter(unique.values()))[0]
    return result


def technology_amount(proof,income,p):
    """A revenue-disaggregation line is not a normalized or recurring earnings adjustment."""
    try:
        h=proof["header"]["cells"];v=proof["revenueRow"]["cells"];u=proof["unitWon"]
        if (unit(proof["unitPrinted"])!=u or mark(proof["periodPrinted"])!=p or
                not all(type(x) is int and x>0 for x in (proof["header"]["block"],proof["revenueRow"]["block"],proof["unitBlock"],proof["periodBlock"])) or
                not h or h[0]!="" or h[-1] not in TOTAL|{"제품과용역합계","수익합계"} or len(h)!=len(v) or v[0] not in SALES):
            return None
        cols=[j for j,k in enumerate(h) if k in TECHNOLOGY]
        amounts=[number(x) for x in v[1:]]
        if len(cols)!=1 or len(set(h[1:]))!=len(h)-1 or any(x is None or x<0 or x*u>MAX_SAFE for x in amounts):
            return None
        total=income["rows"]["sales"][p]*income["unitWon"]
        if not close_sum(amounts[:-1],amounts[-1],u) or abs(amounts[-1]*u-total)*2>len(amounts)*(u-1)+income["unitWon"]-1:
            return None
        value=amounts[cols[0]-1]*u
        return {"label":h[cols[0]],"reportedRevenueWon":value,"financialSalesWon":total,"shareBps":round(Fraction(value*10000,total))}
    except (KeyError,TypeError,ValueError,IndexError,ArithmeticError):
        return None


def technology_revenue(blocks,scope,income):
    rows=customer.scoped_rows(blocks,scope);tables={};results={}
    for i,k,v,t in rows:
        if k=="row" and t is not None:tables.setdefault(t,[]).append((i,v))
    for table in tables.values():
        first=table[0][0];context=[(i,v) for i,_,v,_ in rows if first-6<=i<first]+table[:2]
        markers=[(i,v[0],mark(v[0])) for i,v in context if len(v)<=2 and v and mark(v[0])]
        units=[(i,x,unit(x)) for i,v in context for x in v if unit(x)]
        headers=[(i,v) for i,v in table if set(v)&TECHNOLOGY and v[0]==""]
        if len(headers)!=1 or not markers or not units:continue
        h,v=headers[0];rs=[(i,w) for i,w in table if i>h and len(w)==len(v) and w[0] in SALES]
        if len(rs)!=1:continue
        pb,pv,p=markers[-1];ub,up,u=units[-1];i,w=rs[0]
        proof={"header":{"block":h,"cells":v},"revenueRow":{"block":i,"cells":w},"unitWon":u,"unitPrinted":up,"unitBlock":ub,
               "periodPrinted":pv,"periodBlock":pb}
        if value:=technology_amount(proof,income,p):
            results.setdefault(p,{})[json.dumps(value,sort_keys=True)]=proof
    return {p:next(iter(v.values())) for p,v in results.items() if len(v)==1}


def read_report(raw,receipt,scope,period_end,observed):
    try:
        end=date.fromisoformat(period_end);filed=momentum.receipt_day(receipt)
        if scope not in {"CFS","OFS"} or (end.month,end.day) not in {(6,30),(9,30)} or not filed or not end<=filed<date.fromisoformat(observed):
            return None
        body=notes.verified_body((raw or {}).get("originalDocuments") or {},receipt);source=notes.text_bytes(body)
        parser=notes.Blocks();parser.feed(source);parser.flush()
        income=asset.parse_income(parser.blocks,scope,end)
        if not income:
            return None
        periods=parse(parser.blocks,scope,income);layout="flat";chosen=parser.blocks
        if "current" not in periods or interpret(periods["current"],income,"current")["operatingProof"]!="matched":
            nested=customer.NestedBlocks();nested.feed(source);nested.flush()
            n=parse(nested.blocks,scope,income)
            if "current" in n and ("current" not in periods or interpret(n["current"],income,"current")["operatingProof"]=="matched"):
                periods=n;layout="nested";chosen=nested.blocks
        if "current" in periods:
            r={"receipt":receipt,"scope":scope,"periodEnd":period_end,"observedOn":observed,
               "source":notes.PUBLIC+receipt,"documentSha256":notes.sha(body),"income":income,"periods":periods,"noteLayout":layout}
            if tech:=technology_revenue(chosen,scope,income):
                r["technologyRevenue"]=tech
            return r if valid_report(r) else None
    except (ValueError,KeyError,TypeError,OSError,AttributeError):
        return None
    return None


def valid_report(r):
    try:
        end=date.fromisoformat(r["periodEnd"]);filed=momentum.receipt_day(r["receipt"]);i=r["income"]
        return (r["scope"] in {"CFS","OFS"} and (end.month,end.day) in {(6,30),(9,30)} and filed and end<=filed<date.fromisoformat(r["observedOn"]) and
                r["source"]==notes.PUBLIC+r["receipt"] and re.fullmatch(r"[0-9a-f]{64}",r["documentSha256"]) and r["noteLayout"] in {"flat","nested"} and
                i["unitWon"] in UNITS.values() and set(i["rows"])==set(asset.INCOME_ROWS) and
                all(asset.matches(asset.INCOME_ROWS[k],v["label"]) and type(v["block"]) is int and v["block"]>0 and
                    all(type(v[p]) is int and abs(v[p])*i["unitWon"]<=MAX_SAFE for p in ("current","comparative")) for k,v in i["rows"].items()) and
                min(i["rows"]["sales"][p] for p in ("current","comparative"))>0 and
                "current" in r["periods"] and set(r["periods"])<={"current","comparative"} and
                all((r["scope"]=="CFS" or d["context"]["region"]=="notes") and interpret(d,i,p) for p,d in r["periods"].items()) and
                set(r.get("technologyRevenue",{}))<={"current","comparative"} and all(technology_amount(d,i,p) for p,d in r.get("technologyRevenue",{}).items()))
    except (KeyError,ValueError,TypeError,AttributeError):
        return False


def period(r,p):
    return interpret(r["periods"][p],r["income"],p) if r and p in r["periods"] else None


def comparable(a,b):
    return a and b and a["basis"]==b["basis"] and {x["label"] for x in a["segments"]}=={x["label"] for x in b["segments"]}


def direct_state(b,old):
    if not comparable(b,old):
        return "directNotComparable"
    values={x["label"]:x for x in old["segments"]}
    tolerance=b["unitWon"]+old["unitWon"]-2
    if (abs(b["financialSalesWon"]-old["financialSalesWon"])*2>tolerance or
            any(abs(x["salesWon"]-values[x["label"]]["salesWon"])*2>tolerance for x in b["segments"])):
        return "directMismatch"
    if b["operatingProof"]!="matched" or old["operatingProof"]!="matched":
        return "directSalesMatchedProfitPending"
    if (abs(b["financialOperatingWon"]-old["financialOperatingWon"])*2>tolerance or
            any(abs(x["operatingWon"]-values[x["label"]]["operatingWon"])*2>tolerance for x in b["segments"])):
        return "directMismatch"
    for k in ("reportedSalesAdjustmentWon","reportedOperatingAdjustmentWon"):
        x,y=b[k],old[k]
        if x is None and y is not None or y is None and x is not None:
            return "directNotComparable"
        if x is not None and abs(x-y)*2>tolerance:
            return "directMismatch"
    return "directMatched"


def bridge(a,b):
    if not comparable(a,b) or a["operatingProof"]!="matched" or b["operatingProof"]!="matched":
        return None
    old={x["label"]:x for x in b["segments"]}
    changes=[]
    for x in a["segments"]:
        p=old[x["label"]]
        item={"label":x["label"],"salesChangeWon":x["salesWon"]-p["salesWon"],"operatingChangeWon":x["operatingWon"]-p["operatingWon"]}
        if "operatingMarginBps" in x and "operatingMarginBps" in p:
            item["marginChangeBps"]=x["operatingMarginBps"]-p["operatingMarginBps"]
        changes.append(item)
    total=a["financialOperatingWon"]-b["financialOperatingWon"]
    remainder=total-sum(x["operatingChangeWon"] for x in changes)
    return {"operatingChangeWon":total,"segments":changes,"reconciliationAndRoundingResidualWon":remainder,
            "priorLargestSalesSegment":max(b["segments"],key=lambda x:x["salesWon"])["label"]}


def compare(current,prior):
    if not valid_report(current) or (a:=period(current,"current"))["operatingProof"]!="matched":
        return None
    end=date.fromisoformat(current["periodEnd"])
    if not (valid_report(prior) and prior["scope"]==current["scope"] and prior["periodEnd"]==end.replace(year=end.year-1).isoformat() and prior["receipt"]<current["receipt"]):
        prior=None
    b,old=period(current,"comparative"),period(prior,"current")
    state=direct_state(b,old) if prior else "priorOriginalPending"
    out={"schema":1,"basis":"asFiledBusinessSegmentProfit","usedForValuation":False,"organicGrowthVerified":False,
         "forecastVerified":False,"segmentProfitRecurringVerified":False,"current":current,"prior":prior,
         "currentPeriod":a,"comparativePeriod":b,"directPriorPeriod":old,"comparisonState":state}
    if state not in {"directMismatch","directNotComparable"} and (change:=bridge(a,b)):
        out["operatingChangeBridge"]=change
    tech={p:technology_amount(d,current["income"],p) for p,d in current.get("technologyRevenue",{}).items()}
    if tech:
        driver={"periods":tech,"recurringRevenueVerified":False,"usedForValuation":False}
        if "current" in tech and "comparative" in tech and tech["current"]["label"]==tech["comparative"]["label"]:
            x,y=tech["current"],tech["comparative"]
            change=x["reportedRevenueWon"]-y["reportedRevenueWon"]
            total=x["financialSalesWon"]-y["financialSalesWon"]
            remaining=x["financialSalesWon"]-x["reportedRevenueWon"]
            old_remaining=y["financialSalesWon"]-y["reportedRevenueWon"]
            driver["asFiledRevenueChange"]={"reportedLineChangeWon":change,"totalSalesChangeWon":total,
                                              "currentSalesExcludingLineWon":remaining,"comparativeSalesExcludingLineWon":old_remaining,
                                              "lineShareOfPositiveSalesChangeBps":round(Fraction(change*10000,total)) if total>0 and change>=0 else None,
                                              "remainingSalesGrowthBps":round(Fraction((remaining-old_remaining)*10000,old_remaining)) if old_remaining>0 else None}
        out["reportedTechnologyRevenue"]=driver
    checks=[]
    if len(a["segments"])==1:checks.append("singleReportableSegment")
    elif sum(x["operatingWon"]>0 for x in a["segments"])==1:checks.append("verifyPrimaryProfitDurability")
    if a["lossSegmentOperatingWon"]>0:checks.append("verifyLossSegmentRecovery")
    if state!="directMatched":checks.append("reconcileDirectPriorSegmentProfit")
    if change:=out.get("operatingChangeBridge"):
        if change["operatingChangeWon"]>0 and any(r["operatingChangeWon"]<0 for r in change["segments"]):
            checks.append("companyProfitGrowthMasksSegmentDecline")
    if "current" in tech and "comparative" in tech and tech["current"]["label"]==tech["comparative"]["label"] and tech["current"]["reportedRevenueWon"]>tech["comparative"]["reportedRevenueWon"]:
        checks.append("verifyTechnologyRevenueRepeatability")
    out["followupChecks"]=checks
    return out


@lru_cache(maxsize=1)
def seeds():
    try:return json.loads(SEED.read_bytes())
    except (OSError,ValueError):return {}


def build(facts,raw,when,previous=None):
    try:
        receipt,scope,end=(facts[k] for k in ("recentReceipt","scope","periodEnd"));day=when.date().isoformat()
        if facts.get("hasInterim") is not True or not isinstance(facts.get("eventFlags"),list):
            return None
        if not all(type((facts.get(k) or {}).get(field)) is int
                   for k in ("recent","prior") for field in ("salesWon","operatingWon")):
            return None
        pr=facts.get("priorPeriodReceipt");e=date.fromisoformat(end)
        current=read_report(raw,receipt,scope,end,day);prior=read_report(raw,pr,scope,e.replace(year=e.year-1).isoformat(),day)
        fresh=current is not None;docs=(raw or {}).get("originalDocuments") or {}
        for old in (previous,seeds().get(receipt)):
            if not isinstance(old,dict) or old.get("usedForValuation") is not False:continue
            c,p=old.get("current"),old.get("prior")
            if (not valid_report(c) or (c["receipt"],c["scope"],c["periodEnd"])!=(receipt,scope,end) or c["observedOn"]>day or
                    current and current["documentSha256"]!=c["documentSha256"]):continue
            if not current and not (docs.get(receipt) or {}).get("zipBase64"):current=c
            if current and not prior and not (docs.get(pr) or {}).get("zipBase64") and valid_report(p) and p["receipt"]==pr and p["observedOn"]<=day:prior=p
        if not current or not asset.matches_facts(current,facts,"current","recent") or not asset.matches_facts(current,facts,"comparative","prior"):return None
        if prior and not asset.matches_facts(prior,facts,"current","prior"):return None
        if prior and not asset.matches_facts(prior,facts,"current","directPrior"):return None
        if out:=compare(current,prior):return out|{"currentOriginalRechecked":fresh}
    except (KeyError,TypeError,ValueError,AttributeError):
        return None
    return None
