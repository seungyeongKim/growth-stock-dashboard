"""Bind adjacent DART filings for diagnostics only. Never repair earnings or release a price."""
import re
from datetime import date

import growth_owner_source as src
from growth_owner_source import require, won


def one(values):
    rows=list(values)
    require(len(rows)==1,"ambiguousBridge")
    return rows[0]


def half_receipt(page, parent, year):
    # Use the issuer's own preceding-period selector, never a free-text search.
    history=one(re.findall(r"""(?is)<select[^>]*\bid=["']history["'][^>]*>.*?</select>""",page))
    refs=re.findall(r"(?is)<option\b[^>]*rcpNo=(\d{14})[^>]*>(.*?)</option>",history)
    code=one(ref for ref,caption in refs if ref[:4]==year and
             re.fullmatch(year+r"\.\d\d\.\d\d반기보고서",src.clean(caption)) and
             src.clean(caption)[:10].replace(".","")==ref[:8])
    require(year+"0630"<=code[:8] and code<parent,"halfNotAvailable")
    return code


def annual_eps(tables,statement,profit):
    # Only a single ordinary-share class and a disclosed, unadjusted numerator.
    i,t,u=one((i,t,u)for i,t,u in tables if t and len(t)>=7 and
              (u=="당기(단위:원)" or t[0]==["(단위:주,원)"]) and
              any(r and r[0]=="희석주당순이익" for r in t) and any(r and "가중평균" in r[0]for r in t))
    if t[0]==["","보통주"]:
        require(u=="당기(단위:원)" and [r[0] for r in t[1:]]==[
            "지배기업소유주지분순이익","가중평균유통보통주식수","기본주당순손익",
            "보통주식수주식선택권의잠재적효과","조정된가중평균유통보통주식수","희석주당순이익"] and
            all(len(r)==2 for r in t),"annualCompactShape")
        num,shares,base,extra,adjusted,diluted=[won(r[1])for r in t[1:]]
    else:
        require(len(t)==11 and t[0]==["(단위:주,원)"] and t[1]==["구분","당기","전기"] and
                [r[0]for r in t[2:]]==["보통주당기순이익","조정내역:","보통주희석순이익","발행된가중평균유통보통주식수",
                "조정내역:","주식선택권","희석주당순이익산정을위한가중평균유통보통주식수","희석주당순이익","희석효과"] and
                all(len(r)==3 for r in t[2:]) and t[3][1]==t[6][1]=="" and t[10][1]=="희석","annualBridgeShape")
        num,adj,shares,extra,adjusted,diluted=[won(t[k][1])for k in (2,4,5,7,8,9)]
        require(num==adj,"annualAdjustment")
        base=won(one(r[1] for r in statement if len(r)>=3 and r[0].startswith("기본주당") and r[1]))
    require((num==profit>0 and shares>0 and extra>=0 and shares+extra==adjusted and
             0<diluted<=base),"annualEPSBridge")
    for label,v,count in (("기본",base,shares),("희석",diluted,adjusted)):
        printed=one(won(r[1]) for r in statement if len(r)>=3 and
                    re.fullmatch(label+r"주당(?:순)?(?:이익|손익)(?:\(손실\))?\(단위:원\)",r[0]) and r[1])
        require(v==printed and abs(num-v*count)*2<=count,"annualEPSRounding")
    return {"table":i,"ownerWon":num,"basicShares":shares,"effectShares":extra,
            "dilutedShares":adjusted,"basicWon":base,"dilutedWon":diluted}


def attribution(period):
    fields=("ownerWon","minorityWon","totalWon")
    require(all(type(period.get(k)) is int and abs(period[k])<=src.MAX_WON for k in fields) and
            period["ownerWon"]+period["minorityWon"]==period["totalWon"],"ownerConflict")
    return {k:period[k] for k in fields}


def quarter_bridge(hold, comparative, direct, half, repeated, capital_owner):
    require(hold["resolved"] is False and hold["usedForValuation"] is False and
            hold["basis"]=="priorQuarterOnly","unexpectedHold")
    nine=attribution(direct)
    six=attribution(half)
    require(nine==attribution(comparative) and six==attribution(repeated) and
            capital_owner==six["ownerWon"],"halfAttributionConflict")
    delta={k:nine[k]-six[k] for k in nine}
    old=hold["priorReported"]
    gaps={k:old[k]-delta[k] for k in delta}
    require(all(type(old[k]) is int for k in delta) and type(hold["differenceWon"]) is int and
            delta==attribution(hold["currentComparative"]) and gaps["totalWon"]==0 and
            gaps["ownerWon"]+gaps["minorityWon"]==hold["differenceWon"]!=0,"quarterReconciliation")
    return {"priorNine":nine,"priorHalf":six,"impliedQuarter":delta,"reportedLessImplied":gaps,
            "matchesNewComparative":True,"officialCorrectionConfirmed":False,"usedForValuation":False}


