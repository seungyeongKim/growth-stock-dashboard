"""Interim EPS calculation proof; never a valuation input."""
import re
from growth_owner_source import won, require


def one(seq):
    hits=list(seq)
    require(len(hits)==1,"epsNotUnique")
    return hits[0]


def money(x):
    return won(re.sub(r"(주|원/주)$","",x))


def read_pair(tables,profit,printed,text):
    pair={}
    def add(k,i,t,unit,n,s):
        require(k not in pair and all(len(t[j]) in (3,5) for j in (n,s,-1)),"ambiguousEPS")
        value=money(t[n][2])*unit
        shares=money(t[s][2])
        eps=money(t[-1][2])
        require(0<shares<=2**53-1 and abs(value)<=2**53-1 and eps==printed[k+"Won"] and
                2*abs(value-eps*shares)<=shares+unit and
                (k!="basic" or 2*abs(value-profit)<=unit),"epsDoesNotTie")
        pair[k]=dict(table=i,shares=shares,numeratorWon=value,unitWon=unit)

    for i,rows,u in tables:
        t=rows
        if len(t)>1 and len(t[0])==1 and t[0][0].endswith(")"):
            u=t[0][0]
            t=t[1:]
        if len(t)<5 or not re.fullmatch(r"(기본|희석)주당(?:순)?이익(?:\(손실\))?",t[-1][0]):
            continue
        k="basic" if t[-1][0].startswith("기본") else "diluted"
        if (t[0]==["구분","당분기","전분기"] and t[1][1::2]==["누적","누적"] and len(t)==5 and
            all(re.fullmatch(r"3개월(?:\(검토받지않은재무제표\))?",c) for c in t[1][::2])):
            require(all(len(r)==5 for r in t[2:]) and re.fullmatch(
                r"(?:지배기업소유주귀속|지배기업주주에게귀속되는|지배주주에게귀속되는|보통주)(?:희석)?(?:당기|분기)순이익",t[2][0]) and
                re.fullmatch(r"가중평균(?:희석)?유통보통주식수(?:\(\*\))?",t[3][0]),"epsColumns")
            require(u.endswith(("(단위:원,주)","(단위:주,원)","(단위:원)","(단위:천원,주)")),"epsUnit")
            add(k,i,t,1000 if u.endswith("(단위:천원,주)") else 1,2,3)
        elif (k=="diluted" and len(t)==7 and t[0]==["구분","당분기"] and t[1]==["3개월","누적"]
              and t[3][0]=="조정:전환사채및신주인수권부사채의이자(세후)"):
            require(u.endswith("(단위:천원,주)") and all(len(r)==3 for r in t[2:]) and
                    t[4][0]=="보통주희석당기순이익" and t[5][0]=="가중평균유통보통주식수(희석)" and
                    won(t[2][2])+won(t[3][2])==won(t[4][2]) and won(t[3][2])>0 and
                    pair["basic"]["numeratorWon"]==won(t[2][2])*1000,"debtEPS")
            add(k,i,t,1000,4,5)
            pair[k]["afterTaxInterestWon"]=won(t[3][2])*1000
        elif u=="당분기(단위:원)" and t[1][-1]=="보통주" and t[2][-2:]==["3개월","누적"]:
            require(all(len(r) in (3,4) for r in t[3:]) and
                    t[3][0].startswith(t[-1][0][:2]+"주당이익계산에사용되는,지배기업") and
                    "귀속되는이익" in t[3][0],"epsBasis")
            if k=="basic":
                require(len(t)==6 and t[4][0].endswith("가중평균보통주식수"),"epsBasic")
                add(k,i,t,1,3,4)
                base=t
            else:
                require(len(t)==12 and "basic" in pair and t[4][1:]==base[3] and t[8][1:]==base[4] and
                        t[5][0]=="상환전환우선주이자비용" and t[6][0]=="파생상품평가이익" and
                        t[7][0].endswith("가중평균보통주식수") and t[9][0].endswith("주식선택권의희석효과") and
                        t[10][0].endswith("전환가능상품의희석효과"),"instrumentRows")
                a,b,x,y=[won(t[j][2]) for j in (5,6,9,10)]
                require(min(a,x,y)>=0 and b<0 and profit+a+b==won(t[3][2]) and
                        pair["basic"]["shares"]+x+y==won(t[7][2]),"epsBridge")
                add(k,i,t,1,3,7)
                pair[k].update(interestWon=a,derivativeAdjustmentWon=b,optionShares=x,convertibleShares=y)
    basic=pair["basic"]
    if "diluted" not in pair:
        absent=re.search(r"희석성잠재적보통주가없[어으].{0,5}희석주당이익은기본주당이익과동일합니다\.",text)
        anti="희석화증권의희석화효과가발생하지않음에따라희석주당이익은기본주당이익과동일합니다." in text
        require(printed["basicWon"]==printed["dilutedWon"] and (absent or anti),"missingDilutionNote")
        pair["diluted"]=basic|{"sameByNote":"noPotential" if absent else "noEffect"}
    elif pair["diluted"]["numeratorWon"]==basic["numeratorWon"]:
        i,t=one((i,t) for i,t,u in tables if len(t)==6 and t[0]==["(단위:주)"] and t[1]==["구분","당분기","전분기"]
                and t[2]==["3개월","누적"]*2 and [r[0] for r in t[3:]]==
                ["가중평균유통보통주식수","주식매수선택권의효과","가중평균희석유통보통주식수"])
        require(won(t[3][2])==basic["shares"] and won(t[4][2])>=0 and
                won(t[3][2])+won(t[4][2])==won(t[5][2])==pair["diluted"]["shares"],"epsShares")
        pair["diluted"].update(optionShares=won(t[4][2]),shareTable=i)
    require(pair["diluted"]["shares"]>=basic["shares"],"shareConflict")
    return pair
