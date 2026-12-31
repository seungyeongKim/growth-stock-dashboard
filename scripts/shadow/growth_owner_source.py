"""Bounded, read-only DART statement replay for the screened universe."""

from datetime import date
from hashlib import sha256
from html import unescape
import re
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from time import sleep
import time

BASE = "https://dart.fss.or.kr/"
NET = r"(?:연결)?(?:당기|[123]?분기|반기)(?:연결)?순(?:이익|손익)(?:\(손실\))?"
PARENT = r"(?:지배기업(?:의)?소유주(?:지분)?|지배(?:기업|주주)?지분)(?:에게귀속되는" + NET + r"|순이익(?:\(손실\))?)?"
MINORITY = r"비지배(?:주주)?지분(?:에귀속되는" + NET + r"|순이익(?:\(손실\))?)?"
TERMS = {"salesWon": r"매출액|수익(?:\(매출액\))?|영업수익", "operatingWon":r"영업(?:이익|손익)(?:\(손실\))?"}
ENDS = {"06-30":("반기보고서","반기"), "09-30":("분기보고서","3분기"), "12-31":("사업보고서","")}
MAX_WON = 2**53-1


class Gap(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Gap(reason)


def public(receipt):
    require(isinstance(receipt,str) and re.fullmatch("[0-9]{14}",receipt), "missingReceipt")
    return BASE+"dsaf001/main.do?rcpNo="+receipt


def read_url(url):
    sleep(0.35)
    with urlopen(Request(url,headers={"User-Agent":"Mozilla/5.0"}),timeout=9) as response:
        require(response.geturl().startswith(BASE), "unexpectedHost")
        raw=response.read(800001)
        require(0<len(raw)<=800000,"sourceSize")
    return raw


def clean(x):
    return re.sub(r"\s+", "", unescape(re.sub(r"<[^>]*>", "", x)))


def label(x):
    return re.sub(r"\(주[석\d,]*\)$", "", re.sub(r"^(?:[IVX]+|\d+)\.", "", x))


def won(s):
    require(re.fullmatch(r"(?:-?(?:\d+|\d{1,3}(?:,\d{3})+)|\((?:\d+|\d{1,3}(?:,\d{3})+)\))",s),"unreadableAmount")
    v=int(s.replace(",","").strip("()"))*(-1 if s.startswith("(") else 1)
    require(abs(v)<=MAX_WON,"amountRange")
    return v


def rows(doc):
    tables=[]
    for tb in re.findall(r"(?is)<table\b.*?</table>", doc):
        tables.append([[clean(x) for x in re.findall(r"(?is)<t[dh]\b[^>]*>(.*?)</t[dh]>",tr)]
                       for tr in re.findall(r"(?is)<tr\b[^>]*>(.*?)</tr>",tb)])
    return tables


def node(main,receipt,kind,scope="CFS"):
    # A two-statement presentation is opt-in only in the non-pricing review.
    review = kind == "windowIncome" or (kind == "reviewIncome" and scope == "CFS")
    if review or kind == "reviewIncome":
        kind = "income"
    title={"income":"연결(?:포괄)?손익계산서","equity":"연결자본변동표",
           "notes":"연결재무제표주석","restatement":"기타재무에관한사항","cash":"연결현금흐름표"}[kind]
    heading={"notes":r"3\.", "restatement":r"8\."}.get(kind,r"2-\d+\.")
    if scope=="OFS":
        require(kind in ("income","cash","notes"),"standaloneSectionUnsupported")
        title=title.removeprefix("연결")
        heading=r"5\." if kind=="notes" else r"4-\d+\."
    else:
        require(scope=="CFS","scopeMismatch")
    blocks=re.split(r"var\s+node\d+\s*=\s*\{\}",main)
    matches=[]
    for block in blocks:
        kv=dict(re.findall(r"""node\d+\['(\w+)'\]\s*=\s*"([^"]+)";""",block))
        if re.fullmatch(heading+title,clean(kv.get("text",""))):
            matches.append(kv)
    if review and len(matches)==2:
        prefix="연결" if scope=="CFS" else ""
        normal=[x for x in matches if re.fullmatch(heading+prefix+"손익계산서",clean(x["text"]))]
        other=[x for x in matches if re.fullmatch(heading+prefix+"포괄손익계산서",clean(x["text"]))]
        require(len(normal)==len(other)==1 and normal[0].get("rcpNo")==other[0].get("rcpNo")==receipt and
                normal[0].get("dcmNo")==other[0].get("dcmNo") and
                normal[0].get("eleId")!=other[0].get("eleId"),"ambiguousStatementPair")
        matches=normal
    require(len(matches)==1,"ambiguousConsolidatedSection")
    meta=matches[0]
    keys=("rcpNo","dcmNo","eleId","offset","length","dtd")
    require(meta.get("rcpNo")==receipt and all(re.fullmatch(r"[0-9]+",meta.get(k,""))for k in keys[:-1])
            and meta.get("dtd") in ("dart4.xsd","dart3.xsd"),"invalidSection")
    return BASE+"report/viewer.do?"+urlencode({k:meta[k] for k in keys})


def title_rows(body,end,kind,scope="CFS"):
    y,mmdd=end[:4],end[5:].replace("-",".")
    tabs=rows(body)
    require(len(tabs)==2 and len(tabs[0])>=4 and len(tabs[0][-1])==1 and tabs[0][-1][0] in UNITS,"statementUnitOrShape")
    require(scope in ("CFS","OFS") and (kind!="equity" or tabs[0][-1]==["(단위:원)"]),"scopeOrUnitMismatch")
    head,tb=tabs
    title={"income":"(?:포괄)?손익계산서","equity":"자본변동표","cash":"현금흐름표"}[kind]
    require(re.fullmatch(("연결" if scope=="CFS" else "")+title,head[0][0]),"scopeMismatch")
    for i in (1,2):
        yr=str(int(y)-i+1)
        term=ENDS[end[5:]][1]
        require(re.fullmatch(r"제\d+기"+term+re.escape(yr+".01.01부터"+yr+"."+mmdd+"까지"),head[i][0]),"periodMismatch")
        if kind in ("income","cash"):
            require(tb[0][i]==head[i][0].split(yr+".",1)[0],"columnPeriodMismatch")
    return tb


def unique(tb,pattern):
    found=[i for i,r in enumerate(tb) if r and re.fullmatch(pattern,label(r[0]))]
    require(len(found)==1,"missingOrAmbiguousRow")
    return found[0]


UNITS={"(단위:원)":1,"(단위:천원)":1000,"(단위:백만원)":1000000}


def parse_income(body,end,*,historical=False,scope="CFS",review_labels=None):
    tb=title_rows(body,end,"income",scope)
    if review_labels:
        tb=[[review_labels(r[0]),*r[1:]] if r else r for r in tb]
    unit=UNITS[rows(body)[0][-1][0]]
    def money(x):
        n=won(x)*unit
        require(abs(n)<=MAX_WON,"amountRange")
        return n
    annual=end.endswith("12-31")
    if not annual:
        require(len(tb[0])==3 and tb[1]==["3개월","누적"]*2,"quarterColumnMismatch")
    def amounts(row):
        require(len(row)==(len(tb[0]) if annual else 5),"unalignedColumns")
        return row[1:2] if annual else row[1:]
    labels=["annual"] if annual else ["quarter","current","priorQuarter","comparative"]
    result={k:{} for k in labels}
    def fill(key,row):
        for k,v in zip(labels,amounts(row),strict=True):
            result[k][key]=money(v)
    for key,pattern in TERMS.items():
        fill(key,tb[unique(tb,pattern)])
    idx=unique(tb,NET)
    fill("pretaxWon",tb[unique(tb,r"법인세(?:비용)?차감전순이익(?:\(손실\))?")])
    fill("totalWon",tb[idx])
    if scope=="OFS":
        require(not any(x and re.fullmatch(PARENT+"|"+MINORITY,label(x[0])) for x in tb),"standaloneAttribution")
        for x in result.values():
            x.update(ownerWon=x["totalWon"],minorityWon=None)
        return result
    # Some issuers allocate net income AFTER the OCI lines, before allocating
    # comprehensive income. Never use the latter attribution or a subtotal.
    headings=[i for i,z in enumerate(tb) if i>idx and z and re.fullmatch(NET+"의귀속",label(z[0]))]
    require(len(headings)<=1,"ambiguousAllocation")
    start=headings[0]+1 if headings else idx+1
    cut=next((i for i in range(start,len(tb)) if tb[i] and ("포괄" in tb[i][0] or "주당" in tb[i][0])),len(tb))
    section=tb[start:cut]
    if not section:
        return result
    owner=unique(section,PARENT)
    other=unique(section,MINORITY) if any(re.fullmatch(MINORITY,label(x[0])) for x in section if x) else None
    require(owner==0 or (other==0 and owner==1),"ambiguousAttribution")
    fill("ownerWon",section[owner])
    for k,v in zip(labels,amounts(section[other]) if other is not None else [""]*len(labels),strict=True):
        x=result[k]
        x["minorityWon"]=None if v=="" else money(v)
        require(x["ownerWon"]+(x["minorityWon"] or 0)==x["totalWon"] or historical or k in ("priorQuarter","comparative"),"attributionMismatch")
    return result


def equity_split(body,end,total):
    tb=title_rows(body,end,"equity")
    require(tb[1][0]=="지배기업의소유주에게귀속되는지분" and tb[1][1]=="비지배지분" and
            tb[2][-1]=="지배기업의소유주에게귀속되는지분합계","equityHeaders")
    def boundary(marker):
        at=[i for i,row in enumerate(tb) if row and row[0]==marker]
        require(len(at)==1,"equityDate")
        return at[0]
    start=boundary(end[:4]+".01.01(기초자본)")
    stop=boundary(end.replace("-",".")+"(기말자본)")
    block=tb[start+1:stop]
    row=block[unique(block,NET)]
    require(len(row)==len(tb[start])==len(tb[stop])==len(tb[2])+3,"equityColumns")
    owner,other,net=map(won,row[-3:])
    require(net==total and owner+other==net,"equityMismatch")
    return {"ownerWon":owner,"minorityWon":other}


def bound_sections(read,receipt,name,end,scope="CFS"):
    report=ENDS[end[5:]][0]
    main=read(public(receipt)).decode("utf-8-sig")
    title=re.findall(r"(?is)<title>(.*?)</title>",main)
    require(title and clean(title[0])==clean(name)+"/"+report+"/"+date.fromisoformat(
        receipt[:4]+"-"+receipt[4:6]+"-"+receipt[6:8]).strftime("%Y.%m.%d"),"issuerOrReportMismatch")
    family=re.search(r"""(?is)<select[^>]*id=["']family["'].*?</select>""",main)
    require(family,"correctionCheck")
    versions=re.findall(r"rcpNo=(\d{14})",family[0])
    # Never silently switch a published packet to a different version. The scan
    # itself must already point at the selected, latest corrected receipt.
    if versions!=[receipt]:
        options=re.findall(r"(?is)<option\b[^>]*rcpNo=\d{14}.*?</option>",family[0])
        require(len(options)==len(versions)>1 and len(set(versions))==len(versions) and
                versions[0]==receipt==max(versions) and "selected" in options[0].split(">")[0] and
                "[정정]"+report in clean(options[0]) and all(clean(x).endswith(report) for x in options),"correctionCheck")
    def section(key):
        link=node(main,receipt,key,scope)
        raw=read(link)
        return raw.decode("utf-8-sig"),{"link":link,"sha256":sha256(raw).hexdigest(),
                                       "versions":versions,"corrected":len(versions)>1}
    return section


def extract(read,receipt,name,end,*,historical=False,scope="CFS"):
    section=bound_sections(read,receipt,name,end,scope)
    body,proof=section("income")
    periods=parse_income(body,end,historical=historical,scope=scope)
    proof["unitWon"]=UNITS[rows(body)[0][-1][0]]
    k="annual" if "annual" in periods else "current"
    if "ownerWon" not in periods[k]:
        changes,proof["equity"]=section("equity")
        periods[k].update(equity_split(changes,end,periods[k]["totalWon"]))
    return {"receipt":receipt,"periodEnd":end,"source":public(receipt),"periods":periods,**proof}

def compare(rows, r, c):
    require(all(d["receipt"]==receipt for d,receipt in [
        (rows["recent"],c["recentReceipt"]), (rows["annual"],c["annualReceipt"]),
        (rows["prior"],r["summary"]["cash"]["prior"]["receipt"])]),"receiptChanged")
    current, prev, annual=rows["recent"]["periods"],rows["prior"]["periods"],rows["annual"]["periods"]["annual"]
    q,y=current["quarter"],current["current"]
    summary=r["summary"]
    def agree(witness,v,keys):
        return all(type(v.get(k)) is int and witness[k]==v[k] for k in keys)
    keys=("salesWon","operatingWon")
    for k in (*keys,"pretaxWon","ownerWon"):
        for data,p in ((summary["reported"]["recent"],y),(summary["reported"]["priorAsFiled"],current["comparative"])):
            require(data.get(k) is None or data[k]==p[k],"reportedFieldConflict")
    require(agree(y,summary["reported"]["recent"],keys+("ownerWon",)),"currentStatementConflict")
    # Missing direct API fields require two originals, never a single comparative.
    for key in keys:
        direct=summary["reported"]["priorDirect"].get(key)
        require((direct is None and prev["current"][key]==current["comparative"][key]) or
                direct==prev["current"][key],"priorPeriodConflict")
    require(summary["reported"]["priorDirect"].get("ownerWon") in (None,prev["current"]["ownerWon"])
            and summary["reported"]["priorAsFiled"].get("ownerWon",current["comparative"]["ownerWon"])==current["comparative"]["ownerWon"],
            "priorAttributionConflict")
    filed=r.get("kindReview",{}).get("value",{})
    basis=filed.get("periods",{}).get("annual",{}) if filed else r["reportedApi"]["value"]["periods"]["annual"]
    require(agree(annual,basis,keys) and basis.get("ownerWon",annual["ownerWon"])==annual["ownerWon"] and
            annual["totalWon"]==c["annualTotalNet"],"annualConflict")
    for name,period in (("annual",annual),("recent",y),("prior",prev["current"])):
        api=r.get("reportedApi",{}).get("value",{})
        if api:
            require(api["scope"]==c["scope"] and api["receipts"][name]==rows[name]["receipt"] and
                    all(period[k]==a for k,a in api["periods"][name].items() if k in keys or k=="ownerWon" and name!="prior"),"apiConflict")
            if name=="prior":
                for field,direct in (("prior",current["comparative"]),("directPrior",period)):
                    amount=api["periods"].get(field,{}).get("ownerWon")
                    require(amount is None or amount==direct["ownerWon"],"priorOwnerConflict")
    snap=r.get("reportedStatementSnapshot",{}).get("value",{})
    if snap:
        require(snap["scope"]==r["scope"] and snap["receipt"]==r["recentReceipt"] and snap["ownerWon"]==y["ownerWon"]
                and snap.get("priorAsFiledOwnerWon",current["comparative"]["ownerWon"])==current["comparative"]["ownerWon"]
                and (not snap.get("annual") or (snap["annual"]["receipt"]==rows["annual"]["receipt"]
                     and snap["annual"]["ownerWon"]==annual["ownerWon"])),"snapshotConflict")
    for field in ("singleQuarter","priorComparableQuarter"):
        if snap.get(field):
            require(agree(current["quarter" if field=="singleQuarter" else "priorQuarter"],snap[field],keys+("ownerWon",)),"snapshotQuarterConflict")
    for key,field in (("quarterCheck","current"),("comparativeQuarter","current"),("standaloneQuarter","amounts")):
        packet=r.get(key,{}).get("value",{})
        if packet:
            p=packet.get("periods",packet)[field]
            require(agree(q,p,keys) and p.get("ownerWon",q["ownerWon"])==q["ownerWon"],"singleQuarterConflict")
    delta={}
    for a,b in (("priorQuarter","quarter"),("comparative","current")):
        left,right=current[a],prev[b]
        for k in (*keys,"ownerWon","totalWon","minorityWon"):
            if k not in right:
                continue  # Equity statement corroborates YTD only, never a standalone quarter.
            if left.get(k)!=right.get(k):
                delta[a+":"+k]=[left.get(k),right.get(k)]
        if "ownerWon" in right and right["ownerWon"]+(right["minorityWon"] or 0)!=right["totalWon"]:
            delta[b+":allocationResidualWon"]=right["totalWon"]-right["ownerWon"]-(right["minorityWon"] or 0)
        if "ownerWon" in left and left["ownerWon"]+(left["minorityWon"] or 0)!=left["totalWon"]:
            delta[a+":allocationResidualWon"]=left["totalWon"]-left["ownerWon"]-(left["minorityWon"] or 0)
    return delta


def review(row,c,read=read_url):
    end=row["periodEnd"]
    yr=int(end[:4])
    refs={"recent":c["recentReceipt"], "prior":row["summary"]["cash"]["prior"]["receipt"], "annual":c["annualReceipt"]}
    require(row["code"]==c["code"] and row["scope"]==c["scope"] and c["scope"] in ("CFS","OFS") and row["recentReceipt"]==refs["recent"]
            and row["summary"]["annualReceipt"]==refs["annual"] and end[5:] in ("09-30","06-30"),"scopeOrReceipt")
    dates={"recent":end,"prior":str(yr-1)+end[4:],"annual":str(yr-1)+"-12-31"}
    proof={}
    result={"schema":1,"code":c["code"],"scope":c["scope"],"periodEnd":end,"receipts":refs,"documents":proof,
            "usedForValuation":False,"executionEnabled":False}
    for key in ("recent","prior","annual"):
        try:
            proof[key]=extract(read,refs[key],c["name"],dates[key],historical=key=="prior",scope=c["scope"])
        except (OSError,TimeoutError):
            return result | {"state":"sourceUnavailable","failedPeriod":key}
        except (Gap,LookupError,TypeError,ValueError) as exc:
            return result | {"state":"statementPending","failedPeriod":key,"issue":str(exc) if isinstance(exc,Gap) else "layoutChanged"}
    try:
        diff=compare(proof,row,c)
        if not diff:
            old=proof["prior"]["periods"]["quarter"]
            vs=proof["recent"]["periods"]["priorQuarter"]
            require(all(old.get(k)==vs.get(k) for k in ("salesWon","operatingWon","pretaxWon","totalWon")),"priorQuarterConflict")
    except (Gap,LookupError,TypeError) as exc:
        return result | {"state":"conflict","issue":str(exc) if isinstance(exc,Gap) else "incompleteEvidence"}
    result.update(state="comparisonConflict" if diff else "matched",differences=diff)
    return result


def refresh(book,market,read=read_url,limit=4):
    """At most four unresolved issuers per run, with no credentials and no order or valuation inputs."""
    from growth_accounting_review import identity
    jobs=[]
    for c in market["items"]:
        row=book["records"].get(identity(c["code"],c["scope"],c["recentReceipt"]))
        if not row or row.get("usedForValuation") is not False or c["scope"] not in ("CFS","OFS") or not (row.get("kindReview") or row.get("reportedApi")):
            continue
        prior=row.get("summary",{}).get("cash",{}).get("prior",{}).get("receipt")
        existing=row.get("originalAttribution",{})
        refs={"recent":c["recentReceipt"],"annual":c["annualReceipt"],"prior":prior}
        if existing.get("receipts")!=refs:
            row.pop("originalAttribution",None)
            existing={}
        extra=row.get("screenRecheck",{})
        if extra.get("receipts")!=refs or extra.get("scope")!=c["scope"] or extra.get("periodEnd")!=row["periodEnd"]:
            row.pop("screenRecheck",None)
            extra={}
        if row["periodEnd"][5:] not in ("06-30","09-30") or not prior:
            continue
        if (not existing and extra.get("schema")==1 and extra.get("screenAt")==market["updatedAt"] and
                extra.get("incomeState") in ("statementPending","conflict") and not extra.get("issue") and
                len(extra.get("documents",{}))==2):
            continue  # Receipt-bound unresolved rows are not a transient fetch error.
        if (existing.get("schema")==1 and existing.get("usedForValuation") is False and existing.get("executionEnabled") is False
                and existing.get("state") in ("matched","comparisonConflict")):
            try:
                if compare(existing["documents"],row,c)==existing["differences"]:
                    if (existing["state"]=="matched" and extra.get("schema")==1 and extra.get("usedForValuation") is False
                            and extra.get("executionEnabled") is False and extra.get("screenAt")==market["updatedAt"]
                            and not extra.get("issue")):
                        continue
                    if (existing.get("noteReconciliation",{}).get("state")=="classificationSupported" and
                            existing.get("noteReconciliation",{}).get("screenAt")==market["updatedAt"]):
                        continue
            except (Gap,KeyError,TypeError):
                pass
        jobs.append((row,c))
    # An issuer with an unsupported statement must not occupy a slot forever.
    jobs.sort(key=lambda x:(x[0].get("screenRecheck",{}).get("screenAt",""),
                            x[0].get("screenRecheck",{}).get("attempts",0),
                            not x[0].get("quarterAttributionGap"),x[0]["code"]))
    deadline=time.monotonic()+105
    cache={}
    def bounded(url):
        if url in cache:
            return cache[url]
        if time.monotonic()>=deadline:
            raise TimeoutError()
        cache[url]=read(url)
        return cache[url]
    for row,c in jobs[:max(0,min(4,limit))]:
        if time.monotonic()>=deadline:
            break
        try:
            proof=review(row,c,bounded)
        except (TypeError,LookupError,ValueError,OSError):
            proof={"schema":1,"state":"statementPending","code":c["code"],"scope":c["scope"],
                   "periodEnd":row["periodEnd"],"issue":"receiptOrScopePending","documents":{},
                   "receipts":{"recent":c["recentReceipt"],"annual":c["annualReceipt"],
                               "prior":row["summary"]["cash"]["prior"]["receipt"]},
                   "usedForValuation":False,"executionEnabled":False}
        if proof["state"]=="comparisonConflict":
            import growth_attribution_notes as notes
            check=notes.review(proof,c["name"],bounded)
            proof["noteReconciliation"]=check | {"screenAt":market["updatedAt"]}
            print(json.dumps({"stage":"attributionFootnotes","code":c["code"],"state":check["state"],
                              "openItems":check.get("openItems"),"executionEnabled":False}),flush=True)
        if proof["state"] not in ("matched","comparisonConflict"):
            print("::warning::Review pending: original statement for "+c["code"],flush=True)
        from growth_screen_recheck import attach
        attach(row,c,proof,bounded,market["updatedAt"])
        print(json.dumps({"stage":"filingAttribution","code":c["code"],"state":proof["state"],
                          "issue":proof.get("issue"),"failedPeriod":proof.get("failedPeriod"),
                          "receipt":c["recentReceipt"],"executionEnabled":False}),flush=True)
