"""Receipt-bound interim diagnostics. No inferred fair value, approvals or execution."""
import json
import re
from time import monotonic

import growth_owner_source as src
from growth_owner_source import require, won


YTD = ["3개월", "누적"] * 2
METRICS = (*src.TERMS, "pretaxWon", "ownerWon")


def single(seq):
    hits = list(seq)
    require(len(hits) == 1, "ambiguousProfitNote")
    return hits[0]


def normalize_title(name):
    # Used only by the receipt-bound diagnostic, not the pricing parser.
    # DART can mix ASCII and Unicode Roman glyphs in the same heading (XⅡ.).
    name = re.sub(r"^[IVXⅠ-Ⅻ]+\.", "", name)
    name = re.sub(r"^\([12]\)(?=지배기업소유주지분$|비지배지분$|(?:기본|희석)주당이익)", "", name)
    name = re.sub(r"\(주(?:석)?\d+(?:,\d+)*\)$", "", name)
    return {"매출":"매출액", "비지배기업소유지분":"비지배지분"}.get(src.label(name),name)


def equity_owner(body,end,net, target=None):
    """Do not infer parent earnings from total income or comprehensive income."""
    t=src.title_rows(body,end,"equity","CFS")
    require(t[1][:2]==["지배기업의소유주에게귀속되는지분","비지배지분"] and
            t[2][-1]=="지배기업의소유주에게귀속되는지분합계","equityShape")
    end=target or end
    a=single(i for i,r in enumerate(t) if r[0]==end[:4]+".01.01(기초자본)")
    z=single(i for i,r in enumerate(t) if r[0] in (end.replace("-",".")+tail
             for tail in ("(분기말자본)","(기말자본)","(반기말자본)")))
    require(a<z,"wrongOrder")
    r=single(r for r in t[a+1:z] if re.fullmatch(src.NET,src.label(r[0])))
    require(len(r)==len(t[a])==len(t[z])==len(t[2])+3,"equityAlignment")
    own,minor,total=map(won,r[-3:])
    require(own+minor==total==net,"attributionConflict")
    return own


def compare(income, earlier, periods, missing=None):
    for key in METRICS:
        for p, col in (("recent","current"),("prior","comparative"),("directPrior","comparative")):
            value = periods[p].get(key)
            if key=="ownerWon" and value is None and missing is not None:
                missing.append(p)
            else:
                require(type(value) is int and value==income[col][key],"incomePeriodConflict")
        require(type(income["current"][key]) is int and type(income["comparative"][key]) is int and
                earlier["current"][key]==income["comparative"][key],"priorFilingConflict")
        if key=="ownerWon" and earlier["quarter"].get(key) is None:
            # The equity statement proves cumulative income only, never a single quarter.
            continue
        require(type(income["quarter"][key]) is int and type(earlier["quarter"][key]) is int and
                earlier["quarter"][key]==income["priorQuarter"][key],"quarterConflict")
    return {k:{a:v[a] for a in METRICS if a in v} for k,v in income.items()}


def interim_tables(raw, end, scope, income_doc, note_doc):
    # Notes often start with incorporation dates. Use only a sibling of the dated
    # income statement in the same DART document and correction family.
    def key(doc):
        from urllib.parse import parse_qs, urlsplit
        parts=urlsplit(doc["link"])
        query=parse_qs(parts.query)
        return (parts.netloc, single(query["rcpNo"]), single(query["dcmNo"]), doc["versions"])
    require(key(income_doc)==key(note_doc) and income_doc["link"]!=note_doc["link"] and
            re.match(r"\d+\."+("연결" if scope=="CFS" else "")+"재무제표주석",src.clean(raw)[:100]),"noteDocumentConflict")
    rows=src.rows(raw)
    return [(i,t,"".join(rows[i-1][-1])) for i,t in enumerate(rows) if i and t and all(r for r in t)
            and rows[i-1] and rows[i-1][-1]]


def eps(tb):
    require(not any(r and r[0].startswith("중단영업") and len(r)==5 and r[2] not in ("","-","0") for r in tb),"discontinuedEPS")
    def series(kind):
        row = single(r for r in tb if len(r) == 5 and re.fullmatch(
            r"(?:계속영업)?" + kind + r"주당(?:순)?(?:이익|손익)(?:\(손실\))?\(단위:원\)", normalize_title(r[0])) and r[2] not in ("", "-"))
        return won(re.sub(r"\.0+$","",row[2]))
    base, diluted = series("기본"), series("희석")
    require(base >= diluted, "antidilution")
    return {"basicWon": base, "dilutedWon": diluted}


