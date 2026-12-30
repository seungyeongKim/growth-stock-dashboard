"""Receipt-bound additions for screening only. Never modify the financial inputs."""
import re
import growth_owner_source as src
from growth_owner_source import require, Gap, won

PATTERNS={
    "cfoWon":r"영업활동(?:으로인한)?(?:순)?현금흐름",
    "tangibleSpendWon":r"(?:투자활동으로분류된)?유형자산의취득",
    "intangibleSpendWon":r"(?:투자활동으로분류된)?무형자산의취득",
    "leaseSpendWon":r"(?:금융|유동성)?리스부채의(?:상환|지급|원금지급)",
    "taxFlowWon":r"법인세(?:의)?(?:환급(?:\(납부\))?|\(납부\)|납부)"
}


def cash(body,end,scope,col):
    tb=src.title_rows(body,end,"cash",scope)
    unit=src.UNITS[src.rows(body)[0][-1][0]]
    require(col in (1,2) and len(tb[0])==3 and len(tb[1])==3,"cashColumns")
    values={}
    def caption(x):
        return re.sub(r"\(주\d+\)$","",re.sub(r"^(?:[ⅠⅡⅢIVX]+|\d+)\.","",x))
    def verified_outflow(line,group):
        starts=[i for i,x in enumerate(tb) if x and caption(x[0])==group+"활동으로인한현금유출액"]
        if len(starts)!=1:
            return False
        start=starts[0]
        end=next((i for i,x in enumerate(tb) if i>start and x and
                  re.search("활동.*현금흐름|현금및현금성자산",x[0])),None)
        if end is None or line not in tb[start+1:end] or any(len(x)!=3 for x in tb[start:end]):
            return False
        try:
            amounts=[won(x[col]) for x in tb[start:end] if x[col]]
            return bool(tb[start][col]) and amounts[0]<0 and min(amounts[1:])>=0 and sum(amounts)==0
        except (Gap,ValueError):
            return False
    for key,pat in PATTERNS.items():
        hits=[x for x in tb if x and re.fullmatch(pat,caption(x[0]))]
        if len(hits)!=1 or len(hits[0])!=3 or not hits[0][col]:
            continue
        try:
            v=won(hits[0][col])*unit
            require(abs(v)<=src.MAX_WON,"amountRange")
        except Gap:
            continue
        if key.endswith("SpendWon"):
            if key=="tangibleSpendWon" and any(x and "건설중인자산의취득" in x[0] for x in tb):
                continue
            if v>0:
                if not verified_outflow(hits[0],"재무" if key=="leaseSpendWon" else "투자"):
                    continue
                values[key+"OutflowChecked"]=True
            else:
                v=-v
        values[key]=v
    require("cfoWon" in values,"cashHeading")
    if [caption(a[0]) for a in tb[1:7] if len(a)==3]==[
            "영업활동으로인한현금흐름","영업에서창출된현금","이자의수취","이자의지급","법인세의납부","투자활동으로인한현금흐름"]:
        parts=[won(a[col])*unit for a in tb[2:6]]
        if sum(parts)==values["cfoWon"] and parts[-1]<0 and values.get("taxFlowWon")==parts[-1]:
            values["taxBridgeWon"]=parts
    if (len(tb)>=7 and all(len(a)==3 for a in tb[1:7]) and
        [caption(a[0]).replace("의","") for a in tb[1:7]] in (
            ["영업활동현금흐름","영업에서창출된현금흐름","이자수취","이자지급","법인세환급(납부)","투자활동현금흐름"],
            ["영업활동현금흐름","영업에서창출된현금흐름","이자수취","이자지급","법인세환급","투자활동현금흐름"])):
        parts=[won(a[col])*unit for a in tb[2:6]]
        if sum(parts)==values["cfoWon"] and parts[-1]==values.get("taxFlowWon"):
            values["taxBridgeWon"]=parts
    return values,unit


