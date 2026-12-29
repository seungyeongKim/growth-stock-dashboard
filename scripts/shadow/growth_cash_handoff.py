"""Replay public DART sections only for cash rows the daily XML pass did not reconcile."""
import re
import time

import growth_owner_source as source
from growth_owner_source import require, won
import growth_screen_recheck as screen

CASH="autoCashReconciliationPending"
TAX="cashTaxPaidWon"
FIELDS={"cfoWon":"영업현금","tangibleSpendWon":"유형자산 취득","intangibleSpendWon":"무형자산 취득",
        "leaseSpendWon":"리스 원금","pretaxWon":"세전이익",TAX:"법인세 납부·환급"}
LABELS={"annual":"연간","recent":"당기","prior":"전년 동기"}
REFS={"annual":"annualReceipt","recent":"recentReceipt","prior":"priorPeriodReceipt"}
TAX_CAP=r"(?:영업활동으로분류된)?법인세(?:의)?(?:납부(?:액|\(환급\))?|환급\(납부\))"


def requested(gaps):
    return {(x["period"],x["field"]) for x in gaps.get("cashRowsNeedingReview",[])
            if x.get("field") in FIELDS and x.get("period") in LABELS}


def next_cash(gaps):
    unresolved=requested(gaps)
    if gaps.get("originalGaps") or not gaps.get("scope"):
        return "현금흐름 대조: 누락된 정기보고서 원문과 같은 기간 재무표를 다시 수집."
    fields=[]
    for k,label in FIELDS.items():
        names=[v for p,v in LABELS.items() if (p,k) in unresolved]
        if any(x.get("field")==k for x in gaps.get("priorComparisonsNeedingReview",[])):
            names.append("전년 비교열")
        if names:
            fields.append(label+"("+", ".join(names)+")")
    return "현금흐름 재확인: "+" · ".join(fields)+"." if fields else None


def parse(body,end,scope,field):
    kind="income" if field=="pretaxWon" else "cash"
    table=source.title_rows(body,end,kind,scope)
    unit=source.UNITS[source.rows(body)[0][-1][0]]
    annual=end.endswith("-12-31")
    if kind=="income":
        require(not annual and table[1]==["3개월","누적"]*2,"incomeColumns")
        pattern=r"법인세(?:비용)?차감전순이익(?:\(손실\))?"
        indexes=[2,4]
    else:
        pattern=TAX_CAP if field==TAX else screen.PATTERNS[field]
        indexes=[1,2]
    def caption(row):
        return re.sub(r"^(?:[ⅠⅡⅢⅣⅤⅥⅦⅧIVX]+|\d+)\.","",row[0])
    hits=[i for i,x in enumerate(table) if x and re.fullmatch(pattern,caption(x))]
    require(len(hits)==1,"ambiguousOrMissing")
    idx=hits[0]
    line=table[idx]
    require(len(line)==(5 if kind=="income" else len(table[0])) and len(table[0]) in ((3,4) if annual else (3,)),"periodColumns")
    if field=="cfoWon":
        require(idx==1,"operatingPosition")
    if field in ("leaseSpendWon","intangibleSpendWon","tangibleSpendWon"):
        # Do not reuse a similarly captioned operating lease or a note in another section.
        group="재무" if field=="leaseSpendWon" else "투자"
        headings=[(i,caption(x)) for i,x in enumerate(table) if x and
                  re.fullmatch(r"(?:영업|투자|재무)활동(?:으로인한|으로분류된)?(?:순)?현금흐름",caption(x))]
        require([v[:2] for _,v in headings]==["영업","투자","재무"] and
                next((v[:2] for i,v in reversed(headings) if i<idx),None)==group,"activityMismatch")
        if field=="tangibleSpendWon":
            require(not any(x and "건설중인자산의취득" in x[0] for x in table),"splitAcquisitions")
    if field==TAX:
        boundary=next((i for i,x in enumerate(table) if x and caption(x).startswith("투자활동") and "현금흐름" in x[0]),None)
        require(boundary and 1<idx<boundary and re.fullmatch(screen.PATTERNS["cfoWon"],caption(table[1])),"taxSection")
    amounts=[]
    for col in indexes[:1] if annual else indexes:
        v=won(line[col])*unit
        require(abs(v)<=source.MAX_WON,"amountRange")
        if field in ("leaseSpendWon","intangibleSpendWon","tangibleSpendWon"):
            require(v<=0,"ambiguousOutflow")
            v=-v
        if field==TAX:
            v=-v
        amounts.append(v)
    return {"unitWon":unit,"printed":line,"won":amounts[0],"row":idx,
            **({"comparativeWon":amounts[1]} if not annual else {})}