def note_eps(tables, profit, printed):
    """Recompute both denominators and numerators; a diluted EPS gap is not a share count."""
    result = {}
    for k, word in (("basic", "기본"), ("diluted", "희석")):
        i, t, units = single((i, t, u) for i, t, u in tables if len(t) >= 5 and
                         t[0][:2] == ["구분", "당분기"] and t[1] == YTD and
                         re.fullmatch(word + r"주당(?:순)?이익(?:\(\*\)|\(단위:원\))?", t[-1][0]))
        require(all(len(r) == 5 for r in t[2:]) and "순이익" in t[2][0], "epsShape")
        unit = 1000 if t[2][0].endswith("(단위:천원)") else 1
        require(unit==1 or all(r[0].endswith("(단위:천원)") for r in t[2:t.index(t[-1])] if "순이익" in r[0]),"epsScale")
        require(unit == 1000 or "(단위:원,주)" in units, "epsUnit")
        row = single(r for r in t if r and "가중평균유통보통주식수" in r[0] and
                     (k == "basic" or "조정후" in r[0] or "희석" in r[0]))
        numerator = t[2] if k == "basic" else single(r for r in t[3:-1] if "희석" in r[0] and "순이익" in r[0])
        if k=="diluted":
            require(row in t[t.index(numerator)+1:-1], "epsOrder")
            require(all(r[0] in ("조정:","조정내역:") or r[0].endswith("(단위:천원)") for r in t[3:t.index(numerator)]) and
                    sum(0 if r[2]=="-" else won(r[2]) for r in t[2:t.index(numerator)] if not r[0].endswith(":"))==won(numerator[2]),"epsBridge")
        den, amount = won(row[2]), won(numerator[2]) * unit
        require(den > 0 and abs(won(t[2][2])*unit-profit)*2 <= unit and
                won(t[-1][2]) == printed[k+"Won"] and abs(amount-printed[k+"Won"]*den)*2 <= den+unit,
                "epsMismatch")
        result[k] = dict(table=i, shares=den, numeratorWon=amount)
        if k == "diluted" and unit == 1000 and any("파생상품평가이익" in r[0] for r in t):
            interest=single(r for r in t if r[0]=="이자비용(단위:천원)")
            derivative=single(r for r in t if r[0]=="파생상품평가이익(단위:천원)")
            require(won(interest[2])>=0 and won(derivative[2])<0 and
                    won(t[2][2])+won(interest[2])+won(derivative[2])==won(numerator[2]),"epsAdjustments")
            base = single(r for r in t if r[0]=="가중평균유통보통주식수")
            additions = [single(r for r in t if r[0]==bond) for bond in ("전환사채","신주인수권부사채")]
            require(won(base[2])==result["basic"]["shares"] and
                    sum(won(r[2]) for r in additions)==den-won(base[2]) and
                    all(won(r[2])>=0 for r in additions),"epsDenominator")
            result[k].update(interestWon=won(interest[2])*unit,derivativeAdjustmentWon=won(derivative[2])*unit)
    require(result["diluted"]["shares"] >= result["basic"]["shares"], "shareConflict")
    return result



def option_balance(tables, end):
    _, grant, _ = single(x for x in tables if x[1][0] == [
        "구분", "부여일", "행사가능기간", "총부여수량(주)", "행사가격(원)", "부여방법"])
    i, tb, _ = single(x for x in tables if x[1][0] == ["구분", "수량", "가중평균행사가격"])
    require(len(grant) == 2 and grant[1][-1] == "신주교부" and
            [r[0] for r in tb] == ["구분", "기초", "부여", "소멸", "행사", "기말", "기말현재행사가능분"],
            "optionShape")
    def count(row):
        return 0 if row[1] == "-" else won(row[1])
    left = count(tb[5])
    require(sum(map(count, tb[1:5])) == left == won(grant[1][3]) > 0 and
            won(grant[1][4]) == won(tb[5][2]) > 0 and 0 <= count(tb[6]) <= left, "optionRoll")
    first,last = map(src.date.fromisoformat, grant[1][2].split("~"))
    require(first < last and (count(tb[6]) > 0 or first > src.date.fromisoformat(end)), "optionDates")
    return {"table": i, "unexercised": left, "firstDate": first.isoformat(), "exercisable": count(tb[6]), "strikeWon": won(tb[5][2])}


GAIN_LABELS = ("염가매수차익","파생상품평가이익", "파생상품자산평가이익")


