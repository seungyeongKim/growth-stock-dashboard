"""Synthetic/saved-report checks, with no network dependencies."""
from copy import deepcopy
from unittest import TestCase
import growth_profit_notes as p
from growth_eps_recheck import read_pair


class FilingTests(TestCase):
    def test_owner_supplement_is_not_a_period_override(self):
        unit={m:110 for m in p.METRICS}
        reports={k:dict(unit) for k in ("current","comparative","quarter","priorQuarter")}
        earlier=deepcopy(reports)
        stored={k:dict(unit) for k in ("recent","prior","directPrior")}
        del stored["directPrior"]["ownerWon"]
        missing=[]
        self.assertEqual(p.compare(reports,earlier,stored,missing)["current"]["ownerWon"],110)
        self.assertEqual(missing,["directPrior"])
        self.assertNotIn("ownerWon",stored["directPrior"])
        for value in (0,11,False):
            stored["directPrior"]["ownerWon"]=value
            with self.assertRaises(ValueError):
                p.compare(reports,earlier,stored,[])
        stored["directPrior"].pop("ownerWon")
        earlier["current"]["ownerWon"]+=1
        with self.assertRaises(ValueError):
            p.compare(reports,earlier,stored,[])

    def test_thousands_interest_and_gain_units_do_not_mix(self):
        basic=[["구분","당분기","전분기"],["3개월","누적"]*2,
               ["지배기업주주에게귀속되는당기순이익","11","100","7","20"],
               ["가중평균유통보통주식수(*)","200","200","200","200"],["기본주당순이익","55","500","35","100"]]
        diluted=[["구분","당분기"],["3개월","누적"],["당기순이익","11","100"],
                 ["조정:전환사채및신주인수권부사채의이자(세후)","1","5"],["보통주희석당기순이익","12","105"],
                 ["가중평균유통보통주식수(희석)","250","250"],["희석주당순이익","48","420원/주"]]
        unit="(단위:천원,주)"
        def check():
            return read_pair([(2,basic,unit),(4,diluted,unit)],100000,{"basicWon":500,"dilutedWon":420},"")
        self.assertEqual(check()["diluted"]["afterTaxInterestWon"],5000)
        for row,col,bad in ((3,2,"6"),(5,2,"200"),(1,1,"3개월")):
            old=diluted[row][col]
            diluted[row][col]=bad
            with self.assertRaises(ValueError):
                check()
            diluted[row][col]=old

    def test_caption_equality_is_not_proof(self):
        t=[["구분","당분기","전분기"],["3개월","누적"]*2,
           ["보통주분기순이익","10","20","1","2"],["가중평균유통보통주식수","2","2","2","2"],
           ["기본주당이익","5","10","0","1"]]
        with self.assertRaises(ValueError):
            read_pair([(2,t,"(단위:원)")],20,dict(basicWon=10,dilutedWon=10),"")

    def test_prior_disposal_can_only_use_cross_checked_cumulative_values(self):
        title="관계기업투자처분이익"
        current=[[title,"","5","","40"]]
        direct=[["6."+title,"0","40","",""]]
        def run():
            return p.income_events(current,direct,[],{},"(단위:원)")
        self.assertEqual(run()["previousSaleWon"],40)
        direct[0][2]="41"
        with self.assertRaises(ValueError):
            run()

    def test_notes_from_a_different_document_are_rejected(self):
        doc={"link":"https://dart.fss.or.kr/report/viewer.do?rcpNo=1&dcmNo=7&eleId=2","versions":["1"]}
        for changed in ("dcmNo=3","rcpNo=2"):
            key="dcmNo=7" if "dcm" in changed else "rcpNo=1"
            bad=doc|{"link":doc["link"].replace(key,changed)}
            with self.assertRaises(ValueError):
                p.interim_tables("3.연결재무제표주석","2026-09-30","CFS",doc,bad)

    def test_group_option_totals_never_assume_the_first_lot_is_the_parent(self):
        t=[["","부문"],["","보고부문"],["","갑주식회사","을주식회사"],["","주식기준보상약정의유형"],
           ["","a","b","c"],["주식기준보상약정의부여일","a","b","c"],["주식기준보상약정중존속하는주식선택권의수량","20","30","90"],
           ["조건","-","-","-"],["행사가격,부여한주식선택권","3","4","5"],["기간","-","-","-"]]
        html="<table><thead><tr></tr><tr></tr><tr><th></th><th colspan='2'>갑주식회사</th><th>을주식회사</th></tr></thead><tbody></tbody></table>"
        self.assertEqual(p.award_lots([(0,t,"")],"갑",html)["parentOptions"],50)
        for bad in (html.replace("'2'","'3'"),html.replace("갑","병"),html.replace("colspan","rowspan")):
            with self.assertRaises(ValueError):
                p.award_lots([(0,t,"")],"갑",bad)
