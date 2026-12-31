"""Research-only YTD cash after reported acquisitions and lease payments, not a price input."""
from datetime import date
import re
import http.client

import growth_owner_source as src
from growth_owner_source import require
import growth_cash_handoff as cash

CFO, PPE, IA, LEASE = FIELDS = ("cfoWon","tangibleSpendWon","intangibleSpendWon","leaseSpendWon")
CIP = "constructionWon"
START = r"(?:투자|재무)활동(?:으로인한|으로분류된)?(?:순)?현금흐름"
END = r"(?:환율변동효과반영전|현금및현금성자산의(?:증감|순증가|순증감|증가)|현금및현금성자산에대한환율|환율변동효과|기초현금|환율변동에따른|외화표시현금|외화환산|외화표시예금)"
PATTERNS = {k:cash.screen.PATTERNS[k] for k in FIELDS} | {CIP:r"건설중인자산의취득"}


def one(seq, reason):
    found=list(seq)
    require(len(found)==1,reason)
    return found[0]


def statement(body,end,scope):
    t=src.title_rows(body,end,"cash",scope)
    unit=src.UNITS[src.rows(body)[0][-1][0]]
    require(len(t[0])==3 and not t[0][0] and len(t[1])==3 and
            re.fullmatch(PATTERNS[CFO],src.label(t[1][0])),"cashColumns")
    i,j=[i for i,r in enumerate(t) if r and re.fullmatch(START,src.label(r[0]))]
    require(src.label(t[i][0]).startswith("투자") and src.label(t[j][0]).startswith("재무"),"cashOrder")
    endrow=next((n for n in range(j+1,len(t)) if t[n] and re.match(END,src.label(t[n][0]))),len(t))
    require(all(len(z)==3 for z in t[i:endrow]),"cashColumns")
    return {"unitWon":unit,"operating":t[1],"investing":t[i:j],"financing":t[j:endrow]}


def note_extract(body,end,scope,kind):
    text=src.clean(body)
    yr,m,d=map(int,end.split("-"))
    require(re.match(r"\d+\."+("연결" if scope=="CFS" else "")+"재무제표주석",text) and
            re.search(str(yr)+rf"년0?{m}월0?{d}일",text[:175]),"notesScope")
    if kind=="flat":
        # A missing line alone is never a zero. Require the entire movement note.
        hits=[(i,t) for i,t in enumerate(src.rows(body)) if t and t[0]==["구분","당분기","전분기"] and
              [z[0] for z in t if z]==["구분","기초","분기말","취득원가","상각누계액"]]
        i,t=one(hits,"movementMissing")
        require(all(len(z)==3 for z in t) and t[4][1:]==["-","-"] and
                re.search(r"무형자산\(1\)무형자산의변동내역\(단위:천원\)"+"".join(
                    re.escape(x) for z in t for x in z)+r"\(2\)영업권",text),"intangibleNote")
        amounts=[[src.won(z[col]) for z in t[1:4]] for col in (1,2)]
        require(all(x[0]==x[1]==x[2]>0 for x in amounts),"intangibleMovement")
        return {"kind":kind,"table":i,"balancesThousand":amounts}
    tabs=src.rows(body)
    hits=[]
    for i,t in enumerate(tabs):
        for idx,header in enumerate(t[:3]):
            if not header or [v.replace("(*)","") for v in header]!=["구분","기초","재무활동","이자비용","유동성대체","기타","기말"]:
                continue
            rows=t[idx+1:]
            require((idx and t[0]==["(단위:천원)"]) or (not idx and i and tabs[i-1][-1]==["(단위:천원)"]),"noteUnit")
            hits.append((i,rows))
    require(len(hits)==2 and 0<hits[1][0]-hits[0][0]<=2,"debtPeriods")
    i,rows=hits[0]
    require(not any(r and "전환사채"in r[0]for r in rows),"bondMovement")
    lease=one((r for r in rows if r and r[0]=="리스부채_유동"),"leaseNote")
    long=one((r for r in rows if r and r[0]=="리스부채_비유동"),"leaseNote")
    require(len(lease)==len(long)==7 and long[2] in ("-","0"),"leaseShape")
    values=[src.won(x) if x!="-" else 0 for x in lease[1:]]
    require(abs(sum(values[:-1])-values[-1])<=1 and values[1]<0<=values[2],"leaseBalance")
    return {"kind":kind,"table":i,"currentLeaseThousand":values}