def gains(tb, tables):
    """Check named pre-tax gains only in an income section which adds to the statement."""
    found = {}
    for i, t, units in tables:
        if len(t) < 5 or t[0][:2] != ["구분", "당분기"] or t[1] != YTD:
            continue
        header = t[2][0].rstrip(":")
        grouped=header=="이자수익" and units.endswith("금융수익의내역은다음과같습니다.(단위:천원)")
        start=2 if grouped else 3
        if grouped:
            header="금융수익"
        if not any(r and r[0] in GAIN_LABELS and len(r)==5 and r[2] not in ("-", "0") for r in t):
            continue
        if header not in ("금융수익", "기타영업외이익", "기타수익"):
            continue
        unit = next((v for u,v in src.UNITS.items() if units.endswith(u)), None)
        if not unit:
            continue
        total = next((j for j,r in enumerate(t) if r[0] == "합계"), None)
        if not total or not all(len(r)==5 for r in t[start:total+1]):
            continue
        statement = single(r for r in tb if r[0] == header and len(r)==5)
        for col in (1,2,3,4):
            subtotal = won(t[total][col])
            require(sum(0 if r[col]=="-" else won(r[col]) for r in t[start:total]) == subtotal and
                    2*abs(subtotal*unit-won(statement[col])) <= (2*(total-start)*unit if grouped and unit>1 else unit), "gainSubtotal")
        for r in t[start:total]:
            if r[0] in GAIN_LABELS and r[2] not in ("-", "0"):
                require(r[0] not in found and won(r[2]) > 0, "duplicateGain")
                found[r[0]] = dict(table=i, amountWon=won(r[2])*unit, unitWon=unit)
                if grouped:
                    require(abs(won(t[total][2])*unit-won(statement[2]))*2 <= unit,"gainYtd")
                    found[r[0]]["priorWon"] = (0 if r[4]=="-" else won(r[4])*unit)
    return found

def award_lots(tables,name,raw):
    # Row extraction drops colspan. Restore only the header spans from the same
    # source table, never add subsidiary options to the listed issuer.
    i,t,_=single((i,t,u) for i,t,u in tables if len(t)==10 and t[1]==["","보고부문"] and
                 t[0]==["","부문"] and t[3]==["","주식기준보상약정의유형"] and
                 t[6][0]=="주식기준보상약정중존속하는주식선택권의수량" and
                 t[8][0]=="행사가격,부여한주식선택권")
    require(len(t[2])>2 and t[2][1].removesuffix("주식회사")==src.clean(name) and
            len(t[6])>len(t[2]) and all(len(r)==len(t[6]) for r in t[4:]) and
            all(won(x)>0 for x in t[6][1:]),"groupOptions")
    html=re.findall(r"(?is)<table\b.*?</table>",raw)[i]
    header=re.findall(r"(?is)<tr\b[^>]*>(.*?)</tr>",html)[2]
    cells=re.findall(r"(?is)<th\b([^>]*)>(.*?)</th>",header)
    require([src.clean(v) for _,v in cells]==t[2] and "rowspan" not in html.lower(),"awardHeaders")
    def span(attrs):
        if "colspan" not in attrs.lower():
            return 1
        require(attrs.lower().count("colspan")==1,"doubleSpan")
        return int(single(re.findall(r"""(?i)\bcolspan\s*=\s*['"]([1-9]\d?)['"]""",attrs)))
    spans=[span(attrs) for attrs,v in cells]
    require(spans[0]==1 and sum(spans)==len(t[6]) and
            len({x.removesuffix("주식회사") for x in t[2][1:]})==len(t[2])-1 and
            all("colspan" not in r.lower() for r in re.findall(r"(?is)<tbody\b.*?</tbody>",html)) and
            len(re.findall(r"(?is)<tbody\b",html))==1,"ambiguousGrantColumns")
    count=sum(won(v) for v in t[6][1:1+spans[1]])
    require(0<count<=src.MAX_WON,"optionCount")
    return {"table":i,"companyCount":len(t[2])-1,"lots":len(t[6])-1,
            "parentAwards":spans[1],"parentOptions":count}


