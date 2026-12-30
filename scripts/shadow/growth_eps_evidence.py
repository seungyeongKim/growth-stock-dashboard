"""Receipt-bound YTD note cross-checks. Only evidence, never inputs to the pricing model."""
import re
from datetime import date

import growth_owner_source as src
from growth_owner_source import require, won
from growth_interim_bridge import one, half_receipt


def unique(tables, first, labels):
    return one((i, t, u) for i,t,u in tables if t[0]==first and [r[0] for r in t[1:]]==labels)


def rounded(profit, shares, printed):
    require(0 < shares <= 2**53-1 and abs(profit - shares*printed)*2 < shares, "roundingConflict")


def signed(x):
    return 0 if x=="-" else won(x)


def pair(tables, text, period, profit, eps, quarter=None):
    """Require the statement's owner profit, cumulative labels and explicit diluted bridge."""
    stage="분기" if period.endswith("09-30") else "반기"
    header=["구분","당"+stage,"전"+stage]
    prefix=["3개월","누적"]*2
    base, diluted = eps["basicWon"],eps["dilutedWon"]
    check={"profitWon":profit,"basicWon":base,"dilutedWon":diluted}

    def finish(method, i, j, shares, extra=0, adjustment=0):
        require(0<profit+adjustment<=2**53-1 and profit>0 and base>=diluted>0 and extra>=0 and i!=j,"epsRange")
        rounded(profit,shares,base)
        rounded(profit+adjustment,shares+extra,diluted)
        return dict(check,method=method,baseTable=i,adjustmentTable=j,basicShares=shares,
                    addedShares=extra,adjustmentWon=adjustment,dilutedShares=shares+extra)

    if "회사는잠재적보통주를발행하지않았으므로기본주당이익과희석주당이익은동일합니다." in text:
        h=[["","주식의종류"],["","보통주"],["","3개월","누적"]]
        i,t,u=one((i,t,u) for i,t,u in tables if t[:3]==h and u=="당"+stage+"(단위:원)" and
                  [r[0] for r in t[3:]]==["기본주당이익계산에사용되는,지배기업의보통주에귀속되는이익(손실)",
                  "가중평균유통보통주식수(단위:주)","기본주당이익(손실)합계"])
        j,w,_=one((j,w,u) for j,w,u in tables if w[:3]==h and u=="당"+stage and [r[0]for r in w[3:]]==
                  ["기초발행주식수","가중평균자기주식수","기본주당이익계산에사용되는가중평균보통주식수"])
        require(all(len(v)==3 for v in t[3:]+w[3:]) and won(t[3][2])==profit and won(t[5][2])==base==diluted
                and won(w[3][2])+signed(w[4][2])==won(w[5][2])==won(t[4][2]),"ordinaryTie")
        return finish("noPotential",i,j,won(t[4][2]))

    if "회사는희석화증권이없으며,당"+stage+"및전"+stage+"중기본주당이익과희석주당이익은동일합니다." in text:
        i,t,_=unique(tables,header,[stage+"순이익","가중평균유통보통주식수","기본및희석주당순이익"])
        j,w,_=one((j,w,u)for j,w,u in tables if w[:2]==[["(단위:주)"],header] and
                  [v[0]for v in w[2:]]==["기초유통보통주식수","가중평균유통보통주식수"])
        require(all(len(r)==3 for r in t[1:]+w[2:]) and [v[1][-1:]for v in t[1:]]==["원","주","원"] and
                won(t[1][1][:-1])==profit and won(t[3][1][:-1])==base==diluted and
                won(t[2][1][:-1])==won(w[2][1])==won(w[3][1]),"jointTie")
        return finish("noSecurities",i,j,won(w[3][1]))

    if "전환사채의전환가정" in text:
        i,t,_=unique(tables,["(단위:주,원)"],["구분",stage+"순이익","가중평균유통주식수","기본주당이익"])
        j,x,_=unique(tables,["(단위:주,원)"],["구분","보통주"+stage+"순이익","전환사채에대한이자비용(법인세효과차감후)",
                 "희석주당이익을산정하기위한순이익(A)","가중평균유통주식수","전환사채의전환가정",
                 "희석주당이익을산정하기위한가중평균유통주식수(B)","희석주당이익(C=A/B)"])
        _,w,_=one((k,v,u) for k,v,u in tables if v[0]==["(단위:주,일,원)"] and
                 [r[0] for r in v[1:]]==["구분","기초","가중평균유통보통주식수"] and
                 len(v[2])==5 and v[2][2]==period[:4]+"-01-01")
        start=date.fromisoformat(period).replace(month=1,day=1)
        days=(date.fromisoformat(period)-start).days+1
        require(t[1]==x[1]==header and all(len(r)==3 for r in t[2:]+x[2:]) and
                w[1]==["구분","주식수","일자","일수","적수"] and len(w[2])==5 and len(w[3])==2,"bondColumns")
        shares=won(t[3][1])
        interest,converted=won(x[3][1]),won(x[6][1])
        require(w[2][2]==start.isoformat() and won(w[2][3])==days and won(w[2][4])==shares*days and
                won(w[2][1])==won(w[3][1])==shares==won(x[5][1]) and won(t[2][1])==profit==won(x[2][1]) and
                interest>0 and converted>0 and won(x[4][1])==profit+interest and shares+converted==won(x[7][1])
                and won(t[4][1])==base and won(x[8][1])==diluted,"conversionBridge")
        return finish("bond",i,j,shares,converted,interest)

    def columns(labels):
        k,v,u=one((k,v,u) for k,v,u in tables if v[:2]==[header,prefix] and [r[0] for r in v[2:]]==labels)
        require(all(len(r)==5 for r in v[2:]),"ytdShape")
        return k,v,u

    if "지배주주보통주당기순이익" in text:
        owner="지배주주보통주당기순이익"
        i,t,u=columns([owner,"가중평균유통보통주식수(주1)","기본보통주주당순이익"])
        j,x,v=columns([owner,"희석주당이익산정을위한순이익","발행된가중평균유통보통주식수","조정내역",
                         "주식선택권","희석주당이익산정을위한가중평균유통보통주식수","희석주당이익"])
        shares=won(t[3][2])
        require(u==v=="(단위:원,주)" and won(t[2][2])==won(x[2][2])==profit and
                shares==won(x[4][2])==won(x[7][2]) and x[5][2]=="" and x[6][2]=="-" and
                won(t[4][2])==base and won(x[8][2])==diluted,"parentBridge")
        return finish("owner",i,j,shares,0,won(x[3][2])-profit)

    i,t,_=columns([stage+"순손실" if stage=="분기" else stage+"순이익(손실)",
                     "가중평균유통보통주식수(주)" if stage=="분기" else "가중평균유통보통주식수","기본주당순손익(원)" if stage=="분기" else "기본주당손익"])
    j,x,_=one((j,x,u)for j,x,u in tables if x[:2]==[header[:2],prefix[:2]] and [r[0]for r in x[2:]]==[
        "보통주기본주당이익산출에사용된"+stage+"순이익","보통주희석주당이익산출에사용된"+stage+"순이익",
        "기본주당"+("손익" if stage=="분기" else "이익")+"산출에사용된가중평균보통주식수",
        "보통주로전환된것으로간주된가중평균주식수:","-주식매수선택권","희석주당이익산출에사용된가중평균보통주식수","희석주당순손익" if stage=="분기" else "희석주당이익"])
    require("(단위:원,주)."+ "".join(header) + "".join(prefix)+t[2][0] in text and
            all(len(r)==3 for r in x[2:5]+x[6:]) and len(x[5])==1 and won(x[2][2])==profit==won(x[3][2])
            and won(x[4][2])==won(t[3][2]) and won(x[4][2])+won(x[6][2])==won(x[7][2]) and
            won(x[8][2])==diluted,"optionBridge")
    other,eps=won(t[2][2]),won(t[4][2])
    rounded(other,won(t[3][2]),eps)
    if (other,eps)!=(profit,base):
        require(other<0<profit and eps<0<base and won(x[2][1])==quarter==won(x[3][1]) and
                won(t[2][1])-quarter==other-profit,"inconsistentQuarterGap")
        check.update(conflictingProfitWon=other,conflictingBasicWon=eps,quarterWon=quarter,noteQuarterWon=won(t[2][1]))
    return finish("options",i,j,won(x[4][2]),won(x[6][2]))