def tax_subtotal(body,end,scope,col):
    tb=source.title_rows(body,end,"cash",scope)
    unit=source.UNITS[source.rows(body)[0][-1][0]]
    labels=[re.sub(r"^(?:[ⅠⅡIV]+|\d+)\.","",a[0]) for a in tb[1:7] if a and len(a)==len(tb[0])]
    require(labels==["영업활동으로인한현금흐름","영업에서창출된현금","이자의수취","이자의지급","법인세의납부","투자활동으로인한현금흐름"],"taxSubtotalShape")
    amounts=[won(a[col])*unit for a in tb[1:6]]
    require(all(abs(v)<=source.MAX_WON for v in amounts) and amounts[-1]<0 and sum(amounts[1:])==amounts[0],"taxSubtotal")
    return amounts


def signed_payment(facts,flows):
    """Only the fully cross-footed, signed cash-flow convention may change display direction."""
    require(set(flows)=={"recent","annual","prior","comparative"} and flows["prior"]==flows["comparative"],"priorTaxChanged")
    for period,v in flows.items():
        row=facts["directPrior" if period=="prior" else "prior" if period=="comparative" else period]
        require(len(v)==5 and all(type(n) is int and abs(n)<=source.MAX_WON for n in v) and
                type(row.get(TAX)) is int and type(row.get("cfoWon")) is int and
                v[0]==row["cfoWon"]==sum(v[1:]) and v[-1]==row[TAX]<0,"unprovenTaxDirection")
    return {p:-flows[p][-1] for p in REFS}


def verify(name,facts,pairs,read):
    refs={p:facts[k] for p,k in REFS.items()}
    end=facts["periodEnd"]
    require(len(set(refs.values()))==3 and end[5:] in ("06-30","09-30") and name,"periodOrIssuer")
    y=str(int(end[:4])-1)
    ends={"annual":y+"-12-31","recent":end,"prior":y+end[4:]}
    witnesses={}
    def section(p,kind):
        if (p,kind) not in witnesses:
            rc=refs[p]
            body,meta=source.bound_sections(read,rc,name,ends[p],facts["scope"])(kind)
            witnesses[p,kind]=(body,meta|{"source":source.public(rc),"receipt":rc,"periodEnd":ends[p]})
        return witnesses[p,kind]
    matches={}
    for p,k in sorted(pairs):
        try:
            body,meta=section(p,"income" if k=="pretaxWon" else "cash")
            hit=parse(body,ends[p],facts["scope"],k)
            v=facts[p].get(k)
            require(type(v) is int and hit["won"]==v,"amountMismatch")
            if p=="prior":
                require(facts["directPrior"].get(k)==v,"priorConflict")
                direct,_=section("recent","income" if k=="pretaxWon" else "cash")
                other=parse(direct,end,facts["scope"],k)
                require(other["comparativeWon"]==v,"comparativeConflict")
                hit["comparison"]=other
            matches[p,k]=hit
        except (LookupError,ValueError,TypeError,OSError):
            continue
    flows={}
    if any(k==TAX for _,k in pairs) and all(type(facts[p].get(TAX)) is int and facts[p][TAX]<0 for p in REFS):
        try:
            flows={p:tax_subtotal(section(p,"cash")[0],ends[p],facts["scope"],1) for p in REFS}
            flows["comparative"]=tax_subtotal(section("recent","cash")[0],end,facts["scope"],2)
            paid=signed_payment(facts,flows)
            for p in REFS:
                hit=parse(section(p,"cash")[0],ends[p],facts["scope"],TAX)
                require(hit["won"]==paid[p],"taxSign")
                matches[p,TAX]=hit
        except (LookupError,ValueError,TypeError,OSError):
            flows={}
    return {"scope":facts["scope"],"periodEnd":end,"receipts":refs,
            "documents":{p+":"+kind:meta for (p,kind),(_,meta) in witnesses.items()},
            "rows":[{"period":p,"field":k}|v for (p,k),v in sorted(matches.items()) if (p,k) in pairs],
            "taxSubtotals":flows,"executionEnabled":False}