def income_events(tb,older,tables,amounts,prior_unit):
    out={}
    caption="관계기업투자처분이익"
    if any(r[0]==caption for r in tb):
        r=single(r for r in tb if r[0]==caption)
        v=single(r for r in older if normalize_title(src.label(r[0]))==caption)
        require(prior_unit=="(단위:원)" and
                len(r)==len(v)==5 and won(r[4])==won(v[2]),"priorDisposal")
        out["saleWon"]=won(r[2])
        out["previousSaleWon"]=won(r[4])
    # Finance income is not itself an EPS adjustment. Match the named component
    # with the bridge in a separate table before displaying either as a pair.
    if any(t and t[0]==["","","장부금액"] and any(r[0]=="파생상품평가이익(금융수익)" for r in t)
           for _,t,u in tables):
        i,t,u=single((i,t,u) for i,t,u in tables if t[0]==["","","장부금액"] and u=="당분기(단위:원)" and
                     t[2][-2:]==["3개월","누적"] and any(r[0]=="파생상품평가이익(금융수익)"for r in t))
        value=won(single(r[-1] for r in t if r[0]=="파생상품평가이익(금융수익)"))
        total=won(single(r[-1] for r in t if len(r)==3 and r[0]=="금융수익"))
        require(t[3][0]=="금융수익" and t[4][1]=="이자수익(금융수익)" and
                [r[0] for r in t[5:7]]==["당기손익인식금융자산평가이익(금융수익)","파생상품평가이익(금융수익)"] and
                not t[7][0].endswith("(금융수익)") and all(
                    sum(won(r[j]) for r in t[4:7])==won(t[3][j]) for j in (-1,-2)),"financeComponents")
        require(total==won(single(r[2] for r in tb if r[0]=="금융수익" and len(r)==5))>=value>0,"derivativeConflict")
        out.update(derivativeWon=value,table=i)
    return out


def debt_events(tables, text):
    proof={}
    # Maturity alone is not settlement. Bind a completed post-close payment to the
    # same series and principal, without assuming warrants were also extinguished.
    event=re.findall(r"보고기간종료일이후인(\d{4})년(\d+)월(\d+)일제(\d+)회사모전환사채의만기도래에따라미상환사채원금([\d,]+)백만원을전액상환하였습니다\.",text)
    if len(event)==1:
        y,m,d,num,amount=event[0]
        amt=won(amount)*1000000
        i,t,u=single(x for x in tables if x[1][0]==["명칭","당분기말","전기말"] and
                     len(x[1])==2 and x[1][1][0]=="제"+num+"회사모전환사채")
        require(u.endswith("(단위:천원)") and amt==won(t[1][1])*1000>0,"cbConflict")
        proof["settled"]={"table":i,"series":int(num),"principalWon":amt,
                          "date":src.date(int(y),int(m),int(d)).isoformat()}
    for i,t,u in tables:
        if t[0]==["명칭","당분기말","전기말"] and u.endswith("(단위:천원)") and any(r[0]=="신주인수권조정" for r in t):
            nominal=single(r for r in t if r[0]=="신주인수권부사채")
            require("bw" not in proof and won(nominal[1])>0,"ambiguousBW")
            proof["bw"]={"table":i,"faceWon":won(nominal[1])*1000}
        if t[0][:3]==["구분","발행일","만기일"] and t[0][-2:]==["당기말","전기말"] and u.endswith("(단위:원)"):
            for r in t:
                if re.fullmatch("제[0-9]+회[가-힣]*전환사채",r[0]) and r[-2] not in ("-","0"):
                    require("cb" not in proof and won(r[-2])>0,"ambiguousCB")
                    proof["cb"]={"table":i,"faceWon":won(r[-2]),"issuedOn":src.date.fromisoformat(r[1]).isoformat()}
    if "bw" in proof:
        terms=single(t for _,t,_ in tables if t[0]==["구분","발행조건"] and
                     t[1][0]=="신주인수권부사채명" and "신주인수권부사채" in t[1][1])
        price=single(r[1] for r in terms if r[0]=="행사가격")
        require(re.fullmatch(r"[0-9,]+원/주",price),"bwTerms")
        proof["bw"]["strikeWon"]=won(price[:-3])
    if "cb" in proof:
        terms=single(t for _,t,_ in tables if t[0]==["구분","주요내용"] and
                     t[1][0]=="종류" and "전환사채" in t[1][1])
        require(single(r[1] for r in terms if r[0]=="사채발행일")==proof["cb"]["issuedOn"] and
                won(single(r[1] for r in terms if r[0]=="사채발행총액"))==proof["cb"]["faceWon"],"cbTerms")
        price=single(r[1] for r in terms if r[0]=="전환가격")
        require(re.fullmatch(r"[0-9,]+원",price),"cbPrice")
        proof["cb"]["strikeWon"]=won(price[:-1])
        window=single(r[1] for r in terms if r[0]=="전환권행사기간")
        start,finish=window.split("~")
        def parse(dt):
            match=re.fullmatch(r"(\d{4})년(\d+)월(\d+)일",dt)
            require(match,"cbWindow")
            return src.date(*map(int,match.groups()))
        require(parse(start)<parse(finish),"exerciseWindow")
        proof["cb"]["firstDate"]=parse(start).isoformat()
    return proof


