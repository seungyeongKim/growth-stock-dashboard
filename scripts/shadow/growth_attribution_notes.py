"""Separate a supported NCI-to-liability presentation change from exact comparative clearance."""

from hashlib import sha256
import re

import growth_owner_source as source

require = source.require
won = source.won


def only(items):
    values = list(items)
    require(len(values)==1, "noteMissingOrAmbiguous")
    return values[0]


def find(notes, caption, heading):
    """Accept only a unique caption under the right period headings in whole KRW."""
    hits=[]
    for tb in notes:
        if not tb or not tb[0] or not tb[0][0].endswith("(단위:원)") or tb[1:1+len(heading)]!=heading:
            continue
        for row in tb[1+len(heading):]:
            if row and re.fullmatch(caption,row[0]):
                hits.append(row[1:])
    return only(hits)


def scope_and_unit(txt,year,annual):
    intro=source.clean(txt)[:210]
    require(intro.startswith("3.연결재무제표주석") and
            str(year)+("년12월31일현재" if annual else "년09월30일현재") in intro, "notePeriod")
    return source.rows(txt)


def split(tb,year):
    """Bind to the equity movement for exactly the disputed cumulative period."""
    require(tb[1][-2]=="비지배지분" and "지배기업" in tb[1][-3],"equityOrder")
    start=only(i for i,x in enumerate(tb) if x and x[0]==str(year)+".01.01(기초자본)")
    stop=only(i for i,x in enumerate(tb) if x and x[0]==str(year)+".09.30(기말자본)")
    require(stop>start and len(tb[stop])==len(tb[start])==len(tb[1])+1,"equityDates")
    block=tb[start+1:stop]
    profit=block[source.unique(block,source.NET)]
    require(len(profit)==len(tb[stop]),"equityWidth")
    def values(row):
        return {"ownerWon":won(row[-3]),"minorityWon":None if not row[-2] else won(row[-2]),"totalWon":won(row[-1])}
    return values(profit),values(tb[stop])


def cash_and_eps(tables,prior):
    headers=[["내역","당분기","전분기"],["3개월","누적"]*2]
    eps=find(tables,r"지배기업보통주지분순이익(?:\(손실\))?",headers)
    require(len(eps)==4,"epsColumns")
    return [won(x)for x in (eps[:2] if prior else eps[2:])]


def liability_notes(now,year):
    financial_cost=[["구분","당분기","전분기"],["3개월","누적"]*2]
    costs=find(now,"금융부채평가손실",financial_cost)
    require(len(costs)==4,"costColumns")
    cash=[["구분","당분기","전분기"]]
    operating=[t for t in now if any(r and r[0]=="분기순이익(손실)" for r in t)]
    addback=find(operating,"금융부채평가손실",cash)
    net=find(operating,r"분기순이익\(손실\)",cash)
    require(len(addback)==len(net)==2,"cashColumns")
    annual=find(year,r"비지배지분\(부채\)\(주1\)",[["구분","당기말","전기말"]])
    current=find(now,r"비지배지분\(부채\)",[["구분","당분기말","전기말"]])
    require(len(current)==len(annual)==2 and won(current[1])==won(annual[0]),"liabilityOpeningMismatch")
    header=["구분","기초","취득","처분","기타증감","평가손익-당기손익","기말"]
    roll=[row for t in now if t[:2]==[["(단위:원)"],header] for row in t[2:] if row and row[0]=="비지배지분부채"]
    require(len(roll)==2 and all(len(a)==7 for a in roll),"rollShape")
    first,second=roll
    require(won(first[1])==won(current[1]) and won(first[-1])==won(current[0])
            and first[2:4]==["-","-"] and first[5]=="-" and won(first[4])==won(costs[1])
            and won(first[1])+won(first[4])==won(first[-1]),"rollPeriod")
    require(second[1]=="-" and second[3]=="-" and second[5]=="-" and
            won(second[2])+won(second[4])==won(second[-1]),"comparativeRoll")
    return {"expenseQuarterWon":won(costs[2]),"expenseYtdWon":won(costs[3]),"cashAddbackWon":won(addback[1]),
            "cashNetWon":won(net[1]),"openingLiabilityWon":won(annual[0]),"endLiabilityWon":won(current[0]),
            "comparativeIssueWon":won(second[2]),"comparativeOtherWon":won(second[4]),"comparativeEndWon":won(second[-1])}