def cross_cash(docs,r):
    summary=r["summary"]["cash"]
    a,b,p=docs["recent"]["values"],docs["recent"]["comparison"],docs["prior"]["values"]
    missing,conflicts,confirmed=[],[],[]
    for k in PATTERNS:
        incomplete=k not in a or k not in b or k not in p
        mismatch=k in b and k in p and b[k]!=p[k]
        for period,raw in (("recent",a),("prior",p)):
            if k not in raw:
                continue
            evidence=summary[period]
            field="cashTaxPaidWon" if k=="taxFlowWon" else k
            amount=-raw[k] if k=="taxFlowWon" else raw[k]
            observed=[evidence.get(group,{}).get(field) for group in ("matchedAmounts","apiAmounts","originalReplayAmounts")]
            if k=="cfoWon":
                observed.append(evidence.get("reportedOriginalCfoWon"))
            observed.append(evidence.get({"cfoWon":"kindCfoWon","tangibleSpendWon":"kindTangibleSpendWon"}.get(k,"")))
            if any(v is not None and v!=amount for v in observed):
                mismatch=True
        if incomplete:
            missing.append(k)
        if mismatch:
            conflicts.append(k)
        if not incomplete and not mismatch:
            confirmed.append(k)
    result={"verified":confirmed,"missing":missing,"conflicts":conflicts}
    if "taxFlowWon" in confirmed and all("taxBridgeWon" in v for v in (a,b,p)) and "cfoWon" in confirmed:
        result["taxSign"]="subtotalVerified"
    if "taxFlowWon" in conflicts and all("taxBridgeWon" in v for v in (a,b,p)) and "cfoWon" in confirmed and b==p and all(
            summary[k].get("apiAmounts",{}).get("cashTaxPaidWon")==v["taxFlowWon"] and
            all(summary[k].get(group,{}).get("cashTaxPaidWon") in (None,-v["taxFlowWon"])
                for group in ("matchedAmounts","originalReplayAmounts")) for k,v in (("recent",a),("prior",p))):
        result["taxSign"]="paymentConfirmedApiUsesFlowSign"
    if all(k in confirmed for k in list(PATTERNS)[:4]):
        def net(v):
            return v["cfoWon"]-sum(v[k] for k in ("tangibleSpendWon","intangibleSpendWon","leaseSpendWon"))
        if all(abs(net(v))<=src.MAX_WON for v in (a,p)):
            result.update(afterSpendWon=net(a),priorAfterSpendWon=net(p))
    return result


def allocation_check(section,end):
    body,equity=section("equity")
    tb=src.title_rows(body,end,"equity")
    require(tb[1][:2]==["지배기업의소유주에게귀속되는지분","비지배지분"] and
            tb[2][-1]== "지배기업의소유주에게귀속되는지분합계","equityHeaders")
    def boundary(marker):
        hits=[i for i,x in enumerate(tb) if x and x[0]==marker]
        require(len(hits)==1,"equityDates")
        return hits[0]
    start=boundary(end[:4]+".01.01(기초자본)")
    stop=boundary(end.replace("-",".")+"(기말자본)")
    block=tb[start+1:stop]
    row=block[src.unique(block,src.NET)]
    require(len(row)==len(tb[stop])==len(tb[2])+3 and row[-2]=="" and row[-3]==row[-1],"equityShape")
    notes,proof=section("notes")
    primitives=src.clean(notes)
    require(primitives.count("(1)기본주당이익(단위:원,주)구분당분기전분기3개월누적3개월누적보통주당기순이익(손실)")==1,"epsUnit")
    tables=[t for t in src.rows(notes) if len(t)>=5 and t[0]==["구분","당분기","전분기"] and
            t[1]==["3개월","누적"]*2 and t[2][0]=="보통주당기순이익(손실)" and
            t[3][0]=="가중평균유통보통주식수" and t[4][0]=="기본주당이익(손실)(단위:원)"]
    require(len(tables)==1,"epsTable")
    t=tables[0]
    for col in (1,2):
        require(won(t[3][col])>0 and abs(won(t[2][col])/won(t[3][col])-won(t[4][col]))<0.5,"epsMismatch")
    require(won(t[2][2])==won(row[-3]) and abs(won(row[-3]))<=src.MAX_WON,"equityEpsMismatch")
    return {"equity":equity,"notes":proof,"equityOwnerWon":won(row[-3]),"epsBasisWon":won(t[2][2]),
            "quarterEpsBasisWon":won(t[2][1]),"statementClearance":False}


