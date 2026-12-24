"""Reported research spending and development assets, not innovation forecasts."""
from datetime import date
from bisect import bisect_left
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import json
import re

import growth_asset_efficiency as asset
import growth_business_evidence as business
import growth_customer_exposure as customer
import growth_filing_notes as notes
import growth_momentum as momentum
from growth_cash_drivers import UNITS
from growth_shareholder_growth import number
from growth_value_scenarios import MAX_SAFE

SEED=Path(__file__).resolve().parents[2]/"research/growth-research-investment-originals-2026-12-24.json"
TOTAL=re.compile(r"연구개발비용(?:합계|계)(?:\((?:주|\*)?\d+\))?")
RATIO=re.compile(r"\(?연구개발비/매출액(?:비율|비중).*")
CAPITAL={"개발비(무형자산)","개발비"}
EXPENSE={"판매비와관리비","판매관리비","제조경비","제조원가","연구개발비(비용)"}
GRANT={"정부보조금","(정부보조금)"}
PERIOD={"당분기":"current","전분기":"comparative","당반기":"current","전반기":"comparative"}
ROLL_CAPTION={"무형자산및영업권의변동내역에대한공시","무형자산에대한세부정보공시"}
START={"기초","기초무형자산및영업권","기초의무형자산및영업권"}
END={"기말","기말무형자산및영업권","기말의무형자산및영업권"}
MOVEMENT=re.compile(r"증가|취득|처분(?:,무형자산및영업권)?|상각|손상|정부보조금상각|기타|대체|사업결합|(?:기타변동|대체|사업결합)(?:을|를)?통한(?:증가\(감소\)|취득),무형자산및영업권")
NO_CFS={"-해당사항없음","해당사항없음","당사는보고서작성기준일현재해당사항이없습니다."}
PROJECT_CAPTION="연구개발비자산화금액-바이오업종공시"


def unit(v):
    m=re.fullmatch(r"\(단위:(원|천원|백만원)(?:,%)?\)",v)
    return UNITS[m[1]] if m else None


def won(report,p,field):
    return report["income"]["rows"][field][p]*report["income"]["unitWon"]


def rounded(a,b,u,count=1):
    return abs(a-b)*2<=count*(u-1)


def rows_of(blocks):
    return [(i,k,[notes.compact(x) for x in v],t) for i,(k,v,t) in enumerate(blocks,1)]


def packed(rows):
    return [{"block":i,"cells":v} for i,v in rows]


def unpack(proof):
    rows=[(r["block"],r["cells"]) for r in proof["rows"]]
    if not rows or any(type(i) is not int or i<1 or not isinstance(v,list) or not v or not all(isinstance(x,str) for x in v) for i,v in rows):
        raise ValueError("Invalid source rows")
    if [i for i,v in rows]!=sorted(set(i for i,v in rows)):
        raise ValueError("Invalid source order")
    return rows


def ratio_rounding(value,total,sales):
    if not re.fullmatch(r"\d+(?:\.\d+)?%?",value) or sales<=0:
        return False
    s=value.rstrip("%");digits=len(s.partition(".")[2])
    return abs(Fraction(total*100,sales)-Fraction(s))<=Fraction(1,2*10**digits)


def business_context(proof,scope,end):
    h=proof["rows"][0]["cells"];p=h[1]
    quarter={9:"3분기",6:"반기"}.get(end.month)
    if h[0] not in {"과목","구분"} or not quarter or quarter not in p or re.search("전분기|전반기|전년",p):
        return False
    years=re.findall(r"20\d{2}",p)
    if years and years!=[str(end.year)]:
        return False
    if not years and not re.search(r"제\d+기",p):
        return False
    c=proof["scopeContext"];text=" ".join(x["text"] for x in c)
    if any(type(x["block"]) is not int or x["block"]<=0 for x in c):
        return False
    if scope=="CFS":
        return bool(re.search(r"연결(?:재무제표)?기준",text)) and not re.search(r"별도(?:재무제표)?기준",text)
    absent=proof["separateEvidence"]
    return "연결" not in text and len(absent)==2 and all(
        type(x["block"]) is int and x["block"]>0 and x["text"] in NO_CFS for x in absent)


