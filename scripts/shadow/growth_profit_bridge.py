"""Reconcile reported operating, non-operating, tax and attributable profit components."""
from datetime import date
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
from growth_cash_drivers import unit
from growth_shareholder_growth import number, expected_dates
from growth_value_scenarios import MAX_SAFE

SEED=Path(__file__).resolve().parents[2]/"research/growth-profit-bridge-originals-2026-12-24.json"
COLS=("quarter","current","priorQuarter","comparative")
PRETAX=r"법인세(?:비용)?차감전(?:순)?(?:이익|손익)(?:\(손실\))?|법인세비용차감전계속사업이익"
TAX=r"법인세비용(?:\(수익\))?|법인세수익"
NET=r"(?:당기|분기|반기)순(?:이익|손익)(?:\(손실\))?"
CONT=r"계속영업(?:이익|손익)(?:\(손실\))?"
DISC=r"중단영업(?:이익|손익)(?:\(손실\))?"
OWNER=r"지배기업(?:의)?소유주(?:지분|에게귀속되는(?:당기|분기|반기)순이익(?:\(손실\))?)?|지배지분순이익|지배기업소유주지분|지배주주순이익"
MINORITY=r"비지배(?:기업소유주)?지분(?:순이익|에귀속되는(?:당기|분기|반기)순이익(?:\(손실\))?)?"
ATTR=re.compile(r"(?:당기|분기|반기)순(?:이익|손익)(?:\(손실\))?의귀속")
GROUPS={
    "financeIncome":r"금융수익|기타금융수익|이자수익",
    "financeCost":r"금융비용|금융원가|기타금융원가|기타금융비용|이자비용",
    "otherIncome":r"기타(?:영업외)?(?:수익|이익)",
    "otherCost":r"기타(?:영업외)?(?:비용|손실)",
    "equityNet":r"지분법(?:투자관련)?손익|관계기업(?:투자)?손익",
    "equityGain":r"지분법이익",
    "equityLoss":r"지분법손실",
    "nonOperatingTotal":r"영업외손익",
}
FINANCE_NOTE=re.compile(r"\d+\.(?:금융수익및금융비용|금융수익과금융비용|금융손익)\((?:연결|별도)\)")
MISSING={"","-","–","—"}


def pack(rr):
    return [{"block":i,"cells":v} for i,v in rr]


def unpack(rr):
    rows=[(x["block"],x["cells"]) for x in rr]
    if not rows or any(type(i) is not int or i<=0 or not isinstance(v,list) or not v or not all(isinstance(s,str) for s in v) for i,v in rows):
        raise ValueError("Invalid rows")
    if [i for i,v in rows]!=sorted(set(i for i,v in rows)):raise ValueError("Invalid ordering")
    return rows


def one(rr,pattern):
    return [r for r in rr if asset.matches(pattern,r[1][0])]


def vector(v,u):
    if len(v)!=5:return None
    nums=[number(s) for s in v[1:]]
    if any(n is None or abs(n)*u>MAX_SAFE for n in nums):return None
    return [n*u for n in nums]


def close(a,b,u,count=2):
    return abs(a-b)*2<=count*(u-1)


def get_statement(blocks,financial):
    end=date.fromisoformat(financial["periodEnd"])
    i=financial["income"]["rows"]["operating"]["block"]
    for g in asset.sections(blocks,asset.INCOME,financial["scope"],asset.PERIOD):
        if g["dates"]!=expected_dates(end) or g["units"]!=[financial["income"]["unitWon"]]:continue
        for table in g["tables"].values():
            hits=[j for j,(k,v) in enumerate(table) if k==i]
            if len(hits)!=1:continue
            return pack(table[hits[0]:])
    return None