def recover(facts,name,fetch):
    """The API statement remains immutable. Supplement an absent cell, never an explicit zero."""
    import growth_cash_notes as notes
    if not fetch or not facts or not name or not isinstance(facts.get("directPrior"),dict):
        return facts
    if not any((facts.get(p) or {}).get(k) is None for k in notes.ROW_KEYS for p in (*REFS,"directPrior")):
        return facts
    try:
        packet=fetch(name,facts,{("prior","notes")})
        if not packet:
            return facts
        verified=packet.get("originalComparison")
        if not verified:
            return facts
        require(verified.get("issuer")==source.clean(name),"issuerChanged")
        enriched=notes.enrich(facts,verified)
        enriched["verifiedCashNotes"]=verified
        return enriched
    except (LookupError,TypeError,ValueError,OSError):
        return facts


def session(read=source.read_url,seconds=65):
    """Share only within one collection. Offline tests, prior-session replays and errors stay held."""
    cache={}
    budget=[seconds]
    def load(url):
        if url not in cache:
            require(budget[0]>0,"budget")
            start=time.monotonic()
            try:
                cache[url]=read(url)
            finally:
                budget[0]-=time.monotonic()-start
        return cache[url]
    def fetch(name,facts,pairs):
        try:
            if pairs=={("prior","notes")}:
                import growth_cash_notes as notes
                return {"originalComparison":notes.consult(name,facts,load)}
            return verify(name,facts,pairs,load)
        except (LookupError,TypeError,ValueError,OSError):
            return None
    return fetch


def note_packet(details,accepted,facts):
    """Preserve a distinction between viewer aggregates and values printed in a single XML cell."""
    rows=[]
    method=details["method"]
    for p,k in sorted(accepted):
        rows.append({"period":p,"field":k,"won":facts[p][k],"unitWon":1,"origin":"originalAndNotes",
                     "comparison":{"comparativeWon":facts[p][k]} if p=="prior" else {},"method":method})
    return {"scope":details["scope"],"periodEnd":details["periodEnd"],"receipts":details["receipts"],
            "rows":rows,"documents":details["documents"],"verifiedNotes":details,
            "taxSubtotals":{},"executionEnabled":False}


def from_notes(details,documents,facts,pending,prior):
    from growth_cash_notes import ROW_KEYS
    require(set(documents)==set(REFS) and details["executionEnabled"] is False and
            details["independentApproval"] is False and details["periodEnd"]==facts["periodEnd"] and
            details["scope"]==facts["scope"] and details["receipts"]=={p:facts[k] for p,k in REFS.items()},"scopeOrRefs")
    for p,doc in documents.items():
        require(not doc.get("issue") and doc["receipt"]==details["receipts"][p] and doc["source"]==source.public(doc["receipt"])
                and re.fullmatch("[a-f0-9]{64}",doc["documentSha256"]),"wrongOwnerXml")
    periodRows=details["periods"]
    staged={}
    for v in pending:
        p,k=v["period"],v["field"]
        fields=details["supplements"]
        supplied=k in fields.get(p,{}) or (p=="prior" and k in fields.get("directPrior",{}))
        if k not in ROW_KEYS or not supplied:
            continue
        def amount(period):
            target=periodRows[period]
            return target["spendWon"][k] if details["method"]=="components" else target["won"]
        n=amount(p)
        require(type(n) is int and n>=0 and facts[p][k]==n and
                (p!="prior" or n==amount("comparison")==facts["directPrior"][k]),"basisDiffers")
        old=documents[p]["cashRows"].get(k)
        require(not old or type(old["won"]) is int and old["won"]==n,"statementConflict")
        staged[p,k]=n
    remaining=[]
    for v in prior:
        k=v["field"]
        if ("prior",k) not in staged:
            remaining.append(v)
            continue
        require(v["directReceipt"]==facts["priorPeriodReceipt"] and v["comparativeReceipt"]==facts["recentReceipt"] and
                (v["directWon"] is None or v["directWon"]==staged["prior",k]) and
                (v["comparativeWon"] is None or v["comparativeWon"]==staged["prior",k]),"changedComparative")
    for (p,k),n in staged.items():
        documents[p]["cashRows"].setdefault(k,{"won":n,"origin":"originalAndNotes","unitWon":1,
            "method":details["method"],"statementSha256":details["documents"][p+":cash"]["sha256"]})
        documents[p]["cashMatch"][k]=True
    return set(staged),remaining