def cumulative_eps(tables,profit,printed,comparison,comparative_eps):
    """Bind a compact two-column EPS note to *both* cumulative earnings columns."""
    checked=[]
    for period,net,basic in (("당분기",profit,printed["basicWon"]),("전분기",comparison,comparative_eps)):
        i,t,_=single((i,t,u) for i,t,u in tables if len(t)==5 and t[0]==["","보통주"] and
                     u.endswith(period+"(단위:원)") and [r[0] for r in t[1:]]==[
                     "지배기업소유주지분","기본주당이익계산에사용되는가중평균보통주식수","기본주당순손익","희석주당이익"])
        j,m,_=single((j,m,u) for j,m,u in tables if len(m)==4 and m[0]==["","보통주"] and
                     u==period and [r[0] for r in m[1:]]==["발행주식수","자기주식수",t[2][0]])
        require(all(len(r)==2 for r in t+m) and i>j and
                won(m[1][1])>0 and won(m[2][1])<=0 and
                won(m[1][1])+won(m[2][1])==won(m[3][1])==won(t[2][1])>0,"epsShareTie")
        qty=won(t[2][1])
        require(won(t[1][1])==net and won(t[3][1])==basic==won(t[4][1]) and
                abs(net-basic*qty)*2<=qty,"epsProfitTie")
        checked.append(dict(table=i,shareTable=j,numeratorWon=net,shares=qty,unitWon=1,
                            issued=won(m[1][1]),treasury=-won(m[2][1]),printedWon=basic))
    require(checked[0]["table"]!=checked[1]["table"] and printed["basicWon"]==printed["dilutedWon"],"epsSplit")
    # The note prints both values but provides one denominator only.
    return {"current":checked[0],"comparative":checked[1],"dilutedDenominatorVerified":False}


def check_direct_quarter(recent, prior):
    """Quarantine one disputed comparative-quarter attribution, never the YTD or the original."""
    a,b=recent["comparative"],prior["current"]
    require(all(type(v.get(k)) is int for v in (a,b) for k in (*METRICS,"totalWon","minorityWon")),"missingPriorYtd")
    for v in (a,b):
        require(type(v.get("ownerWon")) is int and type(v.get("minorityWon")) is int and
                v["ownerWon"]+v["minorityWon"]==v["totalWon"],"priorYtdAllocation")
    require(all(a[k]==b[k] for k in (*METRICS,"totalWon","minorityWon")),"priorFilingConflict")
    other,original=recent["priorQuarter"],prior["quarter"]
    for x in (other,original):
        require(all(type(x.get(k)) is int for k in ("ownerWon","minorityWon","totalWon")),"missingQuarterAttribution")
    require(all(other[k]==original[k] for k in (*src.TERMS,"pretaxWon","totalWon")) and
            other["ownerWon"]+other["minorityWon"]==other["totalWon"],"priorQuarterConflict")
    difference=original["ownerWon"]+original["minorityWon"]-original["totalWon"]
    require(difference and original["ownerWon"]!=other["ownerWon"],"notAnIsolatedQuarter")
    return {"basis":"priorQuarterOnly","priorReported":{k:original[k] for k in ("ownerWon","minorityWon","totalWon")},
            "currentComparative":{k:other[k] for k in ("ownerWon","minorityWon","totalWon")},
            "differenceWon":difference,"resolved":False,"usedForValuation":False}


def share_rollforward(tables,text):
    """Period-end issuance, not a time-weighted EPS denominator."""
    i,t,_=single((i,t,u) for i,t,u in tables if len(t)==7 and t[0]==["구분","당분기","전분기"] and
                 t[1]==["발행주식수(주)","자본금","자본잉여금"]*2 and [r[0] for r in t[2:]]==
                 ["분기초","무상증자","전환사채의전환","주식선택권행사","분기말"])
    j,cap,u=single((j,c,u) for j,c,u in tables if len(c)==5 and c[0]==["구분","당분기말","전기말"] and
                   c[2][0] in ("발행주식수","발행주식수(주1)") and c[3][0]=="주당금액" and c[4][0]=="보통주자본금")
    require(u.endswith("(단위:원)") and all(len(r)==7 for r in t[2:]) and
            all(len(r)==3 for r in cap),"issuanceUnit")
    start,bonus,converted,options,end=[won(r[1]) for r in t[2:]]
    require(min(start,bonus,converted,options)>0 and start+bonus+converted+options==end,"issuanceConflict")
    par=won(cap[3][1])
    require(par==won(cap[3][2])>0 and all(q==won(cap[2][k].removesuffix("주")) and
            q*par==won(cap[4][k]) for k,q in ((1,end),(2,start))) and
            all(won(r[1])*par==won(r[2]) for r in t[2:]),"shareCapitalConflict")
    proof={"table":i,"capitalTable":j,"opening":start,"bonus":bonus,"converted":converted,"options":options,
           "closing":end,"parWon":par}
    paid=re.findall(r"당분기중전환권이전액행사되어보통주([\d,]+)주가발행되었습니다\.이에따라당분기말현재해당전환사채의미상환잔액은없습니다\.",text)
    if paid:
        require(won(single(paid))==converted,"conversionCount")
        proof["issueFullyConverted"]=True
    return proof