def statement(proof,financial):
    """All four columns must reconcile under the same signed presentation."""
    try:
        rr=unpack(proof);u=financial["income"]["unitWon"]
        oi=financial["income"]["rows"]["operating"]
        if rr[0][0]!=oi["block"] or rr[0][1][0]!=oi["label"]:return None
        op=vector(rr[0][1],u)
        if not op or op[1]!=oi["current"]*u or op[3]!=oi["comparative"]*u:return None
        pre=one(rr,PRETAX);tax=one(rr,TAX);net=one(rr,NET)
        if not all(len(x)==1 for x in (pre,tax,net)) or not rr[0][0]<pre[0][0]<tax[0][0]<net[0][0]:return None
        pre_v,tax_v,net_v=[vector(x[0][1],u) for x in (pre,tax,net)]
        if pre_v is None or net_v is None:return None
        tax_blank=tax_v is None and len(tax[0][1])==5 and all(s in MISSING for s in tax[0][1][1:])
        if tax_v is None and not tax_blank:return None
        parts={}
        for _,v in rr[1:]:
            if asset.matches(PRETAX,v[0]):break
            keys=[k for k,p in GROUPS.items() if asset.matches(p,v[0])]
            if len(keys)!=1 or (a:=vector(v,u)) is None:return None
            parts.setdefault(keys[0],[]).append(a)
        if not parts:return None
        if any(len(v)>1 for k,v in parts.items() if k not in {"financeIncome","financeCost"}):return None
        cont=one(rr,CONT);disc=one(rr,DISC)
        if disc and not cont or len(cont)>1 or len(disc)>1:return None
        continuing=vector(cont[0][1],u) if cont else net_v
        discontinued=vector(disc[0][1],u) if disc else None
        if continuing is None or disc and discontinued is None:return None
        if cont and not tax[0][0]<cont[0][0]<net[0][0] or disc and not cont[0][0]<disc[0][0]<net[0][0]:return None
        if not all((close(pre_v[j]-tax_v[j],continuing[j],u,3) if tax_v else pre_v[j]==continuing[j]) and
                   (close(continuing[j]+discontinued[j],net_v[j],u,3) if disc else continuing[j]==net_v[j]) for j in range(4)):return None
        results={}
        for expense_sign in (-1,1):
            for equity_loss_sign in (-1,1):
                cols={}
                for j,col in enumerate(COLS):
                    def amount(k):return sum(v[j] for v in parts.get(k,[]))
                    f_rev=amount("financeIncome");f_cost=expense_sign*amount("financeCost")
                    other=amount("otherIncome")+expense_sign*amount("otherCost")
                    equity=amount("equityNet") if "equityNet" in parts else amount("equityGain")+equity_loss_sign*amount("equityLoss")
                    if "equityNet" in parts and ("equityGain" in parts or "equityLoss" in parts) and not close(equity,amount("equityGain")+equity_loss_sign*amount("equityLoss"),u,3):break
                    effects=f_rev+f_cost+other+equity
                    if "nonOperatingTotal" in parts and not close(effects,amount("nonOperatingTotal"),u,len(parts)+1):break
                    if not close(op[j]+effects,pre_v[j],u,sum(len(v) for v in parts.values())+2):break
                    d={"operatingWon":op[j],"financeIncomeWon":f_rev,"financeCostEffectWon":f_cost,"netFinanceWon":f_rev+f_cost,
                       "otherNetWon":other,"equityMethodNetWon":equity,"pretaxWon":pre_v[j],"pretaxRoundingResidualWon":pre_v[j]-op[j]-effects,
                       "continuingNetWon":continuing[j],"totalNetWon":net_v[j]}
                    if tax_v is not None:
                        d["taxExpenseWon"]=tax_v[j];d["afterTaxRoundingResidualWon"]=continuing[j]-pre_v[j]+tax_v[j]
                        if pre_v[j]>0:d["reportedEffectiveTaxBps"]=round(Fraction(tax_v[j]*10000,pre_v[j]))
                    else:
                        # Same reported pretax and continuing net with a blank tax row is not a reported zero tax.
                        d["taxArithmeticDifferenceWon"]=pre_v[j]-continuing[j]
                    if discontinued is not None:d["discontinuedNetWon"]=discontinued[j]
                    cols[col]=d
                if len(cols)==4:results[json.dumps(cols,sort_keys=True)]=cols
        if len(results)!=1:return None
        out=next(iter(results.values()))
        if financial["scope"]=="OFS":
            for d in out.values():d["attributableNetWon"]=d["totalNetWon"];d["attributionBasis"]="standaloneNet"
        else:
            markers=[i for i,v in rr if ATTR.fullmatch(v[0]) and i>net[0][0]]
            start=markers[0] if len(markers)==1 else net[0][0]
            # Generic parent/minority labels are valid only before the next comprehensive-income section.
            end=next((i for i,v in rr if i>start and "포괄" in v[0]),10**9)
            attributed=[(i,v) for i,v in rr if start<i<end]
            owner=one(attributed,OWNER);minor=one(attributed,MINORITY)
            if len(owner)==1:
                own=vector(owner[0][1],u)
                mn=vector(minor[0][1],u) if len(minor)==1 else None
                if own and all(close(own[j]+mn[j],net_v[j],u,3) if mn else own[j]==net_v[j] for j in range(4)):
                    for j,col in enumerate(COLS):
                        out[col]["attributableNetWon"]=own[j]
                        out[col]["attributionBasis"]="explicitOwnerAndMinority" if mn else "explicitOwnerEqualsTotalMinorityUnprinted"
                        if mn:out[col]["minorityNetWon"]=mn[j]
        return out
    except (TypeError,ValueError,KeyError,IndexError,ArithmeticError):return None