def auto_notes(docs,facts,issuer,viewer):
    import growth_cash_notes as notes
    try:
        recorded=facts["verifiedCashNotes"]
        if not all(doc.get("cashRows") for doc in docs.values()):
            return None
        raw={p:dict(facts[p]) for p in (*REFS,"directPrior")}
        for p,added in recorded["supplements"].items():
            for field,n in added.items():
                require(raw[p][field]==n,"inputChanged")
                raw[p][field]=None
        # Read through this session's bounded cache; never trust a saved assertion of completion.
        repeated=viewer(issuer,facts|raw,{("prior","notes")})
        require(repeated and repeated.get("originalComparison")==recorded,"cashNotesChanged")
        pairs=[{"period":p,"field":k} for p in REFS for k in notes.ROW_KEYS
               if k in recorded["supplements"].get(p,{}) or
               (p=="prior" and k in recorded["supplements"].get("directPrior",{}))]
        accepted,_=from_notes(recorded,docs,facts,pairs,[])
        return note_packet(recorded,accepted,facts) if accepted else None
    except (ValueError,LookupError,TypeError,OSError):
        return None


def reconcile(documents,facts,fetch,name):
    if not fetch or set(documents)!=set(REFS) or any(
            not isinstance(d.get("cashRows"),dict) or not isinstance(d.get("cashMatch"),dict) or
            d.get("issue") or not isinstance(d.get("receipt"),str) or not re.fullmatch("[0-9]{14}",d["receipt"]) or
            d["receipt"]!=facts.get(REFS[k]) or
            d.get("source")!=source.public(d["receipt"]) or not re.fullmatch("[0-9a-f]{64}",d.get("documentSha256") or "")
            for k,d in documents.items()):
        return None
    if (any(not isinstance(facts.get(k),dict) for k in (*REFS,"directPrior")) or
            facts.get("scope") not in ("CFS","OFS") or facts.get("hasInterim") is False):
        return None
    support=facts.get("verifiedCashNotes",{}).get("supplements",{})
    pairs={(p,k) for p,doc in documents.items() for k in FIELDS
           if k not in support.get(p,{}) and (p!="prior" or k not in support.get("directPrior",{}))
           and not doc["cashMatch"].get(k) and type(facts[p].get(k)) is int and
           (not doc["cashRows"].get(k) or k==TAX)}
    if not pairs:
        return None
    packet=fetch(name,facts,pairs)
    if not packet:
        return None
    if (packet.get("executionEnabled") is not False or packet.get("scope")!=facts["scope"] or
            packet.get("periodEnd")!=facts["periodEnd"] or
            packet.get("receipts")!={k:facts[key] for k,key in REFS.items()}):
        return None
    flows=packet["taxSubtotals"]
    if flows and any((k,TAX) not in pairs or (documents[k]["cashRows"].get(TAX) or {}).get("won")
                     not in (None,-facts[k][TAX]) for k in REFS):
        return None
    if flows:
        try:
            signed_payment(facts,flows)
        except (TypeError,ValueError,LookupError):
            return None
    accepted=[]
    for hit in packet["rows"]:
        period,key=hit["period"],hit["field"]
        doc=documents[period]
        signed=key==TAX and flows
        expected=-facts[period][key] if signed else facts[period][key]
        old=doc["cashRows"].get(key)
        if (period,key) not in pairs or type(hit["won"]) is not int or (
                period=="prior" and not signed and
                (hit.get("comparison",{}).get("comparativeWon")!=expected or facts["directPrior"].get(key)!=expected)):
            continue
        if hit["won"]!=expected or old and old.get("won")!=expected:
            continue
        # The XML block number belongs to the XML, not the viewer's table.
        if not old:
            doc["cashRows"][key]={"won":expected,"printed":hit["printed"],"unitWon":hit["unitWon"],
                                  "viewerRow":hit["row"],"origin":"receiptBoundViewer"}
        if signed:
            doc["cashRows"][key]["flowSignVerified"]=True
            doc["cashRows"][key]["reportedFlowWon"]=facts[period][key]
        doc["cashMatch"][key]=True
        accepted.append(hit)
    if not accepted:
        return None
    if flows and not all(doc["cashRows"].get(TAX,{}).get("flowSignVerified") for doc in documents.values()):
        for p,doc in documents.items():
            tax=doc["cashRows"].get(TAX,{})
            if tax.pop("flowSignVerified",False):
                tax.pop("reportedFlowWon",None)
                doc["cashMatch"][TAX]=False
        accepted=[x for x in accepted if x["field"]!=TAX]
        flows={}
    return packet|{"rows":accepted,"taxSubtotals":flows} if accepted else None