def collect(row,company,asof,read,extras=None):
    f=company["accountingFacts"]
    end,scope,refs=f["periodEnd"],f["scope"],f["receipts"]
    require(src.date.fromisoformat(asof)>=src.date.fromisoformat(end) and
            all(type(v) is str and re.fullmatch(r"[0-9]{14}",v) for v in refs.values()),"invalidDate")
    require(scope in ("OFS","CFS") and end[5:] in ("06-30","09-30") and
            f["observedOn"]==asof and end<asof and refs["recent"]>refs["prior"] and
            row["periodEnd"]==end and row["recentReceipt"]==refs["recent"] and row["scope"]==scope and
            row["usedForValuation"] is False and f["usedForValuation"] is False,"wrongProfitBasis")
    day=str(int(end[:4])-1)+end[4:]
    docs={}
    parsed={}
    issue=None
    separate=[]
    plain=("연결" if scope=="CFS" else "")+"손익계산서"
    for k,dt in (("recent",end),("prior",day)):
        receipt=refs[k]
        require(src.public(receipt) in company["sources"] and receipt[:8]<=asof.replace("-","") and
                receipt[:8]>=dt.replace("-",""),"profitSource")
        section=src.bound_sections(read,receipt,company["name"],dt,scope)
        body,docs[k]=section("reviewIncome")
        if src.rows(body)[0][0]==[plain]:
            separate.append(k)
        if k=="prior":
            prior_body=body
        try:
            parsed[k]=src.parse_income(body,dt,scope=scope,review_labels=normalize_title)
        except src.Gap as error:
            if k!="prior" or scope!="CFS" or str(error)!="attributionMismatch":
                raise
            # Historical parsing is permitted only for extracting the conflicting cells.
            # Verify the prior YTD against two statements; drop both disputed owner cells.
            parsed[k]=src.parse_income(body,dt,historical=True,scope=scope,review_labels=normalize_title)
            issue=check_direct_quarter(parsed["recent"],parsed["prior"])
            for value in (parsed["prior"]["quarter"],parsed["recent"]["priorQuarter"]):
                value.pop("ownerWon")
                value.pop("minorityWon")
            equity,docs["recentEquity"]=src.bound_sections(read,refs["recent"],company["name"],end,scope)("equity")
            for col,target in (("current",end),("comparative",day)):
                vals=parsed["recent"][col]
                require(equity_owner(equity,end,vals["totalWon"],target)==vals["ownerWon"],"ytdCheckConflict")
        require(src.rows(body)[0][-1]==["(단위:원)"],"profitUnit")
        if scope=="CFS" and "ownerWon" not in parsed[k]["current"]:
            equity,docs[k+"Equity"]=section("equity")
            parsed[k]["current"]["ownerWon"]=equity_owner(equity,dt,parsed[k]["current"]["totalWon"])
        if k=="recent":
            table=src.title_rows(body,dt,"income",scope)

            raw,docs["notes"]=section("notes")
    missing=[]
    if "ownerWon" not in parsed["recent"]["comparative"]:
        equity,docs["recentEquity"]=src.bound_sections(read,refs["recent"],company["name"],end,scope)("equity")
        # Select the prior fiscal block using the date, not row order.
        parsed["recent"]["comparative"]["ownerWon"]=equity_owner(
            equity,end,parsed["recent"]["comparative"]["totalWon"],day)
    amounts=compare(parsed["recent"],parsed["prior"],f["periods"],missing)
    notes_unit=src.rows(prior_body)[0][-1][0]
    tables=interim_tables(raw,end,scope,docs["recent"],docs["notes"])
    text=src.clean(raw)
    result={"asOf":asof,"code":row["code"],"scope":scope,"periodEnd":end,
            "receipts":refs,"documents":docs,"amounts":amounts,
            "usedForValuation":False,"executionEnabled":False}
    if separate:
        result["incomeStatementPeriods"]=separate
    if issue:
        result["priorQuarterHold"]=issue
    if missing:
        result["statementOwnerOnly"]=missing
    if scope=="CFS" and re.search(r"(?:당기중|당분기중)[^;]{0,180}종속기업으로편입하였습니다\.",text):
        result["scopeAddition"]=True
    def check(key,fn):
        try:
            value=fn()
            if value:
                result[key]=value
        except (ValueError,LookupError,TypeError):
            pass
    check("eps",lambda:eps(table))
    # A duplicated continuing-EPS label requires two independently recomputed note tables.
    if "eps" not in result:
        def continuing_pair():
            rows=[r for r in table if len(r)==5 and r[2] and "주당" in r[0]]
            require(len(rows)==2 and rows[0][0]==rows[1][0] and
                    rows[0][0].startswith("계속영업기본주당이익") and
                    rows[0][0].endswith("(단위:원)") and
                    [r[0] for r in table if len(r)==5 and r[2]=="" and
                     re.fullmatch(r"(기본|희석)주당이익.*",r[0])]==
                    ["기본주당이익(손실)(단위:원)","희석주당이익(손실)(단위:원)"],"unclearEPS")
            pair={"basicWon":won(rows[0][2]),"dilutedWon":won(rows[1][2])}
            require(pair["basicWon"]>=pair["dilutedWon"],"antiDilutive")
            note_eps(tables,amounts["current"]["ownerWon"],pair)
            return pair | {"duplicateCaption":True}
        check("eps",continuing_pair)
    if "eps" in result:
        check("weights",lambda:note_eps(tables,amounts["current"]["ownerWon"],result["eps"]))
        if "weights" not in result:
            from growth_eps_recheck import read_pair
            check("weights",lambda:read_pair(tables,amounts["current"]["ownerWon"],result["eps"],text))
    if "recent" in separate and "eps" in result and "weights" not in result:
        def compact_note():
            r=single(r for r in table if len(r)==5 and r[0].startswith("기본주당") and r[4])
            require(re.fullmatch(r"기본주당(?:순)?이익(?:\(손실\))?\(단위:원\)",r[0]) ,"compactEPSBasis")
            return cumulative_eps(tables,amounts["current"]["ownerWon"],result["eps"],
                                  amounts["comparative"]["ownerWon"],won(r[4]))
        check("cumulativeEPS",compact_note)
    check("shareRoll",lambda:share_rollforward(tables,text))
    check("options",lambda:option_balance(tables,end))
    check("gains",lambda:gains(table,tables))
    check("debt",lambda:debt_events(tables,text))
    check("incomeEvents",lambda:income_events(table,src.title_rows(
        prior_body,day,"income",scope),tables,amounts,notes_unit))
    weight=result.get("weights",{}).get("diluted",{})
    if "derivativeAdjustmentWon" in weight:
        # Disclosure formats differ: one reconciles to the finance income
        # components, the other to the four-column finance note.
        gain=(result.get("incomeEvents",{}).get("derivativeWon")
              if weight.get("unitWon")==1 else
              result.get("gains",{}).get("파생상품평가이익",{}).get("amountWon"))
        if not gain or gain < -weight["derivativeAdjustmentWon"]:
            result.pop("weights")
    if "eps" in result and "weights" not in result:
        check("awardLots",lambda:award_lots(tables,company["name"],raw))
    if "weights" not in result:
        result["epsBasis"]="statementOnly" if "eps" in result else "unavailable"
    if result.get("cumulativeEPS"):
        result["epsBasis"]="basicRecomputed"
    if issue:
        result["reviewScope"]="cumulativeOnly"
    if end.endswith("-09-30") and scope=="CFS" and (issue or result.get("cumulativeEPS")):
        # Attempt each source independently. Never transfer annual inputs to an interim period.
        import growth_interim_bridge as bridge
        for label,load in (("interimTie",lambda:bridge.crosscheck(company,f,result,read,tables,parsed)),
                           ("annualTie",lambda:bridge.annual_check(company,f,result,read))):
            try:
                result[label]=load()
            except (LookupError,TypeError,ValueError,OSError,AttributeError) as exc:
                reason=str(exc) if isinstance(exc,src.Gap) else type(exc).__name__
                result.setdefault("unverified",{})[label]=reason if re.fullmatch("[a-zA-Z]+",reason) else "unconfirmed"
    if end.endswith("-09-30") and result.get("eps") and not any(
            result.get(key) for key in ("weights","cumulativeEPS","priorQuarterHold")):
        args=(company,f,result,read,tables,text)
        if extras is None:
            check_additional_eps(*args)
        else:
            extras.append(args)
    if len(docs["prior"]["versions"])>1:
        result["revisedPrior"]=True
    debt=result.get("debt",{})
    if "settled" in debt and not end<debt["settled"]["date"]<=src.date.fromisoformat(
            refs["recent"][:4]+"-"+refs["recent"][4:6]+"-"+refs["recent"][6:8]).isoformat():
        debt.pop("settled")
    return result