def supplement(row,c,proof,read):
    data={"schema":1,"code":c["code"],"scope":c["scope"],"receipts":proof["receipts"],
          "periodEnd":row["periodEnd"],"usedForValuation":False,"executionEnabled":False,
          "incomeState":proof["state"],"documents":{}}
    if proof.get("issue"):
        data["incomeIssue"]=proof["issue"]
    if proof["state"]!="matched":
        data["pendingIncome"]=proof["documents"]
        data["failedPeriod"]=proof.get("failedPeriod")
    for k in ("recent","prior"):
        receipt=proof["receipts"][k]
        end=row["periodEnd"]
        if k=="prior":
            end=str(int(end[:4])-1)+end[4:]
        try:
            section=src.bound_sections(read,receipt,c["name"],end,c["scope"])
            body,meta=section("cash")
            vals,unit=cash(body,end,c["scope"],1)
            doc=meta|{"receipt":receipt,"source":src.public(receipt),"periodEnd":end,"unitWon":unit,"values":vals}
            if k=="recent":
                doc["comparison"]=cash(body,end,c["scope"],2)[0]
            data["documents"][k]=doc
            if k=="prior" and c["scope"]=="CFS" and proof.get("failedPeriod")=="prior" and proof.get("issue")=="unreadableAmount":
                inc,meta=section("income")
                tb=src.title_rows(inc,end,"income")
                idx=src.unique(tb,src.NET)
                unit=src.UNITS[src.rows(inc)[0][-1][0]]
                require(len(tb[idx])==5 and unit==1 and re.fullmatch(src.MINORITY,src.label(tb[idx+1][0])) and
                        re.fullmatch(src.PARENT,src.label(tb[idx+2][0])) and tb[idx+2][1:]==[""]*4 and
                        tb[idx+1][1:]==tb[idx][1:] and tb[1]==["3개월","누적"]*2,"allocationLayout")
                check=allocation_check(section,end)
                comp=proof["documents"]["recent"]["periods"]
                require(check["equityOwnerWon"]==won(tb[idx][2])*unit==comp["comparative"]["ownerWon"]==comp["comparative"]["totalWon"] and
                        check["quarterEpsBasisWon"]==won(tb[idx][1])*unit==comp["priorQuarter"]["ownerWon"]==comp["priorQuarter"]["totalWon"],"allocationDifference")
                data["allocationSupport"]=check|{"income":meta,"unitWon":unit,"minorityRowWon":won(tb[idx+1][2])*unit}
        except (OSError,LookupError,TypeError,ValueError) as exc:
            data["issue"]=str(exc) if isinstance(exc,Gap) else "sourceOrLayoutPending"
    if len(data["documents"])==2:
        data.update(cross_cash(data["documents"],row))
    return data


def attach(row,c,proof,read,at):
    previous=row.get("screenRecheck",{})
    try:
        extra=supplement(row,c,proof,read)
    except (LookupError,TypeError,ValueError,OSError):
        extra={k:proof[k] for k in ("schema","code","scope","periodEnd","receipts","usedForValuation","executionEnabled")}
        extra.update(incomeState=proof["state"],issue="cashReviewPending",documents={})
    row["screenRecheck"]=extra | {"screenAt":at,"attempts":previous.get("attempts",0)+1}
    # A transient cash-only retry must not erase a previously verified income statement.
    old=row.get("originalAttribution",{})
    if (proof["state"]=="sourceUnavailable" and old.get("receipts")==proof["receipts"] and
            old.get("state") in ("matched","comparisonConflict")):
        if previous and previous.get("receipts")==proof["receipts"] and old.get("noteReconciliation"):
            row["screenRecheck"]=previous
        return
    if proof["state"] in ("matched","comparisonConflict") or old:
        row["originalAttribution"]=proof | {"screenedOn":at[:10],"attempts":old.get("attempts",0)+1}
