import unittest

import growth_interim_bridge as bridge
from growth_owner_source import Gap


class InterimBridgeTests(unittest.TestCase):
    def test_history_rejects_ambiguous_or_future_half(self):
        entry='<option value="?rcpNo=20250813000370">2025.08.13 반기보고서</option>'
        page=lambda options:'<select id="history">'+options+'</select>'
        self.assertEqual(bridge.half_receipt(page(entry),"20251113000744","2025"),"20250813000370")
        for options,parent in [(entry*2,"20251113000744"),(entry,"20250801000001"),
                               (entry.replace("반기","분기"),"20251113000744")]:
            with self.assertRaises(Gap):
                bridge.half_receipt(page(options),parent,"2025")

    def test_annual_denominator_and_statement_must_agree(self):
        statement=[["기본주당순이익(단위:원)","100",""],["희석주당순이익(단위:원)","80",""]]
        compact=[["","보통주"],["지배기업소유주지분순이익","10000"],["가중평균유통보통주식수","100"],
                 ["기본주당순손익","100"],["보통주식수주식선택권의잠재적효과","25"],
                 ["조정된가중평균유통보통주식수","125"],["희석주당순이익","80"]]
        full=[["(단위:주,원)"],["구분","당기","전기"],["보통주당기순이익","10000",""],["조정내역:","",""],
              ["보통주희석순이익","10000",""],["발행된가중평균유통보통주식수","100",""],["조정내역:","",""],
              ["주식선택권","25",""],["희석주당순이익산정을위한가중평균유통보통주식수","125",""],
              ["희석주당순이익","80",""],["희석효과","희석",""]]
        for t in (compact,full):
            tables=[(1,t,"당기(단위:원)")]
            self.assertEqual(bridge.annual_eps(tables,statement,10000)["dilutedShares"],125)
            for source,profit in [(tables*2,10000),(tables,9999)]:
                with self.assertRaises(Gap):
                    bridge.annual_eps(source,statement,profit)
            with self.assertRaises(Gap):
                bridge.annual_eps(tables,[statement[0],["희석주당순이익(단위:원)","81",""]],10000)
            t[-3][1]="26"
            with self.assertRaises(Gap):
                bridge.annual_eps(tables,statement,10000)

    def test_quarter_is_explained_not_overwritten(self):
        def amounts(owner,other,total):
            return dict(ownerWon=owner,minorityWon=other,totalWon=total)
        nine=amounts(3914992095,-8218482,3906773613)
        half=amounts(3156403266,-9632199,3146771067)
        old=amounts(1006927452,1413718,760002546)
        cmp=amounts(758588829,1413717,760002546)
        hold=dict(resolved=False,usedForValuation=False,basis="priorQuarterOnly",
                  priorReported=old,currentComparative=cmp,differenceWon=248338624)
        proof=bridge.quarter_bridge(hold,nine,nine,half,half,half["ownerWon"])
        self.assertEqual(proof["reportedLessImplied"],amounts(248338623,1,0))
        self.assertFalse(proof["officialCorrectionConfirmed"])
        self.assertFalse(proof["usedForValuation"])
        self.assertEqual(hold["priorReported"]["ownerWon"],1006927452)
        for repeated,capital in [(half,0),(amounts(3156403267,-9632200,3146771067),half["ownerWon"])]:
            with self.assertRaises(Gap):
                bridge.quarter_bridge(hold,nine,nine,half,repeated,capital)

    def test_treasury_movement_does_not_prove_zero_dilution(self):
        half=dict(awarded=16746,treasury=552903)
        q=dict(awarded=0,treasury=536157)
        self.assertFalse(bridge.link_awards(half,q)["zeroDilutionAssumed"])
        with self.assertRaises(Gap):
            bridge.link_awards(half,dict(q,treasury=536158))