def previous_year(tables, text, annual, notes, profit, eps, period):
    """A prior annual denominator can identify a change, but never validate a current EPS."""
    h=["구분","당기","전기"]
    require(eps["basicWon"]==eps["dilutedWon"]>0 and profit>0,"priorEPS")
    if "당기말현재당사가보유하고있는희석성잠재적보통주로는주식선택권이있습니다.당기중잠재적보통주에대해희석효과가발생하지않아" in annual:
        i,t,_=unique(notes,h,["가.당기순이익","나.가중평균유통주식수","다.주당이익(가÷나)"])
        _,w,_=unique(tables,["구분","당분기말","전기말"],["주식수","자본금"])
        cancel=one(set(re.findall(r"자기주식([\d,]+)주무상소각을결의하였으며(\d{4})년(\d+)월(\d+)일소각처리가완료되었습니다",text)))
        changed=won(cancel[0])
        endShares,startShares=[won(v.removesuffix("주"))for v in w[1][1:]]
        require(date.fromisoformat(period).replace(month=1,day=1)<=date(*map(int,cancel[1:]))<=date.fromisoformat(period)
                and startShares-endShares==changed>0 and endShares==won(t[2][1]),"cancellationTie")
        method="cancelled"
    else:
        require("잠재적보통주인전환사채로인한희석화효과가없으므로당기및전기의희석주당순이익은기본주당순이익과동일합니다." in annual,"noAnnualSupport")
        i,t,_=unique(notes,h,["지배기업에귀속되는당기순이익(손실)","가중평균유통보통주식수","기본주당이익(손실)"])
        _,w,_=one((j,w,u) for j,w,u in tables if len(w)==3 and w[:2]==[["구분","당분기말","전기말"],
                  ["주식수","자본금","주식수","자본금"]] and w[2][0]=="보통주" and len(w[2])==5)
        endShares,startShares=won(w[2][1]),won(w[2][3])
        changed=endShares-startShares
        par=won(one(set(re.findall(r"주당액면금액은([\d,]+)원입니다\.",text))))
        capital=one(won(v[1]) for _,x,u in tables if x[0]==["구분","자본금","자본잉여금"] and u.endswith("(단위:천원)")
                    for k,v in enumerate(x) if k and v[0]=="전환권행사" and x[k-1][0]=="당기초")
        require(changed>0 and par>0 and (changed*par+500)//1000==capital,"conversionTie")
        method="issued"
    require(all(len(v)==3 for v in t) and won(t[1][1])==profit and won(t[3][1])==eps["basicWon"],"annualConflict")
    rounded(profit,won(t[2][1]),eps["basicWon"])
    return dict(method=method,profitWon=profit,basicShares=won(t[2][1]),baseTable=i,**eps,
                opening=startShares,closing=endShares,movement=changed)


def additional(company, facts, note, read, annual):
    import growth_profit_notes as notes
    end,scope=note["periodEnd"],note["scope"]
    year=end[:4]
    receipts=note["receipts"]
    if annual:
        day=str(int(year)-1)+"-12-31"
        ref=receipts["annual"]
        require(src.public(ref) in company["sources"],"unknownAnnual")
    else:
        day=year+"-06-30"
        ref=half_receipt(read(src.public(receipts["recent"])).decode("utf-8-sig"),receipts["recent"],year)
    require(day.replace("-","")<ref[:8]<=note["asOf"].replace("-","") and ref<receipts["recent"]
            and facts["receipts"]==receipts,"staleComparison")
    section=src.bound_sections(read,ref,company["name"],day,scope)
    body,proof=section("reviewIncome")
    require(src.rows(body)[0][-1]==["(단위:원)"],"epsUnits")
    p=src.parse_income(body,day,scope=scope,review_labels=notes.normalize_title)["annual" if annual else "current"]
    rows=src.title_rows(body,day,"income",scope)
    raw,doc=section("notes")
    tables=notes.interim_tables(raw,day,scope,proof,doc)
    owner=p["ownerWon"]
    if annual:
        printed={}
        for key,label in (("basicWon","기본"),("dilutedWon","희석")):
            printed[key]=won(re.sub(r"\.0+$","",one(r[1]for r in rows if len(r)>=3 and re.fullmatch(
                label+r"주당이익\(손실\)\(단위:원\)",r[0]))))
        ref_owner=facts["periods"]["annual"].get("ownerWon")
        require(owner==ref_owner,"annualOwnerConflict")
        return dict(receipt=ref,end=day,income=proof,notes=doc), (src.clean(raw),owner,printed,tables)
    try:
        printed=notes.eps(rows)
    except src.Gap:
        # A combined EPS caption in H1 may be corroborated only by the explicit joint note.
        values=[r for r in rows if len(r)==5 and "주당" in r[0] and r[2]]
        require(len(values)==1 and values[0][0]=="기본주당이익(손실)(단위:원)" and
                "회사는희석화증권이없으며,당반기및전반기중기본주당이익과희석주당이익은동일합니다." in src.clean(raw),"noJointEPS")
        basic=won(re.sub(r"\.0+$","",values[0][2]))
        printed={"basicWon":basic,"dilutedWon":basic}
    check=pair(tables,src.clean(raw),day,owner,printed)
    return dict(receipt=ref,end=day,income=proof,notes=doc,calculation=check)


def reconcile(company,facts,note,read,tables,text):
    require(note["usedForValuation"] is False and note["executionEnabled"] is False and
            note["periodEnd"].endswith("-09-30") and not note.get("weights"),"scopeConflict")
    info={"usedForValuation":False,"executionEnabled":False,"receipt":note["receipts"]["recent"],
          "end":note["periodEnd"],"scope":note["scope"]}
    owner=note["amounts"]["current"]["ownerWon"]
    quarter=note["amounts"]["quarter"].get("ownerWon")
    # A legacy note is context only when the current notes omit the EPS calculation entirely.
    if "희석" not in text and "가중평균유통보통주식수" not in text:
        source,(raw,profit,eps,annual)=additional(company,facts,note,read,True)
        source["calculation"]=previous_year(tables,text,raw,annual,profit,eps,note["periodEnd"])
        return dict(info,annual=source,status="annualOnly")
    current=pair(tables,text,note["periodEnd"],owner,note["eps"],quarter)
    status="basicConflict" if "conflictingProfitWon" in current else "adjustmentUnknown" if (
        current["method"]=="owner" and current["adjustmentWon"]!=0) else "matched"
    info.update(current=current,status=status)
    try:
        half=additional(company,facts,note,read,False)
        h=half["calculation"]
        require(h["method"]==current["method"] and not h.get("conflictingProfitWon") and
                not (h["method"]=="owner" and h["adjustmentWon"]) and
                (quarter is None or h["profitWon"]+quarter==owner),"halfDoesNotTie")
        info["half"]=half
    except (ValueError,LookupError,OSError,AttributeError,TypeError):
        info["halfMissing"]=True
    return info