def parse_business(proof,report):
    try:
        u=unit(proof["unitPrinted"]);end=date.fromisoformat(report["periodEnd"]);rows=unpack(proof)
        if not u or not business_context(proof,report["scope"],end):return None
        fields={}
        for i,v in rows[1:]:
            prefix=2 if len(v)>2 and v[0] in {"회계처리","회계처리내역","비용의성격별분류","자산계상","비용계상"} else 1
            if len(v)<prefix+1:continue
            label=v[prefix-1];value=v[prefix]
            if TOTAL.fullmatch(label):key="total"
            elif RATIO.fullmatch(label):key="ratio"
            elif label in CAPITAL:key="capitalized"
            elif label in EXPENSE:key=label
            elif label in GRANT:key="grant"
            elif label=="매출액":key="sales"
            else:continue
            if key in fields and fields[key]!=value:return None
            fields[key]=value
        total=number(fields.get("total",""))
        sales=won(report,"current","sales");operating=won(report,"current","operating")
        if total is None or not 0<=total*u<=MAX_SAFE or not ratio_rounding(fields.get("ratio",""),total*u,sales):
            return None
        if "sales" in fields and (number(fields["sales"]) is None or not rounded(number(fields["sales"])*u,sales,u)):
            return None
        out={"basis":"businessSectionReportedResearchCost","researchCostWon":total*u,"salesWon":sales,
             "researchToSalesBps":round(Fraction(total*u*10000,sales)),
             "printedRatio":fields["ratio"],"grantBasis":"unspecified","accountingState":"notReconciled"}
        text=proof["qualifier"]
        if "정부보조금" in text and "차감하기전" in text:out["grantBasis"]="beforeGrant"
        elif "정부과제지원금은차감표시" in text:out["grantBasis"]="afterGrant"
        if "grant" in fields and (g:=number(fields["grant"])) is not None:
            out["reportedGrantSignedWon"]=g*u
        if "capitalized" in fields and (cap:=number(fields["capitalized"])) is not None and cap>=0:
            out["capitalizedWon"]=cap*u
        elif fields.get("capitalized") in {"-","—","–"}:
            out["capitalizedDisclosure"]="dashNotZero"
        expenses=[number(fields[k]) for k in EXPENSE if k in fields]
        if expenses and all(x is not None and x>=0 for x in expenses):
            cost=sum(expenses);cap=out.get("capitalizedWon",0)//u;grant=out.get("reportedGrantSignedWon",0)//u
            if rounded((cost+cap+grant)*u,total*u,u,len(expenses)+3):
                out["accountingState"]="reportedPartsReconciled"
                out["expenseClassifiedWon"]=cost*u
                if "capitalizedWon" in out and total>0:
                    out["capitalizedShareBps"]=round(Fraction(cap*10000,total))
                    if operating>0:out["capitalizedToOperatingProfitBps"]=round(Fraction(cap*u*10000,operating))
        return out
    except (ValueError,TypeError,IndexError,KeyError,ArithmeticError):return None