def reconcile(proof,eps,equity,detail):
    """No tolerance, company-specific codes or sign substitution. Preserve unbridged differences."""
    old,new=proof["documents"]["prior"]["periods"],proof["documents"]["recent"]["periods"]
    before,after=old["current"],new["comparative"]
    require(proof["state"]=="comparisonConflict" and proof["scope"]=="CFS"
            and proof["usedForValuation"] is False and proof["executionEnabled"] is False,"notApplicable")
    for role,basis in (("prior",before),("recent",after)):
        for field in ("ownerWon","totalWon","minorityWon"):
            require(equity[role]["profit"][field]==basis[field],"equityAttribution")
    require(isinstance(before["minorityWon"],int) and before["minorityWon"]>0 and after["minorityWon"] in (0,None) and
            detail["cashAddbackWon"]==detail["expenseYtdWon"] and detail["cashNetWon"]==after["totalWon"],"cashNoteConflict")
    require(0<detail["comparativeEndWon"] and detail["comparativeIssueWon"]>0
            and detail["comparativeIssueWon"]+detail["comparativeOtherWon"]==detail["comparativeEndWon"]
            and equity["prior"]["end"]["minorityWon"]==detail["comparativeEndWon"]
            and equity["recent"]["end"]["minorityWon"] in (None,0)
            and equity["prior"]["end"]["totalWon"]-equity["recent"]["end"]["totalWon"]==
            detail["comparativeEndWon"]+before["ownerWon"]-after["ownerWon"],"endingEquityConflict")
    residuals={}
    for i,(old_key,new_key,expense) in enumerate((("quarter","priorQuarter","expenseQuarterWon"),("current","comparative","expenseYtdWon"))):
        x,y=old[old_key],new[new_key]
        # A comparative EPS difference is an additional unresolved fact, not
        # permission to round either version of reported income.
        require(eps["prior"][i]==x["ownerWon"] and (not i or eps["recent"][i]==y["ownerWon"]),"epsConflict")
        residuals[old_key+"Eps"]=y["ownerWon"]-eps["recent"][i]
        require(all(x[k]==y[k] for k in ("salesWon","operatingWon")) and
                x["pretaxWon"]-y["pretaxWon"]==x["totalWon"]-y["totalWon"]==detail[expense]==x["minorityWon"]
                and y["ownerWon"]==y["totalWon"] and y["minorityWon"] in (None,0),"unexplainedIncomeMovement")
        residuals[old_key]=x["totalWon"]-x["ownerWon"]-x["minorityWon"]
        require(y["ownerWon"]-x["ownerWon"]==residuals[old_key],"ownerDifference")
    residuals["movement"]=detail["expenseYtdWon"]-detail["comparativeOtherWon"]
    # These notes can explain presentation but cannot replace an amendment.
    return {"state":"classificationSupported","allocationResidualsWon":residuals,
            "openItems":[k for k,v in residuals.items() if v],"statementClearance":False}


def review(proof,name,read):
    documents={}
    result={"schema":1,"documents":documents,"receipts":proof["receipts"],"executionEnabled":False,
            "usedForValuation":False,"statementClearance":False,"state":"pending"}
    try:
        docs=proof["documents"]
        year=int(docs["prior"]["periodEnd"][:4])
        require(docs["prior"]["periodEnd"].endswith("09-30"),"interimNotSupported")
        equity,eps={},{}
        for role in ("recent","prior","annual"):
            d=docs[role]
            require(d["receipt"]==proof["receipts"][role],"receiptChanged")
            section=source.bound_sections(read,d["receipt"],name,d["periodEnd"])
            files=documents[role]={}
            def get(key):
                body,f=section(key)
                files[key]=f
                return body
            require(sha256(get("income").encode("utf-8")).hexdigest()==d["sha256"],"sourceChanged")
            note=get("notes")
            tables=scope_and_unit(note,year+(role=="recent"),role=="annual")
            other=source.clean(get("restatement"))
            require(other.startswith("8.기타재무에관한사항"),"wrongSupplement")
            start=other.find("재작성사유")
            require(start>=0,"reviewRestatements")
            paragraph=other[start:start+230]
            files["mentionsDiscontinuedBusiness"]="중단영업" in paragraph
            files["attributionExplanationPending"]="비지배" in paragraph or "금융부채" in paragraph
            if role=="annual":
                require(re.search(r"비지배지분\(부채\)\(주1\).{1,400}비지배지분은연결재무제표에서금융부채로분류하였습니다",source.clean(note)),"policyMissing")
                annual=tables
            else:
                eps[role]=cash_and_eps(tables,role=="prior")
                t=source.title_rows(get("equity"),d["periodEnd"],"equity")
                prof,end=split(t,year)
                equity[role]={"profit":prof,"end":end}
                if role=="recent":
                    recent=tables
        detail=liability_notes(recent,annual)
        return result | reconcile(proof,eps,equity,detail) | {"finance":detail,"ownerEpsBasisWon":eps,"equity":equity}
    except (ValueError,KeyError,TypeError,OSError,IndexError,AttributeError) as exc:
        result["issue"]=str(exc) if isinstance(exc,source.Gap) else "noteSourceOrLayout"
        return result