def check_additional_eps(company,f,result,read,tables,text):
    import growth_eps_evidence
    try:
        result["epsTie"]=growth_eps_evidence.reconcile(company,f,result,read,tables,text)
        tie=result["epsTie"]
        if tie["status"]=="matched" and tie.get("half"):
            result.pop("epsBasis",None)
        else:
            result["epsBasis"]=tie["status"] if not tie.get("halfMissing") else "halfPending"
    except (LookupError,TypeError,ValueError,OSError,AttributeError) as exc:
        result.setdefault("unverified",{})["epsTie"]=str(exc) if isinstance(exc,src.Gap) else type(exc).__name__


def refresh(book,feed,read=src.read_url,seconds=64):
    import growth_accounting_review as accounting
    until=monotonic()+seconds
    stats={"checked":0,"missing":0,"timedOut":0}
    partial=0
    cache={}
    def limited(url):
        if url not in cache:
            require(monotonic()<until,"profitBudget")
            cache[url]=read(url)
        return cache[url]
    def rank(code):
        f=companies[code].get("accountingFacts") or {}
        ref=(f.get("receipts") or {}).get("recent")
        r=book["records"].get(accounting.identity(code,f.get("scope"),ref),{})
        return (not bool(r.get("dailyCashFollowup")),code)
    companies=feed.get("companies",{})
    extras=[]
    reports=[]
    for code in sorted(companies,key=rank):
        company=companies[code]
        if not company.get("accountingFacts"):
            continue
        try:
            f=company["accountingFacts"]
            row=book["records"][accounting.identity(code,f["scope"],f["receipts"]["recent"])]
            row.pop("profitNoteCheck",None)
            if not {"autoEarningsUnresolved","autoDilutionUnresolved"}.intersection(company["reasonCodes"]):
                continue
            require(row["code"]==code,"issuerMismatch")
            report=collect(row,company,feed["asOf"],limited,extras)
            row["profitNoteCheck"]=report
            reports.append((code,f,report))
            stats["checked"]+=1
        except (ValueError,LookupError,TypeError,OSError,AttributeError) as err:
            stats["missing"]+=1
            reason=str(err) if isinstance(err,src.Gap) and re.fullmatch(r"[a-zA-Z]+",str(err)) else type(err).__name__
            print(json.dumps({"stage":"profitNoteEvidence","code":code,"status":"missing","reason":reason,
                              "executionEnabled":False}),flush=True)
            if monotonic()>=until:
                stats["timedOut"]+=1
            continue
    # Optional comparisons share the time limit and must not starve primary filings.
    for args in extras:
        check_additional_eps(*args)
    for code,f,report in reports:
        tie=report.get("epsTie",{})
        if tie or "annualTie" in report or "interimTie" in report or "unverified" in report:
            print(json.dumps({"stage":"dilutionNoteTie","code":code,"receipt":f["receipts"]["recent"],
                  "annualRecomputed":"annualTie" in report or bool(tie.get("annual")),
                  "interimRecomputed":"weights" in report or (tie.get("status")=="matched" and "half" in tie),
                  "epsComparison":tie.get("status"),"halfMissing":bool(tie.get("halfMissing")),
                  "ownerBridge":"bridge" in report.get("interimTie",{}),
                  "awardBridge":"awards" in report.get("interimTie",{}),
                  "missingEvidence":report.get("unverified",{}),"executionEnabled":False}),flush=True)
        if report.get("priorQuarterHold") or report.get("statementOwnerOnly") or report.get("epsBasis"):
            partial+=1
            print(json.dumps({"stage":"profitNoteEvidence","code":code,"receipt":f["receipts"]["recent"],
                  "status":"partial","epsBasis":report.get("epsBasis","recomputed"),
                  "priorQuarterHold":bool(report.get("priorQuarterHold")),
                  "statementOwnerOnly":report.get("statementOwnerOnly",[]),"executionEnabled":False}),flush=True)
    stats["partial"]=partial
    return stats