def business_proof(blocks,report):
    rows=rows_of(blocks);start=[i for i,k,v,t in rows if k=="heading" and v in (["II.사업의내용"],["Ⅱ.사업의내용"])]
    end=[i for i,k,v,t in rows if k=="heading" and v in (["III.재무에관한사항"],["Ⅲ.재무에관한사항"])]
    if len(start)!=1 or len(end)!=1:return None
    region=[r for r in rows if start[0]<r[0]<end[0]]
    absent=[]
    for heading in ("2.연결재무제표","3.연결재무제표주석"):
        hit=[j for j,(_,k,v,t) in enumerate(rows) if k=="heading" and v==[heading]]
        if len(hit)==1 and hit[0]+2<len(rows):
            i,k,v,t=rows[hit[0]+1]
            if k=="text" and len(v)==1 and v[0] in NO_CFS and rows[hit[0]+2][1]=="heading":
                absent.append({"block":i,"text":v[0]})
    found={}
    for table in business.group_tables(region):
        if not 3<=len(table)<=25 or not any(TOTAL.fullmatch(x) for i,v in table for x in v[:2]):continue
        first,last=table[0][0],table[-1][0]
        nearby=[(i,"".join(v)) for i,k,v,t in region if first-4<=i<first or last<i<=last+2]
        units=[s for i,s in nearby if unit(s)]
        if len(units)!=1:continue
        contexts=[{"block":i,"text":s} for i,s in nearby if re.search(r"연결(?:재무제표)?기준|별도(?:재무제표)?기준",s)]
        # A following separate-table caption is not the scope of the preceding table.
        contexts=[x for x in contexts if x["block"]<first or "작성" in x["text"] or "산출" in x["text"]]
        p={"rows":packed(table),"unitPrinted":units[0],"scopeContext":contexts,"separateEvidence":absent,
           "qualifier":" ".join(s for i,s in nearby if i>last)}
        if v:=parse_business(p,report):found[json.dumps(v,sort_keys=True)]=p
    return next(iter(found.values())) if len(found)==1 else None


def note_period(proof):
    i,v=proof["periodRow"]["block"],proof["periodRow"]["cells"]
    return (PERIOD.get(v[0]),unit(v[1])) if type(i) is int and i>0 and len(v)==2 else (None,None)


