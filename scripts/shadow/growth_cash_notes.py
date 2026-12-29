"""Independent note corroboration for missing direct cash rows; never a valuation approval."""
import re

import growth_owner_source as src
from growth_owner_source import won, require

PPE = "tangibleSpendWon"
IA = "intangibleSpendWon"
LEASE = "leaseSpendWon"
ROW_KEYS = (PPE, IA, LEASE)
# Captions with ambiguous orientation are accepted only inside a complete, cross-footed section.
INFLOWS = r".+(?:처분|감소|회수|수취|수령)(?:으로인한현금유입|로인한현금유입)?"
OTHER = r"(?:단기금융상품|장기금융상품|임차보증금|보증금|장기대여금|단기대여금|대여금|관계기업투자주식|투자부동산\((?:토지|건물)\)|당기손익-공정가치측정금융자산|사업결합으로인한순현금유출액)(?:의(?:취득|증가))?"
FIXED = r"(건물|토지|기계장치|차량운반구|시설장치|구축물|공구와기구|비품|건설중인자산|기타의?유형자산)의(?:취득|증가)"
INTANGIBLE = r"(산업재산권|개발비|기타의?무형자산)의(?:취득|증가)"
TERM = {"recent":"당","prior":"당","annual":"당","comparison":"전"}


def one(seq,why):
    hits=list(seq)
    require(len(hits)==1,why)
    return hits[0]


def num(cell):
    return 0 if cell=="-" else won(cell)


def note_tables(body,end,scope):
    prefix=src.clean(body)[:160]
    y,mo,day=map(int,end.split("-"))
    require(re.match(r"\d+\." + ("연결" if scope=="CFS" else "") + "재무제표주석",prefix) and
            re.search(str(y)+rf"년0?{mo}월0?{day}일",prefix),"notesPeriodOrScope")
    rows=src.rows(body)
    return [(i,t,"".join(rows[i-1][-1])) for i,t in enumerate(rows) if i and t and t[0] and rows[i-1] and rows[i-1][-1]]


def period_table(tables,p,pattern):
    hits=[(i,t,u) for i,t,u in tables if pattern(t)]
    require(len(hits)==2,"periodNotePair")
    i,t,u=hits[int(p=="comparison")]
    require(hits[0][0]+2==hits[1][0] and len(t)>=3,"nonAdjacentPeriods")
    return i,t,u


def section(table,kind,col):
    def position(name):
        return one((i for i,x in enumerate(table) if x and re.fullmatch(name+"활동(?:으로인한)?현금흐름",x[0])),"sectionCount")
    begin=position(kind)
    end=position("재무") if kind=="투자" else next((i for i,x in enumerate(table) if i>begin and x and
                 re.fullmatch(r"(?:환율변동효과반영전|환율변동효과|현금및현금성자산에대한환율변동효과).*",x[0])),None)
    require(end is not None and end>begin+1 and len(table[begin])==len(table[0]),"sectionEnd")
    money={}
    for z in table[begin+1:end]:
        require(len(z)==len(table[0]) and z[0] and z[0] not in money,"sectionShape")
        money[z[0]]=won(z[col]) if z[col] else None
    return won(table[begin][col]),money


def lease(tb,col,tabs,p):
    total,detail=section(tb,"재무",col)
    hits=[k for k in detail if "리스" in k]
    label=one(hits,"ambiguousLease")
    require(re.fullmatch(r"(?:금융)?리스부채의(?:상환|지급|원금지급)",label) and
            (detail[label] or 0)<0 and sum(v for v in detail.values() if v is not None)==total,"leaseSubtotal")
    i,t,u=period_table(tabs,p,lambda x:x[0][:4] in (
        ["구분","당기초","재무활동현금흐름","비현금흐름"],["구분","전기초","재무활동현금흐름","비현금흐름"],
        ["구분","기초","재무활동현금흐름","비현금흐름"]))
    require(u=="(단위:천원)" and t[1][0]=="이자비용" and
            t[0][-1]==("기말" if p=="annual" else TERM[p]+"분기말"),"leaseNotePeriod")
    entries=[x for x in t[2:] if x and "리스" in x[0]]
    require(len(entries)==2 and {x[0] for x in entries}=={"리스부채(유동)","리스부채(비유동)"} and
            all(len(x)==len(t[1])+4 and x[2] and num(x[2])<=0 for x in entries),"leaseColumns")
    amount=-detail[label]
    note=-sum(num(x[2]) for x in entries)
    require(abs(amount-1000*note)<=500,"leaseNoteMismatch")
    return {"won":amount,"method":"financingLease","cashRow":label,"sectionWon":total,"noteTable":i,
            "noteThousand":note,"roundingDifferenceWon":amount-1000*note}