def category(label):
    s=re.sub(r"\((?:금융수익|금융원가|금융비용|\*\d+)\)$","",label)
    if s=="당기손익-공정가치측정금융자산":return "reportedFairValueAssetSource"
    if "평가" in s and "파생" not in s and "금융" in s:return "financialAssetValuation"
    if "배당금" in s:return "dividends"
    if "외환" in s or "외화환산" in s:return "foreignExchange"
    if "파생상품" in s:return "derivatives"
    if "이자" in s or s in {"금융기관예치금","단ㆍ장기대여금","금융기관차입금등"}:return "interestOrFunding"
    if "금융자산처분" in s:return "financialAssetDisposal"
    return "otherReportedFinance"


def finance_table(proof,periods):
    """Accept only fully reconciled finance note subtotals, with independent statement totals."""
    try:
        if not FINANCE_NOTE.fullmatch(proof["heading"]["cells"][0]):return None
        u=unit(proof["unit"]["cells"][-1]);rr=unpack(proof["rows"])
        if not u or not proof["heading"]["block"]<proof["unit"]["block"]<=rr[0][0]:return None
        kind=proof["kind"];groups={};values={}
        if kind=="wide":
            h=[v for i,v in rr]
            if h[0]!=["발생원천금융상품","당분기","전분기"] or h[1]!=["3개월","누적","3개월","누적"] or h[-1][0]!="합계":return None
            detail=rr[2:-1];total=vector(h[-1],u)
            if not detail or total is None:return None
            vals=[]
            for i,v in detail:
                x=vector(v,u)
                if x is None:return None
                vals.append((v[0],x))
            matches=[]
            for side,sign,field in (("income",1,"financeIncomeWon"),("cost",-1,"financeCostEffectWon")):
                if all(close(total[j]*sign,periods[col][field],u,2) and close(sum(v[j] for k,v in vals),total[j],u,len(vals)+1) for j,col in enumerate(COLS)):
                    matches.append((side,sign))
            if len(matches)!=1:return None
            side,sign=matches[0]
            for j,col in enumerate(COLS):
                values[col]={side:{"totalWon":total[j]*sign,"groupsWon":{}}}
                for label,v in vals:
                    group=category(label);d=values[col][side]["groupsWon"];d[group]=d.get(group,0)+v[j]*sign
            return values
        if kind not in {"trailingSubtotals","leadingSubtotals"}:return None
        period=proof["unit"]["cells"][0];cols={"당분기":("quarter","current"),"전분기":("priorQuarter","comparative"),"당반기":("quarter","current"),"전반기":("priorQuarter","comparative")}.get(period)
        if not cols:return None
        idx=[i for i,(_,v) in enumerate(rr[:4]) if v[-2:]==["3개월","누적"]]
        if len(idx)!=1:return None
        side="income";groups={"income":[],"cost":[]};totals={}
        for _,v in rr[idx[0]+1:]:
            label=v[-3] if len(v)>=3 else ""
            if kind=="trailingSubtotals" and label=="순금융수익(비용)":break
            if len(v) not in (3,4):return None
            n=[number(x) for x in v[-2:]]
            if any(x is None or abs(x)*u>MAX_SAFE for x in n):return None
            money=[x*u for x in n]
            if kind=="trailingSubtotals" and label in {"금융수익소계","금융비용소계"}:
                k="income" if label=="금융수익소계" else "cost"
                if k!=side or k in totals:return None
                totals[k]=money;side="cost"
            elif kind=="leadingSubtotals" and len(v)==3 and label in {"금융수익","금융원가","금융비용"}:
                side="income" if label=="금융수익" else "cost"
                if side in totals:return None
                totals[side]=money
            else:
                groups[side].append((label,money))
        if set(totals)!={"income","cost"}:return None
        for j,col in enumerate(cols):
            values[col]={}
            for k,sign,field in (("income",1,"financeIncomeWon"),("cost",-1,"financeCostEffectWon")):
                if not groups[k] or not close(sum(v[j] for s,v in groups[k]),totals[k][j],u,len(groups[k])+1) or not close(sign*totals[k][j],periods[col][field],u,2):return None
                d={"totalWon":sign*totals[k][j],"groupsWon":{}}
                for label,v in groups[k]:
                    group=category(label);d["groupsWon"][group]=d["groupsWon"].get(group,0)+sign*v[j]
                values[col][k]=d
        return values
    except (TypeError,ValueError,KeyError,IndexError,ArithmeticError):return None