def parse_note(proof,report,p):
    try:
        period,u=note_period(proof);rows=unpack(proof)
        if proof["kind"]=="project":
            marker=proof["periodRow"]["cells"]
            if p!="current" or proof["caption"]!=PROJECT_CAPTION or len(marker)!=2 or marker[0] not in {"당분기말","당반기말"} or not (u:=unit(marker[1])):return None
            d={v[0]:v[1] for i,v in rows if len(v)==2 and v[0]}
            if not all(sum(1 for i,v in rows if v[0]==k)==1 for k in ("개발비","자산화된개발비에대한설명","잔여상각기간,연구개발비,바이오제약")):return None
            amount=number(d["개발비"]);months=re.fullmatch(r"(\d+)개월",d["잔여상각기간,연구개발비,바이오제약"])
            if amount is None or not 0<=amount*u<=MAX_SAFE or not months or not d["자산화된개발비에대한설명"]:return None
            return {"basis":"reportedSingleDevelopmentProjectAsset","carryingWon":amount*u,"remainingAmortizationMonths":int(months[1]),
                    "reportedDescription":d["자산화된개발비에대한설명"],"commercialReturnVerified":False}
        if period!=p or not u:return None
        if proof["kind"]=="expense":
            if proof["caption"]!="판매비와관리비에대한공시" or ["","3개월","누적"] not in [v for i,v in rows[:3]]:return None
            keys={"연구개발비총지출액":"researchCostWon","개발비자산화":"capitalizedWon","경상개발비":"expenseClassifiedWon"}
            evidence={k:[] for k in keys.values()}
            for i,v in rows:
                if len(v)==3 and v[0] in keys:evidence[keys[v[0]]].append(number(v[2]))
            if any(len(x)!=1 or x[0] is None for x in evidence.values()):return None
            total,capital,expense=(evidence[k][0] for k in keys.values())
            if total<=0 or capital>0 or expense<0 or any(abs(x)*u>MAX_SAFE for x in (total,capital,expense)) or not rounded((total+capital)*u,expense*u,u,3):return None
            sales=won(report,p,"sales");op=won(report,p,"operating")
            return {"basis":"incomeNotesResearchExpense","researchCostWon":total*u,"capitalizedWon":-capital*u,"expenseClassifiedWon":expense*u,
                    "researchToSalesBps":round(Fraction(total*u*10000,sales)),"capitalizedShareBps":round(Fraction(-capital*10000,total)),
                    "capitalizedToOperatingProfitBps":round(Fraction(-capital*u*10000,op)) if op>0 else None}
        if proof["kind"]!="asset" or proof["caption"] not in ROLL_CAPTION:return None
        headers=[(j,v) for j,(i,v) in enumerate(rows[:5]) if v[0]=="" and v.count("개발비")==1]
        if len(headers)!=1:return None
        j,h=headers[0];col=h.index("개발비");inner=False
        if (j>=1 and j+2<len(rows) and rows[j-1][1]==["","영업권이외의무형자산","영업권"]
                and rows[j+1][1][1:]==["내부창출여부","내부창출여부합계"]*len(h)
                and rows[j+2][1][1:]==["내부창출","외부취득"]*len(h)):
            col=3*(col-1)+3;inner=True
        else:
            if h[-1] not in {"무형자산및영업권의분류합계","영업권이외의무형자산의분류합계"}:return None
        starts=[k for k,(i,v) in enumerate(rows) if v[0] in START]
        ends=[k for k,(i,v) in enumerate(rows) if v[0] in END]
        if len(starts)!=1 or len(ends)!=1 or not j<starts[0]<ends[0]:return None
        vals={}
        for i,v in rows[starts[0]:ends[0]+1]:
            if len(v)!=(3*len(h)+2 if inner else len(h)) or v[0] in vals:return None
            if v[0] not in START|END and not MOVEMENT.fullmatch(v[0]):return None
            amount=number(v[col])
            if amount is None:return None
            vals[v[0]]=amount
        start=vals.pop(rows[starts[0]][1][0]);end=vals.pop(rows[ends[0]][1][0])
        if min(start,end)<0 or any(abs(x)*u>MAX_SAFE for x in [start,end,*vals.values()]) or not rounded((start+sum(vals.values()))*u,end*u,u,len(vals)+2):return None
        if any(vals.get(k,0)>0 for k in ("상각","손상")):return None
        out={"basis":"reportedDevelopmentAssetRollforward","openingWon":start*u,"closingWon":end*u,
             "movementsWon":{k:v*u for k,v in vals.items()},"rollforwardResidualWon":(end-start-sum(vals.values()))*u}
        if inner:
            increases=[v for i,v in rows if v[0]=="증가"]
            if len(increases)==1:
                x,y=number(increases[0][col-2]),number(increases[0][col-1])
                if x is not None and y is not None and rounded((x+y)*u,vals["증가"]*u,u,3):
                    out["internalIncreaseWon"]=x*u;out["externalIncreaseWon"]=y*u
        return out
    except (ValueError,TypeError,IndexError,KeyError,ArithmeticError):return None


def note_proofs(blocks,report):
    rows=customer.scoped_rows(blocks,report["scope"]);found={}
    labels=ROLL_CAPTION|{"판매비와관리비에대한공시",PROJECT_CAPTION}
    by_index={i:v for i,k,v,t in rows}
    caption_at={i:v[0] for i,k,v,t in rows if len(v)==1 and v[0] in labels}
    caption_indices=sorted(caption_at)
    for table in business.group_tables(rows):
        first=table[0][0]
        near=[(i,by_index[i]) for i in range(first-5,first) if i in by_index]
        markers=[(i,v) for i,v in near if len(v)==2 and v[0] in set(PERIOD)|{"당분기말","당반기말"} and unit(v[1])]
        if len(markers)!=1:continue
        i,v=markers[0];p=PERIOD.get(v[0],"current")
        captions=[s[0] for j,s in near if len(s)==1 and s[0] in labels]
        # Comparative tables may share a caption with the preceding current table.
        if not captions:
            j=bisect_left(caption_indices,i)-1
            if j>=0 and i-caption_indices[j]<=48:captions=[caption_at[caption_indices[j]]]
        if not captions:continue
        for kind in ("expense","asset","project"):
            proof={"kind":kind,"caption":captions[-1],"periodRow":{"block":i,"cells":v},"rows":packed(table)}
            if result:=parse_note(proof,report,p):
                found.setdefault(kind,{}).setdefault(p,{})[json.dumps(result,sort_keys=True)]=proof
    out={k:{p:next(iter(v.values())) for p,v in periods.items() if len(v)==1} for k,periods in found.items()}
    if project:=out.get("project",{}).get("current"):
        if not (a:=out.get("asset",{}).get("current")) or parse_note(project,report,"current")["carryingWon"]!=parse_note(a,report,"current")["closingWon"]:
            out.pop("project")
    return out


