"""Synthetic DART variants; no network, no issuer exceptions."""
from copy import deepcopy
import unittest

import growth_owner_source as src
import growth_profit_notes as p


class IncomePeriods(unittest.TestCase):
    def test_two_income_sections_require_unique_filing_and_document(self):
        ref="20261116000001"
        def section(index,title,doc="321"):
            fields=dict(text=title,rcpNo=ref,dcmNo=doc,eleId=str(index),offset=str(index*30),
                        length="21",dtd="dart4.xsd")
            return "var node%d = {};"%index+"".join(
                'node%d[\'%s\'] = "%s";'%(index,key,value) for key,value in fields.items())
        net=section(2,"2-2.연결손익계산서")
        comp=section(3,"2-3.연결포괄손익계산서")
        # The original parser remains conservative everywhere else.
        with self.assertRaises(ValueError):
            src.node(net+comp,ref,"income")
        self.assertEqual(src.node(comp+net,ref,"reviewIncome"),src.node(net,ref,"income"))
        for conflict in (net+net,comp+comp,net+net+comp,net+section(3,"2-3.연결포괄손익계산서","322"),
                         net+comp.replace(ref,"20261116000002"),net+section(2,"2-3.연결포괄손익계산서")):
            with self.assertRaises(ValueError):
                src.node(conflict,ref,"reviewIncome")

    def test_only_a_conflicted_prior_quarter_is_quarantined(self):
        base={k:50 for k in p.METRICS}|dict(ownerWon=97,minorityWon=3,totalWon=100)
        x={"comparative":dict(base),"priorQuarter":dict(base)}
        y={"current":dict(base),"quarter":base|{"ownerWon":120}}
        hold=p.check_direct_quarter(x,y)
        self.assertEqual(hold["differenceWon"],23)
        self.assertFalse(hold["resolved"])
        self.assertFalse(hold["usedForValuation"])
        for section,key in (("current","ownerWon"),("current","minorityWon"),("current","salesWon"),
                            ("quarter","totalWon"),("quarter","operatingWon")):
            bad=deepcopy(y)
            bad[section][key]+=1
            with self.assertRaises(ValueError):
                p.check_direct_quarter(x,bad)
        for q in (base,base|{"ownerWon":90,"minorityWon":10},base|{"ownerWon":100,"minorityWon":None}):
            with self.assertRaises(ValueError):
                p.check_direct_quarter(x,y|{"quarter":q})

    def test_no_current_to_prior_or_dilution_shortcut(self):
        def rows(i,label,earn,qty,basic):
            name="기본주당이익계산에사용되는가중평균보통주식수"
            return [(i,[["","보통주"],["발행주식수","110"],["자기주식수",str(qty-110)],[name,str(qty)]],label),
                    (i+1,[["","보통주"],["지배기업소유주지분",str(earn)],[name,str(qty)],
                          ["기본주당순손익",str(basic)],["희석주당이익",str(basic)]],label+"(단위:원)")]
        tables=rows(3,"당분기",1010,100,10)+rows(9,"전분기",800,100,8)
        def check(t,eps=10):
            return p.cumulative_eps(t,1010,dict(basicWon=10,dilutedWon=eps),800,8)
        self.assertFalse(check(tables)["dilutedDenominatorVerified"])
        with self.assertRaises(ValueError):
            check(tables,9)
        for i,r,val in ((0,2,"(9)"),(1,1,"1011"),(1,2,"101"),(3,4,"12")):
            other=deepcopy(tables)
            other[i][1][r][1]=val
            with self.assertRaises(ValueError):
                check(other)
        with self.assertRaises(ValueError):
            check(tables+tables[:1])

    def test_share_change_is_neither_a_weighted_denominator_nor_an_unexpired_bond(self):
        t=[["구분","당분기","전분기"],["발행주식수(주)","자본금","자본잉여금"]*2]
        for title,n in zip(("분기초","무상증자","전환사채의전환","주식선택권행사","분기말"),(40,60,5,3,108)):
            t.append([title,str(n),str(n*500),"0","-","-","-"])
        cap=[["구분","당분기말","전기말"],["수권주식수","200주","200주"],["발행주식수","108주","40주"],
             ["주당금액","500","500"],["보통주자본금","54000","20000"]]
        def verify():
            return p.share_rollforward([(1,t,"(단위:원)"),(5,cap,"(단위:원)")],"")
        result=verify()
        self.assertEqual(result["closing"],108)
        self.assertNotIn("issueFullyConverted",result)
        self.assertNotIn("weights",result)
        for r,i in ((cap[4],1),(t[4],1),(t[6],2),(cap[2],2)):
            old=r[i]
            r[i]="1"
            with self.assertRaises(ValueError):
                verify()
            r[i]=old