def fetch_pair(name, f, read):
    pair={}
    end=date.fromisoformat(f["periodEnd"])
    for key,dt in (("recent",end),("prior",end.replace(year=end.year-1))):
        receipt=f["receipts"][key]
        section=src.bound_sections(read,receipt,name,dt.isoformat(),f["scope"])
        body,ref=section("cash")
        pair[key]=statement(body,dt.isoformat(),f["scope"]) | {"receipt":receipt,"document":ref}
    for kind in needed_notes(pair):
        for key,dt in (("recent",end),("prior",end.replace(year=end.year-1))):
            sec=src.bound_sections(read,f["receipts"][key],name,dt.isoformat(),f["scope"])
            note,ref=sec("notes")
            pair[key]["note"]=note_extract(note,dt.isoformat(),f["scope"],kind) | {"document":ref}
    return pair


def find(group,field):
    hits=[z for z in group[1:] if re.fullmatch(PATTERNS[field],src.label(z[0]))]
    require(len(hits)<=1,"ambiguousCashLine")
    return hits[0] if hits else None


def needed_notes(pair):
    if all(not find(doc["investing"],IA) for doc in pair.values()):
        return ["flat"]
    line=find(pair["prior"]["financing"],LEASE)
    if line and not line[1] and (find(pair["recent"]["financing"],LEASE) or [None]*3)[2]:
        return ["leaseBridge"]
    return []


def amount(cell):
    return 0 if cell in ("","-") else src.won(cell)


def grouped_spend(group,col):
    """Printed positive expenditures are amounts, not flows, only inside a proven outflow group."""
    kind=src.label(group[0][0])[:2]
    incoming=kind+"활동으로인한현금유입액"
    outgoing=kind+"활동으로인한현금유출액"
    if not any(z[0] in (incoming,outgoing) for z in group):
        return None
    i=one((i for i,z in enumerate(group) if z[0]==outgoing),"outflowSection")
    ins=[j for j,z in enumerate(group) if z[0]==incoming]
    require(ins in ([],[1]) and (ins or i==1) and all(amount(z[col])>=0 for z in group[1:i]+group[i+1:]),
            "outflowOrder")
    inflow=amount(group[1][col]) if ins else 0
    out=amount(group[i][col])
    require(out<0 and inflow==sum(amount(z[col]) for z in group[2:i]) and
            -out==sum(amount(z[col]) for z in group[i+1:]) and
            inflow+out==src.won(group[0][col]),"outflowSubtotal")
    return i


def expense(table,field,col,split):
    r=find(table,field)
    require(r and r[col] not in ("","-"),"missing_"+field)
    v=src.won(r[col])
    require((v<=0 if split is None else v>=0 and table.index(r)>split),"cashDirection")
    return abs(v)


def line_values(doc,col,notes):
    unit=doc["unitWon"]
    inv,fin=doc["investing"],doc["financing"]
    require(type(unit) is int and unit in src.UNITS.values() and len(doc["operating"])==3 and
            re.fullmatch(PATTERNS[CFO],src.label(doc["operating"][0])) and
            all(re.fullmatch(START,src.label(t[0][0])) and t[0][0].startswith(name) and
                all(len(z)==3 for z in t) for t,name in ((inv,"투자"),(fin,"재무"))),"cashShape")
    ins=grouped_spend(inv,col)
    outs=grouped_spend(fin,col)
    result={CFO:src.won(doc["operating"][col]), PPE:expense(inv,PPE,col,ins)}
    if "flat" in notes:
        # Missing acquisitions can only be inferred for an exhaustive cash breakdown
        # with no residual AND a separately reconciled unchanged asset schedule.
        require(ins is None and all(re.fullmatch(
            r"기타수취채권의(?:감소|증가)|유형자산의처분(?:으로인한현금유입)?|유형자산의취득|매도가능금융자산의취득|지분법적용투자지분의취득",
            z[0]) for z in inv[1:]) and sum(amount(z[col]) for z in inv[1:])==src.won(inv[0][col]),"unexplainedInvestment")
        result[IA]=0
    else:
        result[IA]=expense(inv,IA,col,ins)
    result[LEASE]=expense(fin,LEASE,col,outs)
    # Never drop a separate capex row just because the parent row also matched.
    require(not any(re.fullmatch(r"(?:토지|건물|기계장치|개발비|소프트웨어|산업재산권|차량운반구|설비|건설중인자산의증가)(?:의)?(?:취득|증가)?",z[0])
                    and amount(z[col]) for z in inv[1:]),"splitCapex")
    if find(inv,CIP):
        require(ins is None and sum(amount(z[col]) for z in inv[1:])==src.won(inv[0][col]),"constructionSubtotal")
        result[CIP]=expense(inv,CIP,col,ins)
    return {k:v*unit for k,v in result.items()}