def read_report(raw,receipt,scope,period_end,observed):
    try:
        end=date.fromisoformat(period_end);filed=momentum.receipt_day(receipt)
        if scope not in {"CFS","OFS"} or (end.month,end.day) not in {(6,30),(9,30)} or not filed or not end<=filed<date.fromisoformat(observed):return None
        body=notes.verified_body((raw or {}).get("originalDocuments") or {},receipt);source=notes.text_bytes(body)
        flat=notes.Blocks();flat.feed(source);flat.flush();income=asset.parse_income(flat.blocks,scope,end)
        if not income:return None
        nested=customer.NestedBlocks();nested.feed(source);nested.flush()
        r={"receipt":receipt,"scope":scope,"periodEnd":period_end,"observedOn":observed,"source":notes.PUBLIC+receipt,
           "documentSha256":notes.sha(body),"income":income}
        if p:=business_proof(nested.blocks,r):r["business"]=p
        r["notes"]=note_proofs(nested.blocks,r)
        return r if valid_report(r) else None
    except (ValueError,TypeError,KeyError,OSError,AttributeError):return None


def valid_report(r):
    try:
        end=date.fromisoformat(r["periodEnd"]);filed=momentum.receipt_day(r["receipt"]);i=r["income"]
        return (r["scope"] in {"CFS","OFS"} and (end.month,end.day) in {(6,30),(9,30)} and filed and end<=filed<date.fromisoformat(r["observedOn"])
                and r["source"]==notes.PUBLIC+r["receipt"] and re.fullmatch(r"[0-9a-f]{64}",r["documentSha256"])
                and i["unitWon"] in UNITS.values() and set(i["rows"])==set(asset.INCOME_ROWS)
                and all(asset.matches(asset.INCOME_ROWS[k],v["label"]) and type(v["block"]) is int and v["block"]>0
                        and all(type(v[p]) is int and abs(v[p])*i["unitWon"]<=MAX_SAFE for p in PERIOD.values()) for k,v in i["rows"].items())
                and min(won(r,p,"sales") for p in PERIOD.values())>0
                and (not r.get("business") or parse_business(r["business"],r))
                and set(r["notes"])<={"expense","asset","project"}
                and all(set(v)<={"current","comparative"} and all(k==d["kind"] and parse_note(d,r,p) for p,d in v.items()) for k,v in r["notes"].items())
                and (not r["notes"].get("project") or "current" in r["notes"].get("asset",{}) and
                     parse_note(r["notes"]["project"]["current"],r,"current")["carryingWon"]==parse_note(r["notes"]["asset"]["current"],r,"current")["closingWon"])
                and (bool(r.get("business")) or any("current" in v for v in r["notes"].values())))
    except (ValueError,TypeError,KeyError,AttributeError):return False


def observations(r,p):
    if not r:return {}
    result={k:parse_note(v[p],r,p) for k,v in r["notes"].items() if p in v}
    if p=="current" and "business" in r:result["business"]=parse_business(r["business"],r)
    return result