def compensation(tables,annual=False):
    current=one(t for _,t,u in tables if t and t[0]==["","성과인센티브"] and
                any(r[0]=="주식기준보상약정에따라부여된주식선택권의수량" for r in t))
    require(current[1]==["주식기준보상약정의결제방식에대한기술","양도제한주식(RSA)으로지급"],"notRestrictedShares")
    count=won(one(r[1]for r in current if r[0]=="주식기준보상약정에따라부여된주식선택권의수량"))
    dates=("당기(단위:천원)",) if annual else ("당분기말(단위:천원)","당반기말(단위:천원)")
    own=won(one(t[-1][1] for _,t,u in tables if len(t)==5 and t[0]==["","공시금액"] and
                t[-1][0]=="자기주식수" and u in dates))
    require(count>=0 and own>=0,"stockAwardBalance")
    return {"awarded":count,"treasury":own}


def link_awards(half,quarter):
    require(half["treasury"]-quarter["treasury"]==half["awarded"]>0 and quarter["awarded"]==0,
            "awardMovementNotTied")
    return {"half":half,"quarter":quarter,"decrease":half["awarded"],"zeroDilutionAssumed":False}


def award_annual_balance(tables,year):
    x=compensation(tables,annual=True)
    require(x["awarded"]==year["effectShares"],"annualPotential")
    return x


def option_basis(tables,end):
    # Do not substitute the closing balance or last year's EPS basis for a weighted denominator.
    def rows():
        for i,t,u in tables:
            if t and t[0]==["(단위:주)"]:
                t,u=t[1:],t[0][0]
            if (len(t)>3 and t[0]==["주주명","보통주식수","지분율"] and t[-1][0]=="합계" and
                u.endswith("(단위:주)") and len(t[-1])==3 and won(t[-1][1])==end):
                yield i,t
    i,tot=one(rows())
    own=won(one(r[1]for r in tot if r and r[0]=="자기주식"))
    require(0<=own<end==won(tot[-1][1]) and sum(won(r[1])for r in tot[1:-1])==end,"closingShareConflict")
    return {"treasury":own,"periodEndOutstanding":end-own,"shareTable":i}


def crosscheck(company, f, report, read, current_tables, parsed):
    """Load only after the current/prior attribution and statement identity checks passed."""
    import growth_profit_notes as p
    end=f["periodEnd"]
    require(f["scope"]=="CFS" and end.endswith("-09-30") and report["usedForValuation"] is False and
            report["executionEnabled"] is False,"bridgeScope")
    refs=f["receipts"]
    require(report["receipts"]==refs and
            report["scope"]==f["scope"] and report["periodEnd"]==end,"interimPeriod")
    now=str(int(end[:4]))
    before=str(int(now)-1)

    output={"usedForValuation":False,"executionEnabled":False,"currentDilutedRecomputed":False}
    def extra(key,ref,period,with_notes):
        require(ref<refs["recent"] and ref[:8]<=report["asOf"].replace("-","") and ref[:8]>=period.replace("-",""),"basisDate")
        sec=src.bound_sections(read,ref,company["name"],period,"CFS")
        body,proof=sec("reviewIncome")
        require(src.rows(body)[0][-1]==["(단위:원)"],"bridgeScale")
        parsed_page=src.parse_income(body,period,scope="CFS",review_labels=p.normalize_title)
        paper={"receipt":ref,"end":period,"income":proof}
        tables=None
        if with_notes:
            body2,paper["notes"]=sec("notes")
            tables=p.interim_tables(body2,period,"CFS",proof,paper["notes"])
        output[key]=paper
        return parsed_page,src.title_rows(body,period,"income","CFS"),tables
    def half(key,source,year,with_notes=False):
        ref=half_receipt(read(src.public(refs[source])).decode("utf-8-sig"),refs[source],year)
        return extra(key,ref,year+"-06-30",with_notes)

    if report.get("priorQuarterHold"):
        past,_,_=half("priorHalf","prior",before)
        current,_,_=half("half","recent",now)
        doc=output["priorHalf"]
        equity,doc["equity"]=src.bound_sections(read,doc["receipt"],company["name"],doc["end"],"CFS")("equity")
        own=p.equity_owner(equity,doc["end"],past["current"]["totalWon"])
        output["bridge"]=quarter_bridge(report["priorQuarterHold"],parsed["recent"]["comparative"],
                parsed["prior"]["current"],past["current"],current["comparative"],own)
    if report.get("shareRoll"):
        output["closingBasis"]=option_basis(current_tables,report["shareRoll"]["closing"])
    if report.get("cumulativeEPS"):
        h,hrows,tables=half("half","recent",now,True)
        result=link_awards(compensation(tables),compensation(current_tables))
        half_profit=h["current"]["ownerWon"]
        shares=one(t for _,t,u in tables if len(t)==4 and u=="당반기" and t[0]==["","보통주"] and
                   [r[0] for r in t[1:]]==["발행주식수","자기주식수","기본주당이익계산에사용되는가중평균보통주식수"])
        line=one(t for _,t,u in tables if len(t)==5 and t[0]==["","보통주"] and
                 u=="당반기(단위:원)" and [r[0] for r in t[1:]]==[
                 "지배기업소유주지분",shares[-1][0],"기본주당순손익","희석주당이익"])
        pair=p.eps(hrows)
        denominator=won(shares[3][1])
        require(all(len(r)==2 for r in shares+line) and won(shares[1][1])==report["cumulativeEPS"]["current"]["issued"]
                and won(shares[1][1])+won(shares[2][1])==denominator==won(line[2][1])>0 and
                won(line[1][1])==half_profit>0 and
                abs(half_profit-denominator*pair["basicWon"])*2<=denominator and
                pair["basicWon"]==won(line[3][1])==pair["dilutedWon"]==won(line[4][1]),"halfProfitMismatch")
        result.update(halfOwnerWon=half_profit,halfBasicShares=denominator,halfBasicWon=pair["basicWon"],
                      halfDilutedWon=pair["dilutedWon"])
        output["awards"]=result
    return output