def bind_tax(evidence,proof,facts):
    # Keep the API values intact. Never interpret a negative net refund as a payment by abs().
    if proof and proof["taxSubtotals"]:
        paid=signed_payment(facts,proof["taxSubtotals"])
        for p,value in paid.items():
            evidence[p]["paymentProof"]={"reportedFlowWon":facts[p][TAX],"paidWon":value,
                                         "receipt":facts[REFS[p]],"parts":proof["taxSubtotals"][p]}
        evidence["prior"]["paymentProof"]["comparison"]=proof["taxSubtotals"]["comparative"]
    return evidence


def paid_amount(evidence,facts,p):
    require(set(evidence)==set(REFS) and all(type(evidence[k][TAX]) is int for k in REFS),"taxPeriods")
    flows={}
    for k,ref in REFS.items():
        v=evidence[k]
        proof=v["paymentProof"]
        require(proof["receipt"]==v["receipt"]==facts[ref] and v[TAX]==proof["reportedFlowWon"]==facts[k][TAX]
                and type(proof["paidWon"]) is int and proof["paidWon"]==-v[TAX],"taxReceiptOrDirection")
        flows[k]=proof["parts"]
    flows["comparative"]=evidence["prior"]["paymentProof"]["comparison"]
    return signed_payment(facts,flows)[p]


def pending_text(gaps):
    return next_cash(gaps) or "현금흐름 대조: 누락 공시·자료 범위와 전년 비교 금액 확인."