def compare(current,prior):
    if not valid_report(current):return None
    end=date.fromisoformat(current["periodEnd"])
    if not (valid_report(prior) and prior["scope"]==current["scope"] and prior["periodEnd"]==end.replace(year=end.year-1).isoformat() and prior["receipt"]<current["receipt"]):prior=None
    a,b,d=observations(current,"current"),observations(current,"comparative"),observations(prior,"current")
    out={"schema":1,"basis":"reportedResearchInvestment","usedForValuation":False,"forecastVerified":False,
         "innovationReturnVerified":False,"normalizedProfitVerified":False,"current":current,"prior":prior,
         "currentResearch":a,"asFiledComparative":b,"directPriorResearch":d}
    changes={}
    for k in ("business","expense","asset"):
        if k not in a:continue
        x=a[k];y=d.get(k) or b.get(k)
        if not y:continue
        if k=="business" and (x["grantBasis"]=="unspecified" or x["grantBasis"]!=y["grantBasis"]):continue
        # Direct prior and printed comparative must not disagree.
        if k in d and k in b and d[k]!=b[k]:continue
        field="closingWon" if k=="asset" else "researchCostWon"
        if y[field]>0:
            changes[k]={"source":"directPrior" if k in d else "currentReportComparative","changeWon":x[field]-y[field],
                        "growthBps":round(Fraction((x[field]-y[field])*10000,y[field]))}
            if "researchToSalesBps" in x and "researchToSalesBps" in y:changes[k]["intensityChangeBps"]=x["researchToSalesBps"]-y["researchToSalesBps"]
    out["changes"]=changes
    if "expense" in a and "business" in a:
        out["expenseAndBusinessMatch"]=all(a["expense"].get(k)==a["business"].get(k) for k in ("researchCostWon","capitalizedWon","expenseClassifiedWon"))
    if "asset" in a and "business" in a and "internalIncreaseWon" in a["asset"] and "capitalizedWon" in a["business"]:
        out["developmentIncreaseLessReportedCapitalizationWon"]=a["asset"]["internalIncreaseWon"]-a["business"]["capitalizedWon"]
    out["followupChecks"]=["verifyResearchCommercialConversion"]
    if any(x.get("capitalizedWon",0)>0 for x in a.values()):out["followupChecks"].append("verifyCapitalizedDevelopmentReturn")
    if any(v<0 for k,v in (a.get("asset") or {}).get("movementsWon",{}).items() if k=="손상"):out["followupChecks"].append("verifyDevelopmentImpairment")
    return out


@lru_cache(maxsize=1)
def seeds():
    try:return json.loads(SEED.read_bytes())
    except (OSError,ValueError):return {}


def build(facts,raw,when,previous=None):
    try:
        receipt,scope,end=(facts[k] for k in ("recentReceipt","scope","periodEnd"));day=when.date().isoformat()
        if facts.get("hasInterim") is not True or not isinstance(facts.get("eventFlags"),list) or not all(type((facts.get(k) or {}).get(f)) is int for k in ("recent","prior") for f in ("salesWon","operatingWon")):return None
        pr=facts.get("priorPeriodReceipt");e=date.fromisoformat(end)
        current=read_report(raw,receipt,scope,end,day);prior=read_report(raw,pr,scope,e.replace(year=e.year-1).isoformat(),day)
        fresh=current is not None;docs=(raw or {}).get("originalDocuments") or {}
        for old in (previous,seeds().get(receipt)):
            if not isinstance(old,dict) or old.get("usedForValuation") is not False:continue
            c,p=old.get("current"),old.get("prior")
            if not valid_report(c) or (c["receipt"],c["scope"],c["periodEnd"])!=(receipt,scope,end) or c["observedOn"]>day or current and current["documentSha256"]!=c["documentSha256"]:continue
            if not current and not (docs.get(receipt) or {}).get("zipBase64"):current=c
            if current and not prior and not (docs.get(pr) or {}).get("zipBase64") and valid_report(p) and p["receipt"]==pr and p["observedOn"]<=day:prior=p
        if not current or not asset.matches_facts(current,facts,"current","recent") or not asset.matches_facts(current,facts,"comparative","prior"):return None
        if prior and (not asset.matches_facts(prior,facts,"current","prior") or not asset.matches_facts(prior,facts,"current","directPrior")):return None
        if out:=compare(current,prior):return out|{"currentOriginalRechecked":fresh}
    except (ValueError,TypeError,KeyError,AttributeError):return None
    return None