def investment(tb,col):
    subtotal,detail=section(tb,"투자",col)
    sums={PPE:{},IA:{}}
    flows={}
    for key,amount in detail.items():
        kind=None
        if re.fullmatch(FIXED,key):
            kind=PPE
        elif re.fullmatch(INTANGIBLE,key):
            kind=IA
        if kind:
            sums[kind][key]=abs(amount) if amount is not None else None
        if amount is None:
            continue
        require(not key.endswith("의취득") or not re.search("처분|회수",key),"netRow")
        if re.fullmatch(INFLOWS,key):
            # A decrease in a short-term instrument can be a net negative in the printed statement.
            require(amount>=0 or key=="단기금융상품의감소","inflowSign")
            flows[key]=amount
        elif kind or re.fullmatch(OTHER,key) or key in ("유형자산의취득","무형자산의취득","기타투자자산의증가"):
            flows[key]=-abs(amount)
        else:
            raise src.Gap("unknownInvestingFlow")
    require(sum(flows.values())==subtotal,"investingSubtotal")
    return detail,sums,subtotal


def no_purchase(tb,col,tabs,p):
    require(p in ("prior","comparison"),"zeroPeriod")
    detail,parts,subtotal=investment(tb,col)
    require(detail.get("무형자산의취득",1) is None and not parts[IA] and
            not any(k!="무형자산의취득" and re.search("개발비|소프트웨어|무형자산|산업재산권",k) for k in detail),"notIsolatedBlank")
    i,t,u=period_table(tabs,p,lambda a:len(a)>3 and a[1][:3]==["기초장부가액","취득","대체"] and
                       any(x and x[0]=="기타무형자산" for x in a))
    require(u=="(단위:천원)" and t[0]==["구분",TERM[p]+"분기"] and t[-1][0]=="합계" and
            t[1][-1]=="기말장부가액" and all(len(x)==6 and x[2] in ("-","0") and x[3] in ("-","0")
            and num(x[1])+num(x[4])==num(x[5]) for x in t[2:]),"assetRollforward")
    require(all(sum(num(x[j]) for x in t[2:-1])==num(t[-1][j]) for j in (1,4,5)),"assetTotal")
    return {"won":0,"method":"zeroResidual","sectionWon":subtotal,"noteTable":i,
            "assetOpeningThousand":num(t[-1][1]),"assetEndingThousand":num(t[-1][-1]),
            "movementThousand":num(t[-1][4]),"assetNames":[x[0] for x in t[2:-1]]}


def acquisitions(tb,col,tabs,p):
    detail,parts,total=investment(tb,col)
    require(not any(k in detail for k in ("유형자산의취득","무형자산의취득")) and
            not any(k and re.search("유형자산|무형자산",k) and not re.fullmatch(FIXED+"|"+INTANGIBLE,k)
                    and not re.fullmatch(INFLOWS,k) for k in detail),"aggregateOrUnknown")
    require(all(any(v is not None for v in values.values()) for values in parts.values()),"emptyBreakdown")
    summary={k:sum(v for v in a.values() if v is not None) for k,a in parts.items()}
    i,t,u=period_table(tabs,p,lambda x:x[0][:3]==["구분","기초금액","취득"] and "건설중인자산"in str(x) and
                       x[0][-1] in ("분기말금액","기말금액"))
    require(u=="(단위:원)" and t[-1][0]=="합계" and all(len(z)==len(t[0]) for z in t) and
            t[0][-1]==("기말금액" if p=="annual" else "분기말금액"),"ppeColumns")
    values={x[0]:num(x[2]) for x in t[1:-1]}
    require(len(values)==len(t)-2 and min(values.values())>=0 and
            sum(values.values())==won(t[-1][2]) and "사용권자산"in values,"ppeAcquisitionTotal")
    rou=values.pop("사용권자산")
    def group(v):
        return "기타유형자산" if v in ("기타의유형자산","공구와기구","비품","시설장치") else v
    def aggregate(pairs):
        result={}
        for k,v in pairs:
            if v:
                result[group(k)]=result.get(group(k),0)+v
        return result
    printed=aggregate((re.fullmatch(FIXED,k)[1],v) for k,v in parts[PPE].items())
    accrued=aggregate(values.items())
    require(not set(printed)-set(accrued) and not set(accrued)-set(printed),"categoryConflict")
    pay,tab=one(((j,tb)for j,tb,w in tabs if w=="(단위:원)" and tb[0][:2]==["과목","당기" if p=="annual" else "당분기"]
                 and any(a and a[0]=="유형자산의취득관련미지급금의증감" for a in tb)),"payableNote")
    adj=one((x for x in tab if x and x[0]=="유형자산의취득관련미지급금의증감"),"payableRow")
    delta=won(adj[2 if p=="comparison" else 1])
    # The cash amounts come from the cross-footed CF, not the gross asset additions.
    # A change in payables is only a magnitude cross-check, not a direction assumption.
    diff=summary[PPE]-sum(accrued.values())
    require(abs(diff)==abs(delta) and sum(abs(accrued[k]-printed[k]) for k in printed)==abs(diff),"payablesNotExplained")
    j,v,uu=period_table(tabs,p,lambda x:"산업재산권" in x[0] and "영업권" in x[0] and
                         x[0][-1]=="합계" and x[1][0]=="기초금액" and any(y and y[0]=="취득"for y in x))
    require(uu.endswith("(단위:원)") and v[-1][0]=="기말금액","iaScope")
    hit=v[src.unique(v,"취득")]
    require(len(hit)==len(v[0]) and num(hit[v[0].index("영업권")])==0 and
            sum(num(x) for x in hit[1:-1])==won(hit[-1])==summary[IA],"iaTotal")
    for q,booked in zip(v[0][1:-1],hit[1:-1],strict=True):
        label=q.replace("기타의무형자산","기타무형자산")
        require(num(booked)==sum(x or 0 for k,x in parts[IA].items() if
                re.fullmatch(INTANGIBLE,k)[1].replace("기타의무형자산","기타무형자산")==label),"iaCategory")
    return {"sectionWon":total,"method":"cashAcquisitionBreakdown","spendWon":summary,"components":parts,
            "ppeTable":i,"grossPpeWon":won(t[-1][2]),"rightOfUseWon":rou,"payablesTable":pay,
            "paymentDifferenceWon":diff,"payablesMovementWon":delta,"intangibleTable":j,"intangibleNoteWon":won(hit[-1])}


