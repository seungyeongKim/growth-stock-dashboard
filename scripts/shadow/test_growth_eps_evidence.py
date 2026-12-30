import copy
import unittest
from unittest.mock import patch

import growth_eps_evidence as evidence
from growth_owner_source import Gap


class EPSComparisonTests(unittest.TestCase):
    def test_joint_note_is_required_even_if_printed_values_match(self):
        h=["구분","당분기","전분기"]
        notes=[(5,[h,["분기순이익","500원","-"],["가중평균유통보통주식수","100주","-"],
                      ["기본및희석주당순이익","5원","-"]],""),
               (6,[["(단위:주)"],h,["기초유통보통주식수","100","-"],["가중평균유통보통주식수","100","-"]],"")]
        printed={"basicWon":5,"dilutedWon":5}
        text="회사는희석화증권이없으며,당분기및전분기중기본주당이익과희석주당이익은동일합니다."
        def run(t,body=text):
            return evidence.pair(t,body,"2026-09-30",500,printed)
        self.assertEqual(run(notes)["dilutedShares"],100)
        for broken in [notes+notes,notes[:1]]:
            with self.assertRaises(Gap):
                run(broken)
        with self.assertRaises(Gap):
            run(notes,"")
        for i,j in [(0,1),(1,3)]:
            altered=copy.deepcopy(notes)
            altered[i][1][j][1]="101주"
            with self.assertRaises(Gap):
                run(altered)

    def test_conversion_requires_exact_bridge_even_when_rounded_eps_matches(self):
        header=["구분","당분기","전분기"]
        unit=["(단위:주,원)"]
        basic=[unit,header,["분기순이익","10000","-"],["가중평균유통주식수","100","-"],["기본주당이익","100","-"]]
        diluted=[unit,header,["보통주분기순이익","10000","-"],["전환사채에대한이자비용(법인세효과차감후)","500","-"],
                 ["희석주당이익을산정하기위한순이익(A)","10500","-"],["가중평균유통주식수","100","-"],
                 ["전환사채의전환가정","25","-"],["희석주당이익을산정하기위한가중평균유통주식수(B)","125","-"],
                 ["희석주당이익(C=A/B)","84","-"]]
        days=[["(단위:주,일,원)"],["구분","주식수","일자","일수","적수"],["기초","100","2026-01-01","273","27300"],
              ["가중평균유통보통주식수","100"]]
        def run(x,w):
            return evidence.pair([(1,basic,""),(2,x,""),(3,w,"")],"전환사채의전환가정","2026-09-30",
                                 10000,dict(basicWon=100,dilutedWon=84))
        self.assertEqual(run(diluted,days)["dilutedShares"],125)
        for k,value in [(3,"501"),(4,"10499"),(6,"24"),(7,"126"),(8,"85")]:
            typo=copy.deepcopy(diluted)
            typo[k][1]=value
            with self.assertRaises(Gap):
                run(typo,days)
        days[2][2]="2025-01-01"
        with self.assertRaises(Gap):
            run(diluted,days)

    def test_half_failure_cannot_erase_the_current_conflict(self):
        q={"periodEnd":"2026-09-30","scope":"OFS","receipts":{"recent":"20261112000051"},"eps":{},
           "amounts":{"current":{"ownerWon":50},"quarter":{"ownerWon":-100}},
           "usedForValuation":False,"executionEnabled":False}
        with patch.object(evidence,"pair",return_value={"method":"options","conflictingProfitWon":-400}), \
             patch.object(evidence,"additional",side_effect=OSError("network")):
            result=evidence.reconcile({}, {}, q, None, [], "희석")
        self.assertTrue(result["halfMissing"])
        self.assertEqual(result["status"],"basicConflict")
        self.assertFalse(result["usedForValuation"])
        self.assertFalse(result["executionEnabled"])

    def test_rounding_cannot_hide_out_of_range_or_zero_shares(self):
        for num,shares,printed in [(10,0,0),(551,100,5),(100,-10,-10)]:
            with self.assertRaises(Gap):
                evidence.rounded(num,shares,printed)
