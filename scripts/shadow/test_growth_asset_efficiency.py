from copy import deepcopy
from datetime import date, datetime
import json
import unittest

import growth_asset_efficiency as asset
import growth_thesis_review as thesis
import replay_growth_asset_efficiency as replay
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


class AssetEfficiency(unittest.TestCase):
    def test_scoped_balance_and_dated_columns(self):
        blocks = [
            ("heading",["2-1. 연결재무상태표"],None),
            ("row",["제3기 3분기말 2026.09.30 현재"],1),
            ("row",["제2기말 2025.12.31 현재"],1),
            ("row",["(단위 : 천원)"],1),
            ("row",["","제3기 3분기말","제2기말"],2),
            ("row",["유동자산","40","30"],2),
            ("row",["현금및현금성자산","10","5"],2),
            ("row",["비유동자산","60","50"],2),
            ("row",["자산총계","100","80"],2),
            ("row",["유동부채","30","20"],2),
            ("row",["비유동부채","20","10"],2),
            ("row",["부채총계","50","30"],2),
            ("row",["자본총계","50","50"],2),
            ("row",["부채및자본총계","100","80"],2),
        ]
        end = date(2026,9,30)
        self.assertEqual(asset.parse_balance(blocks,"CFS",end)["unitWon"],1000)
        self.assertIsNone(asset.parse_balance(blocks,"OFS",end))
        self.assertIsNone(asset.parse_balance(blocks,"CFS",date(2026,6,30)))
        bad = deepcopy(blocks); bad[8][1][1]="101"
        self.assertIsNone(asset.parse_balance(bad,"CFS",end))
        bad = deepcopy(blocks); bad[4][1][1:]=reversed(bad[4][1][1:])
        self.assertIsNone(asset.parse_balance(bad,"CFS",end))
        legacy = [("heading",["2. 연결재무제표"],None),("row",["연결재무상태표"],1),*blocks[1:]]
        self.assertIsNotNone(asset.parse_balance(legacy,"CFS",end))
        legacy[0]=("heading",["3. 연결재무제표 주석"],None)
        self.assertIsNone(asset.parse_balance(legacy,"CFS",end))

    def test_actual_current_and_prior_originals(self):
        seeds=asset.seeds()
        self.assertEqual(len(seeds),10)
        self.assertEqual(sum(r["comparisonState"]=="directMatched" for r in seeds.values()),5)
        for r in seeds.values():
            self.assertTrue(asset.valid_report(r["current"]))
            self.assertEqual(asset.compare(r["current"],r["prior"]),r)
        p=seeds["20261112000058"]; s=seeds["20261113000516"]
        self.assertEqual(p["operatingChangeBridge"]["averageAssetsGrowthBps"],5392)
        self.assertEqual(p["operatingChangeBridge"]["salesGrowthBps"],4179)
        self.assertEqual(p["operatingChangeBridge"]["assetTurnoverEffectWon"],-2994598814)
        self.assertEqual(s["currentPeriod"]["operatingReturnOnAverageAssetsBps"],1064)
        self.assertEqual(s["priorPeriod"]["operatingReturnOnAverageAssetsBps"],459)
        self.assertEqual(seeds["20261113000882"]["operatingChangeBridge"]["averageAssetsGrowthBps"],7272)
        self.assertIn("verifyProfitYieldOnExpandedAssets",seeds["20261113001686"]["followupChecks"])
        self.assertNotIn("priorPeriod",seeds["20261116001715"])
        hd=seeds["20261116001343"]
        transfer=next(v for v in hd["equityMovementsWon"] if v["label"]=="자본조정전입")
        self.assertEqual(transfer["equityWon"],0)
        self.assertEqual(transfer["retainedWon"],-277667639000)
        self.assertIn("retainedEquityReclassificationObserved",hd["followupChecks"])
        bad=deepcopy(hd["current"]);bad["equityMovement"]["rows"][0]["retained"]+=1
        self.assertFalse(asset.valid_report(bad))
        mismatch=deepcopy(p["prior"]);mismatch["income"]["rows"]["sales"]["current"]+=1
        self.assertEqual(asset.compare(p["current"],mismatch)["comparisonState"],"directMismatch")
        self.assertNotIn("operatingChangeBridge",asset.compare(p["current"],mismatch))

    def test_selected_historical_cases_do_not_prove_a_screen(self):
        d=json.loads(replay.HISTORY.read_bytes()); rows=d["cases"]
        self.assertFalse(d["independentSample"])
        self.assertFalse(d["usedForValuation"])
        self.assertEqual(len(rows),6)
        self.assertEqual(sum(r["cohortFiveYearSuccess"] for r in rows),3)
        for r in rows:
            self.assertTrue(asset.valid_report(r["base"]))
            self.assertTrue(asset.valid_report(r["exit"]))
            self.assertEqual(asset.period(r["base"]),r["basePeriod"])
            self.assertEqual(asset.period(r["exit"]),r["exitPeriod"])
            self.assertEqual(asset.bridge(r["exitPeriod"],r["basePeriod"]),r["fiveYearOperatingBridge"])
            cmp=asset.compare(r["base"],r["directPrior"])
            self.assertEqual(cmp["comparisonState"],r["baselineComparison"])
            self.assertEqual(cmp.get("priorPeriod"),r["baselinePriorPeriod"])
        early=[r for r in rows if r["baselineComparison"]=="directMatched" and r["basePeriod"]["turnoverBps"]>r["baselinePriorPeriod"]["turnoverBps"]]
        self.assertEqual(len(early),3)
        self.assertEqual(sum(r["cohortFiveYearSuccess"] for r in early),1)
        soop=next(r for r in rows if r["case"]=="soop")
        self.assertTrue(soop["cohortFiveYearSuccess"])
        self.assertLess(soop["exitPeriod"]["turnoverBps"],soop["basePeriod"]["turnoverBps"])

    def test_facts_receipt_corrections_and_publication(self):
        p=asset.seeds()["20261112000058"]
        facts={"recentReceipt":p["current"]["receipt"],"priorPeriodReceipt":p["prior"]["receipt"],"scope":"OFS",
               "periodEnd":"2026-09-30","hasInterim":True,"eventFlags":[],
               "recent":{"salesWon":112638505767,"operatingWon":38240072341}}
        when=datetime.fromisoformat("2026-12-23T20:43:00+09:00")
        self.assertEqual(asset.build(facts,None,when),p|{"currentOriginalRechecked":False})
        self.assertIsNone(asset.build(facts,None,datetime.fromisoformat("2026-12-22T20:43:00+09:00")))
        self.assertIsNone(asset.build(facts|{"scope":"CFS"},None,when))
        self.assertIsNone(asset.build(facts|{"recent":{"salesWon":1}},None,when))
        status={"status":"held","executionEligible":False}
        t=thesis.build(status,facts,None,when,engine)
        self.assertEqual(t["assetEfficiencyStatus"],"observed")
        self.assertNotIn("businessPriceRequirement",t)
        verify.verify_asset_efficiency({"thesisReview":t},"2026-12-23")
        t["assetEfficiency"]["operatingChangeBridge"]["assetScaleEffectWon"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified asset"):
            verify.verify_asset_efficiency({"thesisReview":t},"2026-12-23")
        correction=thesis.build(status,facts|{"eventFlags":[{"receipt":"20261222000001","title":"[기재정정]분기보고서"}]},None,when,engine)
        self.assertEqual(correction["assetEfficiencyStatus"],"newerPeriodicReportPending")
        self.assertNotIn("assetEfficiency",correction)


if __name__=="__main__":
    unittest.main()