def validate_period(cash_body,note_body,end,scope,p,kind):
    table=src.title_rows(cash_body,end,"cash",scope)
    require(src.rows(cash_body)[0][-1]==["(단위:원)"] and len(table[0]) in ((3,4) if p=="annual" else (3,)),"columnUnit")
    tabs=note_tables(note_body,end,scope)
    col=2 if p=="comparison" else 1
    if kind=="lease":
        return lease(table,col,tabs,p)
    if kind=="components":
        return acquisitions(table,col,tabs,p)
    return no_purchase(table,col,tabs,p)


def certify(section,ends,scope,kind):
    def check(k):
        p="recent" if k=="comparison" else k
        return validate_period(section(p,"cash")[0],section(p,"notes")[0],ends[p],scope,k,kind)
    periods={key:check(key) for key in ("prior","comparison")}
    if kind=="zero":
        annual=src.title_rows(section("annual","cash")[0],ends["annual"],"cash",scope)
        require(src.rows(section("annual","cash")[0])[0][-1]==["(단위:원)"] and
                one((x for x in annual if x and x[0]=="무형자산의취득"),"annualCaption")[1]=="0","annualExplicitZero")
        require(all(periods["prior"][x]==periods["comparison"][x]for x in ("assetNames","assetOpeningThousand",
                "assetEndingThousand","movementThousand","sectionWon")),"differentMovement")
        periods["annual"]={"won":0,"method":"explicitAnnualZero"}
        return {IA:{"prior":0}},periods
    periods.update(annual=check("annual"),recent=check("recent"))
    a,b=periods["prior"],periods["comparison"]
    require(a["sectionWon"]==b["sectionWon"],"comparedSubtotal")
    if kind=="lease":
        require(a["won"]==b["won"] and a["noteThousand"]==b["noteThousand"],"leaseComparison")
        return {LEASE:{p:periods[p]["won"] for p in ("prior","recent","annual")}},periods
    def reported(rows):
        return {k:{s:v for s,v in xs.items() if v is not None} for k,xs in rows.items()}
    require(reported(a["components"])==reported(b["components"]) and
            all(a[k]==b[k] for k in ("spendWon","grossPpeWon","rightOfUseWon",
                                     "payablesMovementWon","intangibleNoteWon")),"reclassifiedCash")
    return {k:{p:periods[p]["spendWon"][k] for p in ("annual","recent","prior")} for k in (PPE,IA)},periods