def finance_proofs(blocks,financial,periods):
    sr=customer.scoped_rows(blocks,financial["scope"]);found=[]
    for i,k,v,t in sr:
        if k!="heading" or len(v)!=1 or not FINANCE_NOTE.fullmatch(v[0]):continue
        end=next((j for j,k,v,t in sr if j>i and k=="heading"),10**9)
        region=[r for r in sr if i<r[0]<end]
        for table in business.group_tables(region):
            first=table[0][0];units=[(j,w) for j,k,w,t in region if first-5<=j<=first and len(w)<=2 and unit(w[-1])]
            if len(units)!=1:continue
            kinds=[]
            if table[0][1]==["발생원천금융상품","당분기","전분기"]:kinds.append("wide")
            if any("금융수익소계" in v for i,v in table):kinds.append("trailingSubtotals")
            if any(len(v)==3 and v[0]=="금융수익" for i,v in table) and any(len(v)==3 and v[0] in {"금융원가","금융비용"} for i,v in table):kinds.append("leadingSubtotals")
            for kind in kinds:
                p={"heading":pack([(i,v)])[0],"unit":pack(units)[0],"rows":pack(table),"kind":kind}
                if finance_table(p,periods):found.append(p)
    return found


def finance_detail(proofs,periods):
    merged={}
    for p in proofs:
        if not (d:=finance_table(p,periods)):return None
        for col,sides in d.items():
            dest=merged.setdefault(col,{})
            if set(dest)&set(sides):return None
            dest.update(sides)
    if not merged:return {}
    out={}
    for col,sides in merged.items():
        if set(sides)!={"income","cost"}:continue
        groups={}
        for side in sides.values():
            for k,v in side["groupsWon"].items():groups[k]=groups.get(k,0)+v
        out[col]={"netGroupsWon":groups,"statementFinanceWon":periods[col]["netFinanceWon"],
                  "roundingResidualWon":periods[col]["netFinanceWon"]-sum(groups.values()),"hedgeAttributionVerified":False}
    return out


