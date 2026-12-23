from copy import deepcopy
from datetime import datetime
import json
import unittest

import growth_segment_profit as segment
import growth_thesis_review as thesis
import replay_growth_segment_profit as replay
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


class SegmentProfit(unittest.TestCase):
    def test_scope_period_exact_totals_and_missing_profit(self):
        income={"unitWon":1,"rows":{"sales":{"current":100,"comparative":80},
                                     "operating":{"current":30,"comparative":20}}}
        blocks=[
            ("heading",["3. 연결재무제표 주석"],None),
            ("text",["영업부문에 대한 정보"],None),
            ("text",["당분기"],None),
            ("row",["(단위: 원)"],1),
            ("row",["구분","A사업부","B사업부","합계"],2),
            ("row",["매출액","80","20","100"],2),
            ("row",["영업이익","35","(5)","30"],2),
        ]
        p=segment.parse(blocks,"CFS",income)
        self.assertEqual(segment.interpret(p["current"],income,"current")["lossSegmentOperatingWon"],5)
        self.assertFalse(segment.parse(blocks,"OFS",income))
        bad=deepcopy(blocks);bad[-1][1][-1]="31"
        self.assertEqual(segment.interpret(segment.parse(bad,"CFS",income)["current"],income,"current")["operatingProof"],"unverified")
        self.assertEqual(segment.interpret(segment.parse(blocks[:-1],"CFS",income)["current"],income,"current")["operatingProof"],"unverified")
        geo=deepcopy(blocks);geo[1][1][0]="지역별부문"
        self.assertFalse(segment.parse(geo,"CFS",income))
        bad=deepcopy(blocks);bad[-2][1][-1]="101"
        self.assertFalse(segment.parse(bad,"CFS",income))

    def test_archived_originals_and_technology_revenue(self):
        s=segment.seeds()
        self.assertEqual(len(s),5)
        for r in s.values():
            self.assertTrue(segment.valid_report(r["current"]))
            self.assertEqual(segment.compare(r["current"],r["prior"]),r)
            self.assertFalse(r["usedForValuation"])
        p=s["20261112000058"]
        self.assertEqual(p["comparisonState"],"directSalesMatchedProfitPending")
        self.assertEqual(p["directPriorPeriod"]["operatingProof"],"unverified")
        self.assertEqual(p["currentPeriod"]["lossSegmentOperatingWon"],3831778000)
        self.assertEqual(p["currentPeriod"]["largestPositiveProfitShareBps"],10000)
        self.assertEqual(p["operatingChangeBridge"]["operatingChangeWon"],13553861435)
        self.assertEqual(p["operatingChangeBridge"]["reconciliationAndRoundingResidualWon"],435)
        old=deepcopy(p["directPriorPeriod"]);old["segments"][0]["salesWon"]+=10000
        self.assertEqual(segment.direct_state(p["comparativePeriod"],old),"directMismatch")
        pro=s["20261113000134"]["currentPeriod"]
        self.assertEqual(pro["operatingRoundingResidualWon"],-578)
        self.assertEqual((pro["segments"][0]["salesWon"],pro["segments"][0]["externalSalesWon"]),(249684559000,217710441000))
        h=s["20261113001605"]
        self.assertEqual(h["operatingChangeBridge"]["segments"][2]["operatingChangeWon"],-21669973000)
        self.assertIn("companyProfitGrowthMasksSegmentDecline",h["followupChecks"])
        tech=h["reportedTechnologyRevenue"]
        self.assertEqual(tech["periods"]["current"]["reportedRevenueWon"],114323466000)
        self.assertEqual(tech["periods"]["comparative"]["reportedRevenueWon"],10652608000)
        self.assertEqual(tech["asFiledRevenueChange"]["lineShareOfPositiveSalesChangeBps"],8427)
        self.assertEqual(tech["asFiledRevenueChange"]["remainingSalesGrowthBps"],175)
        self.assertFalse(tech["recurringRevenueVerified"])
        self.assertIn("singleReportableSegment",s["20261116001659"]["followupChecks"])
        self.assertEqual(s["20261113000859"]["currentPeriod"]["segments"][2]["operatingWon"],-1458601000)

    def test_historical_limits_and_independent_prior(self):
        j=json.loads(replay.AUDIT.read_bytes())
        self.assertFalse(j["independentSample"])
        self.assertEqual(len(j["coverage"]),10)
        self.assertEqual(sum(r["currentProfitVerified"] for r in j["coverage"]),4)
        paired=[r for r in j["historicalCases"] if r["base"] and r["exit"]]
        self.assertEqual(len(j["historicalCases"]),6)
        self.assertEqual({r["case"] for r in paired},{"me2on","nara"})
        self.assertTrue(all(not r["fiveYearGrowthSuccess"] for r in paired))
        self.assertEqual(next(r for r in paired if r["case"]=="me2on")["base"]["comparisonState"],"directMatched")
        study=j["priorStudy"]
        self.assertEqual(study["sample"],30)
        self.assertEqual(sum(v["n"] for v in study["matchedDirectionalGroups"].values()),8)
        self.assertFalse(study["newPriceOrSelectionRuleVerified"])

    def test_original_api_binding_holds_and_publication_recalculation(self):
        p=segment.seeds()["20261112000058"]
        a,b=p["currentPeriod"],p["comparativePeriod"]
        cur={"salesWon":a["financialSalesWon"],"operatingWon":a["financialOperatingWon"]}
        prior={"salesWon":b["financialSalesWon"],"operatingWon":b["financialOperatingWon"]}
        facts={"recentReceipt":p["current"]["receipt"],"priorPeriodReceipt":p["prior"]["receipt"],
               "scope":"OFS","periodEnd":"2026-09-30","hasInterim":True,"eventFlags":[],
               "recent":cur,"prior":prior,"directPrior":prior}
        when=datetime.fromisoformat("2026-12-23T20:43:00+09:00")
        self.assertEqual(segment.build(facts,None,when),p|{"currentOriginalRechecked":False})
        self.assertIsNone(segment.build(facts|{"recent":{}},None,when))
        self.assertIsNone(segment.build(facts|{"prior":{"salesWon":1,"operatingWon":1}},None,when))
        self.assertIsNone(segment.build(facts|{"scope":"CFS"},None,when))
        self.assertIsNone(segment.build(facts,None,datetime.fromisoformat("2026-12-22T20:43:00+09:00")))
        result={"status":"held","executionEligible":False}
        t=thesis.build(result,facts,None,when,engine)
        self.assertEqual(t["segmentProfitStatus"],"observed")
        self.assertNotIn("businessPriceRequirement",t)
        verify.verify_segment_profit({"thesisReview":t},"2026-12-23")
        t["segmentProfit"]["operatingChangeBridge"]["reconciliationAndRoundingResidualWon"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified segment"):
            verify.verify_segment_profit({"thesisReview":t},"2026-12-23")
        t=thesis.build(result,facts|{"eventFlags":[{"receipt":"20261222000001","title":"[기재정정]분기보고서"}]},None,when,engine)
        self.assertEqual(t["segmentProfitStatus"],"newerPeriodicReportPending")
        self.assertNotIn("segmentProfit",t)


if __name__=="__main__":
    unittest.main()