def bridge(name, facts, read):
    """Accept a missing summary only after three receipt families and both prior columns agree."""
    refs={p:facts[k] for p,k in {"recent":"recentReceipt","prior":"priorPeriodReceipt","annual":"annualReceipt"}.items()}
    end=facts["periodEnd"]
    require(name and end[5:] in ("06-30","09-30") and len(set(refs.values()))==3 and
            refs["recent"]>max(refs["prior"],refs["annual"]) and
            all(src.public(rc) in facts["sources"] for rc in refs.values()),"noteReceipts")
    y=str(int(end[:4])-1)
    ends={"annual":y+"-12-31","recent":end,"prior":y+end[4:]}
    witnesses={}
    def section(p,kind):
        if (p,kind) not in witnesses:
            rc=refs[p]
            body,meta=src.bound_sections(read,rc,name,ends[p],facts["scope"])(kind)
            witnesses[p,kind]=(body,meta|{"source":src.public(rc),"receipt":rc,"periodEnd":ends[p]})
        return witnesses[p,kind]
    def missing(k):
        return any(facts[p].get(k) is None for p in (*refs,"directPrior"))
    current=src.title_rows(section("recent","cash")[0],end,"cash",facts["scope"])
    names=[r[0] for r in current if r]
    if missing(PPE) and any(re.fullmatch(FIXED,s) for s in names) and any(re.fullmatch(INTANGIBLE,s) for s in names):
        kind="components"
    elif missing(IA) and facts["prior"].get(IA) is None:
        require(one((x for x in current if x and x[0]=="무형자산의취득"),"intangibleRow")[2]=="","notBlank")
        kind="zero"
    elif missing(LEASE) and any(re.fullmatch(r"(?:금융)?리스부채의(?:지급|상환|원금지급)",s) for s in names):
        kind="lease"
    else:
        return None
    approved,periods=certify(section,ends,facts["scope"],kind)
    fills={}
    for field,periodAmounts in approved.items():
        for p,v in periodAmounts.items():
            require(type(v) is int and 0<=v<=src.MAX_WON,"unsafeAmount")
            for target in [p]+(["directPrior"] if p=="prior" else []):
                existing=facts[target].get(field)
                require(existing is None or type(existing) is int and existing==v,"reportedConflict")
                if existing is None:
                    fills.setdefault(target,{})[field]=v
    require(fills and all(facts[p].get(k) is None or facts[p][k]==v
            for p,entries in fills.items() for k,v in entries.items()),"noBlank")
    return {"method":kind,"issuer":src.clean(name),"periodEnd":end,"scope":facts["scope"],"receipts":refs,"periods":periods,
            "documents":{p+":"+k:v for (p,k),(_,v) in witnesses.items()},"supplements":fills,
            "executionEnabled":False,"independentApproval":False}


def enrich(facts,proof):
    """Create a separate comparable packet, preserving raw API values, including absent cells."""
    from copy import deepcopy
    result=deepcopy(facts)
    require(proof["scope"]==facts["scope"] and proof["periodEnd"]==facts["periodEnd"] and
            proof["receipts"]=={"recent":facts["recentReceipt"],"prior":facts["priorPeriodReceipt"],
                               "annual":facts["annualReceipt"]} and proof["executionEnabled"] is False and
            proof["independentApproval"] is False,"basisChanged")
    affected=set()
    for p,fields in proof["supplements"].items():
        require(p in ("annual","recent","prior","directPrior") and fields,"invalidPeriod")
        for key,v in fields.items():
            require(key in ROW_KEYS and type(v) is int and 0<=v<=src.MAX_WON and
                    result[p].get(key) is None,"notMissing")
            result[p][key]=v
            affected.add(key)
    def recalc(row,k,keys):
        if all(type(row.get(x)) is int for x in keys):
            amount=row[keys[0]]-sum(row[x] for x in keys[1:])
            require(abs(amount)<=src.MAX_WON and row.get(k) in (None,amount),"existingDerivedConflict")
            row[k]=amount
    for k in affected:
        vals=[result[p].get(k)for p in ("annual","recent","prior","directPrior")]
        require(all(type(v) is int for v in vals) and vals[2]==vals[3],"missingDirectComparison")
        if "ttm" in result:
            total=vals[0]+vals[1]-vals[2]
            require(0<=total<=src.MAX_WON and result["ttm"].get(k) in (None,total),"invalidTrailingCash")
            result["ttm"][k]=total
    if "ttm" in result:
        for p in ("annual","recent","prior","directPrior","ttm"):
            recalc(result[p],"postTangibleWon",("cfoWon",PPE))
            recalc(result[p],"postInvestmentWon",("cfoWon",PPE,IA,LEASE))
        result["priorInterimConflicts"]=[k for k in result.get("priorInterimConflicts",[]) if k not in affected]
    return result


def consult(name,facts,read):
    try:
        ready=all(isinstance(facts.get(k),dict) for k in ("annual","recent","prior","directPrior"))
        if not ready or any(type(v) is not str or not re.fullmatch("[0-9]{14}",v)
                            for v in [facts["annualReceipt"],facts["recentReceipt"],facts["priorPeriodReceipt"]]):
            return None
        if not any(facts[p].get(k) is None for k in ROW_KEYS for p in ("prior","recent","annual","directPrior")):
            return None
        return bridge(name,facts,read)
    except (LookupError,ValueError,TypeError,OSError):
        return None