def valid_report(r):
    try:
        if not asset.valid_report(r["financial"]) or not (p:=statement(r["statementProof"],r["financial"])):return False
        scope_suffix="(연결)" if r["financial"]["scope"]=="CFS" else "(별도)"
        if any(not q["heading"]["cells"][0].endswith(scope_suffix) for q in r.get("financeProofs",[])):return False
        f=finance_detail(r.get("financeProofs",[]),p)
        return f is not None
    except (KeyError,TypeError):return False


def read_report(raw,receipt,scope,end,day):
    try:
        e=date.fromisoformat(end);filed=momentum.receipt_day(receipt)
        if scope not in {"CFS","OFS"} or not filed or not e<=filed<date.fromisoformat(day) or (e.month,e.day) not in {(6,30),(9,30)}:return None
        body=notes.verified_body((raw or {}).get("originalDocuments") or {},receipt);source=notes.text_bytes(body)
        f=notes.Blocks();f.feed(source);f.flush()
        financial={"receipt":receipt,"scope":scope,"periodEnd":end,"observedOn":day,"source":notes.PUBLIC+receipt,"documentSha256":notes.sha(body),
                   "balance":asset.parse_balance(f.blocks,scope,e),"income":asset.parse_income(f.blocks,scope,e)}
        if not asset.valid_report(financial) or not (p:=get_statement(f.blocks,financial)) or not (periods:=statement(p,financial)):return None
        n=customer.NestedBlocks();n.feed(source);n.flush()
        proofs=finance_proofs(n.blocks,financial,periods)
        r={"financial":financial,"statementProof":p}
        if proofs and finance_detail(proofs,periods):r["financeProofs"]=proofs
        return r if valid_report(r) else None
    except (KeyError,ValueError,TypeError,OSError,AttributeError):return None


def change(a,b):
    keys={"operatingWon":"operatingChangeWon","netFinanceWon":"netFinanceChangeWon","otherNetWon":"otherChangeWon","equityMethodNetWon":"equityMethodChangeWon",
          "pretaxWon":"pretaxChangeWon","continuingNetWon":"continuingNetChangeWon","totalNetWon":"totalNetChangeWon"}
    out={v:a[k]-b[k] for k,v in keys.items()}
    if "taxExpenseWon" in a and "taxExpenseWon" in b:out["taxEffectChangeWon"]=b["taxExpenseWon"]-a["taxExpenseWon"]
    if "discontinuedNetWon" in a and "discontinuedNetWon" in b:out["discontinuedChangeWon"]=a["discontinuedNetWon"]-b["discontinuedNetWon"]
    out["pretaxBridgeResidualWon"]=out["pretaxChangeWon"]-sum(out[k] for k in ("operatingChangeWon","netFinanceChangeWon","otherChangeWon","equityMethodChangeWon"))
    if "attributableNetWon" in a and "attributableNetWon" in b:
        out["attributableNetChangeWon"]=a["attributableNetWon"]-b["attributableNetWon"]
        out["attributionEffectChangeWon"]=out["attributableNetChangeWon"]-out["totalNetChangeWon"]
    return out