def followup(row,company,day,fetch):
    """Revisit an immutable held publication. Do not overwrite daily quotes, checks or prices."""
    from copy import deepcopy
    f=company["accountingFacts"]
    refs=f["receipts"]
    require(company["status"]=="held" and CASH in company["reasonCodes"] and f["observedOn"]==day and
            f["periodEnd"]==row["periodEnd"] and f["scope"]==row["scope"] and
            row["recentReceipt"]==refs["recent"] and row["summary"]["annualReceipt"]==refs["annual"] and
            row["summary"]["cash"]["prior"]["receipt"]==refs["prior"] and
            row.get("usedForValuation") is False and set(refs)==set(REFS),"differentPublication")
    audit=company.get("accountingAudit") or (company.get("discovery") or {}).get("automaticReview") or {}
    gaps=row["cashGaps"]
    require(gaps["source"].get("observedOn")==day and all(ref[:8]<day.replace("-","") for ref in refs.values()),"oldGaps")
    pending=gaps["value"]["cash"]
    info=company["filingEvidenceLedger"]["topics"]["cash"]
    require(len(pending)+len(gaps["value"]["prior"])==info["unverifiedRows"]+len(info["differences"])+
            len(info["priorDifferences"]) and pending,"differentGapCount")
    facts=f|f["periods"]|{k:refs[p] for p,k in REFS.items()}
    docs={}
    for p,rc in refs.items():
        archived=row["matched"+p.title()]
        raw=archived["value"]
        require(archived["source"]["observedOn"]==day and raw["receipt"]==rc,"oldAudit")
        found=(audit.get("receiptBasis") or {}).get(p)
        need=[v for v in pending if v["period"]==p]
        require(all(v["receipt"]==rc and v["documentSha256"]==raw["documentSha256"] and v["source"]==source.public(rc)
                    and v["statementWon"]==facts[p].get(v["field"]) for v in need),"staleAmount")
        if found:
            require(found["receipt"]==rc and found["documentSha256"]==raw["documentSha256"],"differentDocument")
            docs[p]=deepcopy(found)
        else:
            require(all(raw["rows"].get(k,{}).get("won")==facts[p].get(k) and type(facts[p].get(k)) is int
                        for k in FIELDS if not any(z["field"]==k for z in need)),"missingAudit")
            docs[p]={"receipt":rc,"source":source.public(rc),"documentSha256":raw["documentSha256"],
                     "cashRows":deepcopy(raw["rows"]),"cashMatch":{k:True for k in raw["rows"]}}
    # Supply the receipt references that the daily publisher already checked.
    facts["sources"]=company.get("sources") or []
    facts=recover(facts,company["name"],fetch)
    proof=None if facts.get("verifiedCashNotes") else reconcile(docs,facts,fetch,company["name"])
    accepted={(v["period"],v["field"]) for v in (proof or {}).get("rows",[])}
    remaining=[v for v in pending if (v["period"],v["field"]) not in accepted]
    prior=gaps["value"]["prior"]
    if facts.get("verifiedCashNotes"):
        details=facts["verifiedCashNotes"]
        accepted,prior=from_notes(details,docs,facts,pending,prior)
        remaining=[x for x in pending if (x["period"],x["field"]) not in accepted]
        proof=note_packet(details,accepted,facts)
    require(accepted<=set((v["period"],v["field"]) for v in pending),"unrelatedField")
    require(len(pending)==len({(v["period"],v["field"]) for v in pending}) and
            all(v["period"] in REFS and v["field"] in FIELDS for v in pending) and
            all(v["field"] in FIELDS for v in prior),"ambiguousFields")
    if not remaining and not prior:
        def matches(p,doc,k):
            basis=facts[p].get(k)
            printed=doc["cashRows"].get(k,{})
            return (doc["cashMatch"].get(k) is True and type(basis) is int and type(printed.get("won")) is int and
                    (printed["won"]==basis or k==TAX and printed.get("flowSignVerified") is True and
                     proof and proof["taxSubtotals"] and -printed["won"]==basis<0))
        require(all(all(matches(p,doc,k) for k in FIELDS)
                    for p,doc in docs.items()) and all(type(facts["directPrior"].get(k)) is int and
                    facts["prior"][k]==facts["directPrior"].get(k)
                    for k in FIELDS),"partialPacket")
    return {"asOf":day,"receipts":refs,"code":row["code"],"scope":row["scope"],"periodEnd":row["periodEnd"],
            "originalCount":len(pending)+len(gaps["value"]["prior"]),"gaps":sorted(p+":"+k for p,k in accepted),
            "verifiedComparisons":sorted({v["field"] for v in gaps["value"]["prior"] if v not in prior}),
            "usedForValuation":False,"executionEnabled":False,"remaining":len(remaining)+len(prior),
            "nextCheck":next_cash({"scope":row["scope"],"cashRowsNeedingReview":remaining,
                                    "priorComparisonsNeedingReview":prior}),
            "documentHashes":{p:v["documentSha256"] for p,v in docs.items()},"proof":proof}


def update_supplements(book,feed,read=source.read_url):
    import growth_accounting_review as accounting
    fetch=session(read,seconds=35)
    for code,company in feed.get("companies",{}).items():
        if CASH not in company.get("reasonCodes",[]):
            continue
        try:
            f=company["accountingFacts"]
            row=book["records"][accounting.identity(code,f["scope"],f["receipts"]["recent"])]
            row.pop("dailyCashFollowup",None)
            row["dailyCashFollowup"]=followup(row,company,feed["asOf"],fetch)
        except (TypeError,LookupError,ValueError,OSError):
            continue