def bound(doc,receipt):
    require(doc["versions"] and all(re.fullmatch("[0-9]{14}",v) for v in doc["versions"]) and
            doc["versions"][0]==receipt==max(doc["versions"]) and
            doc["corrected"] is (len(doc["versions"])>1) and re.fullmatch("[0-9a-f]{64}",doc["sha256"])
            and doc["link"].startswith(src.BASE+"report/viewer.do?rcpNo="+receipt+"&"),"invalidCashDocument")


def match(pair, f, entry):
    require(set(pair)=={"recent","prior"} and entry["scope"]==f["scope"] and
            entry["periodEnd"]==f["periodEnd"] and entry["recentReceipt"]==f["receipts"]["recent"],"cashIdentity")
    new,old=pair["recent"],pair["prior"]
    notes=needed_notes(pair)
    for key,doc in pair.items():
        require(doc["receipt"]==f["receipts"][key],"cashReceipt")
        bound(doc["document"],doc["receipt"])
        if notes:
            note=doc["note"]
            bound(note["document"],doc["receipt"])
            require(note["kind"]==notes[0] and note["document"]["versions"]==doc["document"]["versions"] and
                    note["document"]["sha256"]!=doc["document"]["sha256"],"noteMismatch")
            if notes==["flat"]:
                require(len(note["balancesThousand"])==2 and all(len(row)==3 and all(type(z) is int for z in row) and row[0]==row[1]==row[2]>0
                        for row in note["balancesThousand"]),"intangibleMovement")
    now=line_values(new,1,notes)
    comp=line_values(new,2,notes)
    if notes==["flat"]:
        require(new["note"]["balancesThousand"][1]==old["note"]["balancesThousand"][0],"movementChanged")
    if notes==["leaseBridge"]:
        # The prior report calls this a bond repayment. Record corroboration but
        # never silently turn a reclassification into a passed lease test.
        require(new["note"]["currentLeaseThousand"]!=old["note"]["currentLeaseThousand"],"leasePeriod")
        prev=old["financing"]
        require(sum(amount(z[1]) for z in prev[1:])==src.won(prev[0][1])==src.won(new["financing"][0][2])
                and find(prev,LEASE)[1]=="" and not any("전환사채" in z[0] and amount(z[2]) for z in new["financing"]),
                "leaseSections")
        alt=one((z for z in prev if z[0]=="전환사채의감소"),"leaseCaptionMismatch")
        note=old["note"]["currentLeaseThousand"]
        require(-src.won(alt[1])*old["unitWon"]==comp[LEASE] and
                abs(comp[LEASE]+(note[1]+note[2])*1000)<=1000,"leaseBridgeMismatch")
        require(abs(now[LEASE]+sum(new["note"]["currentLeaseThousand"][1:3])*1000)<=1000 and
                sum(amount(z[1]) for z in new["financing"][1:])==src.won(new["financing"][0][1]),"leaseNoteConflict")
        raise src.Gap("leaseCaptionMismatch")
    old_values=line_values(old,1,notes)
    require(comp==old_values,"cashColumnsMismatch")
    out={}
    for key,values in (("recent",now),("prior",old_values)):
        for field in FIELDS:
            for p in ([key,"directPrior"] if key=="prior" else [key]):
                known=f["periods"][p].get(field)
                require((type(known) is int and known==values[field]) or
                        (known is None and (field==LEASE or field==IA and "flat" in notes)),"cashApiMismatch")
            stored=((entry.get("cashTrend") or {}).get("value") or {}).get("periods",{}).get(key)
            if stored:
                require(stored["receipt"]==pair[key]["receipt"] and stored[field]==values[field],"cashLedgerMismatch")
            for witness in ("matched"+key.title(), "cashOriginalReplay" if key=="recent" else None):
                known=((entry.get(witness) or {}).get("value") or {}) if witness else {}
                cell=(known.get("rows") or {}).get(field)
                if cell:
                    require(known.get("receipt")==pair[key]["receipt"] and cell.get("won")==values[field],"cashLedgerMismatch")
        after=values[CFO]-sum(v for k,v in values.items() if k!=CFO)
        require(all(type(x) is int and abs(x)<=src.MAX_WON for x in (*values.values(),after)),"cashRange")
        out[key]=values | {"receipt":pair[key]["receipt"], "documentSha256":pair[key]["document"]["sha256"],
                           "cashAfterInvestmentAndFinancingLeaseWon":after}
    return {"basis":"pairedDartCashStatements","usedForValuation":False,"executionEnabled":False,
            "periods":out,"noteMethod":notes[0] if notes else None}
