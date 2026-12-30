import copy
import unittest

import growth_profit_notes as p


class ProfitCheckTests(unittest.TestCase):
    def test_mixed_roman_headings_and_numbered_eps_keep_period_and_uniqueness(self):
        self.assertEqual(p.normalize_title("XⅡ.당기순이익(손실)"),"당기순이익(손실)")
        self.assertEqual(p.normalize_title("XⅢ.당기순이익(손실)의귀속"),"당기순이익(손실)의귀속")
        self.assertEqual(p.normalize_title("(1)지배기업소유주지분"),"지배기업소유주지분")
        self.assertEqual(p.normalize_title("(2)비지배지분"),"비지배지분")
        self.assertEqual(p.normalize_title("(2)중단영업희석주당이익"),"(2)중단영업희석주당이익")
        basic=["(1)기본주당이익(손실)(단위:원)","200","3,366","120","3010"]
        diluted=["(2)희석주당이익(손실)(단위:원)","200","3,366","120","3010"]
        self.assertEqual(p.eps([basic,diluted]),{"basicWon":3366,"dilutedWon":3366})
        with self.assertRaises(ValueError):
            p.eps([basic,diluted,diluted])
        with self.assertRaises(ValueError):
            p.eps([basic])

    def test_prior_as_filed_must_match_both_quarter_and_ytd(self):
        period = {k: 11 for k in p.METRICS}
        columns = {k: period.copy() for k in ("quarter","priorQuarter","current","comparative")}
        earlier = copy.deepcopy(columns)
        f = {k:period.copy() for k in ("recent","prior","directPrior")}
        self.assertEqual(p.compare(columns,earlier,f),columns)
        for target in (earlier["quarter"],earlier["current"],f["prior"],f["directPrior"]):
            target["ownerWon"] += 1
            with self.assertRaises(ValueError):
                p.compare(columns,earlier,f)
            target["ownerWon"] -= 1

    def test_gains_need_current_cumulative_amount_scale_and_subtotal(self):
        title=p.GAIN_LABELS[1]
        inc=[["금융수익","1","5000","2","2"]]
        t=[["구분","당분기","전분기"],p.YTD,["금융수익:"],
           ["이자수익","-","2","-","-"],[title,"-","3","-","-"],["합계","-","5","-","-"]]
        inc[0][1]=inc[0][3]=inc[0][4]="0"
        t[-1][1]=t[-1][3]=t[-1][4]="0"
        def parse(u):
            return p.gains(inc,[(5,t,u)])
        self.assertEqual(parse("(단위:천원)")[title]["amountWon"],3000)
        with self.assertRaises(ValueError):
            parse("(단위:원)")
        t[4][2]="4"
        with self.assertRaises(ValueError):
            parse("(단위:천원)")
        t[1]=["누적","3개월"]*2
        self.assertFalse(parse("(단위:천원)"))

    def test_payment_is_not_maturity_or_another_series(self):
        tables=[(4,[["명칭","당분기말","전기말"],["제2회사모전환사채","1,500,000","-"]],"(단위:천원)")]
        text="보고기간종료일이후인2026년11월9일제2회사모전환사채의만기도래에따라미상환사채원금1,500백만원을전액상환하였습니다."
        self.assertEqual(p.debt_events(tables,text)["settled"]["principalWon"],1500000000)
        self.assertFalse(p.debt_events(tables,text.replace("하였습니다","할예정입니다")))
        for bad in (text.replace("제2회","제3회"),text.replace("1,500","150")):
            with self.assertRaises(ValueError):
                p.debt_events(tables,bad)

    def test_option_counts_are_not_inferred_from_equal_eps(self):
        grant=[["구분","부여일","행사가능기간","총부여수량(주)","행사가격(원)","부여방법"],
               ["1차","2025-01-02","2027-01-02~2030-01-02","100","120","신주교부"]]
        movement=[["구분","수량","가중평균행사가격"],["기초","110","120"],["부여","-","-"],
                  ["소멸","(10)","120"],["행사","-","-"],["기말","100","120"],["기말현재행사가능분","-","120"]]
        tables=[(1,grant,""),(2,movement,"")]
        self.assertEqual(p.option_balance(tables,"2026-09-30")["unexercised"],100)
        movement[3][1]="(20)"
        with self.assertRaises(ValueError):
            p.option_balance(tables,"2026-09-30")

    def test_stale_or_missing_sources_never_reuse_partial_findings(self):
        import growth_accounting_review as a
        book=copy.deepcopy(a.read(a.BOOK))
        feed=a.read(a.FEED)
        def down(url):
            raise OSError("offline")
        p.refresh(book,feed,read=down)
        for code,row in feed["companies"].items():
            if not (f:=row.get("accountingFacts")):
                continue
            item=book["records"].get(a.identity(code,f["scope"],f["receipts"]["recent"]),{})
            self.assertNotIn("profitNoteCheck",item)