def annual_check(company,f,report,read):
    import growth_profit_notes as p
    ref=f["receipts"]["annual"]
    end=str(int(f["periodEnd"][:4])-1)+"-12-31"
    require(report["usedForValuation"] is False and report["executionEnabled"] is False and
            report["receipts"]==f["receipts"] and src.public(ref) in company["sources"] and end.replace("-","")<ref[:8]<=report["asOf"].replace("-","")
            and ref<f["receipts"]["recent"] and f["scope"]=="CFS","annualSource")
    sec=src.bound_sections(read,ref,company["name"],end,"CFS")
    body,main=sec("reviewIncome")
    require(src.rows(body)[0][-1]==["(단위:원)"],"annualUnit")
    parsed=src.parse_income(body,end,scope="CFS",review_labels=p.normalize_title)["annual"]
    amount=(f.get("periods",{}).get("annual") or {}).get("ownerWon")
    require(amount is None or type(amount) is int and amount==parsed["ownerWon"],"yearConflict")
    raw,doc=sec("notes")
    tables=p.interim_tables(raw,end,"CFS",main,doc)
    verified=annual_eps(tables,src.title_rows(body,end,"income","CFS"),parsed["ownerWon"])
    context={}
    if report.get("cumulativeEPS"):
        context["priorAward"]=award_annual_balance(tables,verified)
        require(context["priorAward"]["treasury"]+verified["basicShares"]==report["cumulativeEPS"]["current"]["issued"],
                "yearShareBasisChange")
    if report.get("shareRoll"):
        roll=report["shareRoll"]
        start=option_basis(tables,roll["opening"])
        context["priorClosingBasis"]=start
        bridge=one(t for _,t,u in tables if t and len(t)==5 and t[0]==["(단위:주)"] and
                   t[1]==["구분","주식수","가중평균유통보통주식수"] and
                   len(t[-1])==3 and won(t[-1][-1])==verified["basicShares"] and
                   [r[0]for r in t[2:]]==["기초유통보통주식수","주식선택권행사효과","합계"])
        require(sum(won(r[2])for r in bridge[2:4])==won(bridge[4][2])==verified["basicShares"] and
                won(bridge[2][1])+won(bridge[3][1])==won(bridge[4][1]) and
                start["periodEndOutstanding"]+roll["bonus"]==won(bridge[4][1]),"bonusTie")
        plain=src.clean(raw)
        require("무상증자(1주당2주의비율로신주배정)" in plain and
                "당기와전기의주당이익을새로운유통보통주식수에근거하여재계산" in plain,"unprovenBonus")
        context.update(annualEndOnNewBasis=won(bridge[4][1]),restatedForBonus=True)
    return context | {"receipt":ref,"end":end,"income":main,"notes":doc,"annualEPS":verified,
            "usedForValuation":False,"executionEnabled":False,"carriedForward":False}