def compare(current,prior):
    if not valid_report(current):return None
    c=current["financial"];e=date.fromisoformat(c["periodEnd"])
    if not valid_report(prior) or prior["financial"]["scope"]!=c["scope"] or prior["financial"]["periodEnd"]!=e.replace(year=e.year-1).isoformat() or prior["financial"]["receipt"]>=c["receipt"]:prior=None
    a=statement(current["statementProof"],c);b=statement(prior["statementProof"],prior["financial"]) if prior else None
    keys=("operatingWon","netFinanceWon","otherNetWon","equityMethodNetWon","pretaxWon","taxExpenseWon","continuingNetWon","totalNetWon","attributableNetWon","discontinuedNetWon")
    state="currentReportComparativeOnly";missing=[];mismatches=[]
    if b:
        pairs=[(a["comparative"],b["current"]),(a["priorQuarter"],b["quarter"])]
        use_units=[c["income"]["unitWon"],prior["financial"]["income"]["unitWon"]]
        for (x,y),period in zip(pairs,("cumulative","quarter"),strict=True):
            for k in keys:
                if k not in x and k not in y:continue
                if k not in x or k not in y:
                    missing.append({"period":period,"field":k,"missing":"currentComparative" if k not in x else "directPrior"})
                elif abs(x[k]-y[k])*2>sum(u-1 for u in use_units):
                    mismatches.append({"period":period,"field":k,"currentComparativeWon":x[k],"directPriorWon":y[k]})
        state="directMismatch" if mismatches else "directPartial" if missing else "directMatched"
    out={"schema":1,"basis":"reportedProfitBridge","usedForValuation":False,"normalizedProfitVerified":False,"futureProfitVerified":False,
         "current":current,"prior":prior,"periods":a,"comparisonState":state}
    if state!="directMismatch":
        out["changes"]={"cumulative":change(a["current"],a["comparative"]),"quarter":change(a["quarter"],a["priorQuarter"])}
    if missing:out["directUnprintedFields"]=missing
    if mismatches:out["directMismatches"]=mismatches
    if f:=finance_detail(current.get("financeProofs",[]),a):out["financeDetails"]=f
    return out


@lru_cache(maxsize=1)
def seeds():
    try:return json.loads(SEED.read_bytes())
    except (OSError,ValueError):return {}


def build(facts,raw,when,previous=None):
    try:
        receipt,scope,end=(facts[k] for k in ("recentReceipt","scope","periodEnd"));day=when.date().isoformat()
        if facts.get("hasInterim") is not True or not isinstance(facts.get("eventFlags"),list) or not all(type((facts.get(k) or {}).get(f)) is int for k in ("recent","prior") for f in ("salesWon","operatingWon")):return None
        pr=facts.get("priorPeriodReceipt");e=date.fromisoformat(end);docs=(raw or {}).get("originalDocuments") or {}
        c=read_report(raw,receipt,scope,end,day);p=read_report(raw,pr,scope,e.replace(year=e.year-1).isoformat(),day);fresh=c is not None
        for old in (previous,seeds().get(receipt)):
            if not isinstance(old,dict) or old.get("usedForValuation") is not False:continue
            for k,rc in (("current",receipt),("prior",pr)):
                r=old.get(k)
                if not valid_report(r) or r["financial"]["receipt"]!=rc or r["financial"]["observedOn"]>day or (docs.get(rc) or {}).get("zipBase64"):continue
                if k=="current" and c is None:c=r
                if k=="prior" and p is None:p=r
        if not c or (c["financial"]["scope"],c["financial"]["periodEnd"])!=(scope,end):return None
        if not asset.matches_facts(c["financial"],facts,"current","recent") or not asset.matches_facts(c["financial"],facts,"comparative","prior"):return None
        if p and (not asset.matches_facts(p["financial"],facts,"current","directPrior") or not asset.matches_facts(p["financial"],facts,"current","prior")):return None
        out=compare(c,p)
        if not out:return None
        for period,f in (("current","recent"),("comparative","prior")):
            d=out["periods"][period]
            for key,field in (("pretaxWon","pretaxWon"),("attributableNetWon","ownerWon")):
                if key in d and type((facts.get(f) or {}).get(field)) is int and not close(d[key],facts[f][field],c["financial"]["income"]["unitWon"],1):return None
        return out|{"currentOriginalRechecked":fresh}
    except (ValueError,KeyError,TypeError,AttributeError):return None
