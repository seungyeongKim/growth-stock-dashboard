from copy import deepcopy
from datetime import datetime
import json
import unittest

import growth_customer_exposure as customer
import growth_thesis_review as thesis
import replay_growth_customer_exposure as replay
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


class CustomerExposure(unittest.TestCase):
    def test_scope_period_and_disclosed_amount_not_inferred_zero(self):
        income={"unitWon":1,"amounts":[30,100,20,80]}
        caption="당분기와 전분기 중 매출액의 10% 이상을 차지하는 주요 고객의 내역은 다음과 같습니다."
        blocks=[
            ("heading",["3. 연결재무제표 주석"],None),
            ("text",[caption],None),
            ("row",["(단위 : 원)"],1),
            ("row",["고객","당분기","전분기"],2),
            ("row",["A사","30","25"],2),
            ("row",["B사","15","-"],2),
            ("heading",["4. 재무제표"],None),
        ]
        r=customer.parse_exposure(blocks,"CFS",income)
        self.assertEqual(r["periods"]["current"]["periodBasis"],"reportedCustomerSumExceedsStandalone")
        self.assertIsNone(r["periods"]["comparative"]["rows"][1]["amount"])
        self.assertIsNone(customer.parse_exposure(blocks,"OFS",income))
        weak=deepcopy(blocks);weak[4][1][1]="10";weak[5][1][1]="10"
        self.assertNotIn("current",customer.parse_exposure(weak,"CFS",income)["periods"])
        none=[("heading",["3. 연결재무제표 주석"],None),
              ("text",["당분기와 전분기 중 연결실체 매출액의 10% 이상을 차지하는 외부고객은 없습니다."],None)]
        self.assertIsNone(customer.parse_exposure(none,"CFS",income))
        nested=customer.NestedBlocks()
        nested.feed("<TITLE>3. 연결재무제표 주석</TITLE><TABLE><TR><TD><P>"+caption+"</P>"
                    "<TABLE><TR><TD>(단위 : 원)</TD></TR></TABLE>"
                    "<TABLE><TR><TD>고객</TD><TD>당분기</TD><TD>전분기</TD></TR>"
                    "<TR><TD>A사</TD><TD>45</TD><TD>35</TD></TR></TABLE></TD></TR></TABLE>")
        nested.flush()
        self.assertIsNotNone(customer.parse_exposure(nested.blocks,"CFS",income))

    def test_actual_customer_disclosures_and_unordered_labels(self):
        s=customer.seeds()
        self.assertGreaterEqual(len(s),8)
        for r in s.values():
            self.assertTrue(customer.valid_report(r["current"]))
            self.assertEqual(customer.compare(r["current"],r["prior"]),r)
        p=s["20261112000058"];san=s["20261116001322"];sam=s["20261113000516"]
        self.assertEqual(p["currentExposure"]["materialShareBps"],5943)
        self.assertEqual(p["comparisonState"],"directMismatch")
        self.assertEqual(san["currentExposure"]["materialShareBps"],8270)
        self.assertEqual(san["comparativeExposure"]["largestShareBps"],3267)
        self.assertEqual(san["comparisonState"],"directMismatch")
        self.assertEqual(sam["current"]["noteLayout"],"nested")
        self.assertEqual(sam["currentExposure"]["materialShareBps"],8235)
        self.assertEqual(sam["comparisonState"],"directMatched")
        self.assertEqual(sam["comparativeExposure"]["materialAmountsWon"],sam["directPriorExposure"]["materialAmountsWon"])
        h=s["20261113001605"]["currentExposure"]
        self.assertEqual(h["largestCustomer10PctDeclineSalesEffectBps"],597)
        self.assertEqual(h["otherSalesGrowthToOffsetBps"],1481)
        self.assertEqual(s["20261116001659"]["comparativeExposure"]["largestShareBps"],2721)
        silicon=s["20261113000882"]
        self.assertEqual(silicon["currentExposure"]["state"],"explicitNoMaterialCustomer")
        self.assertNotIn("largestShareBps",silicon["currentExposure"])
        self.assertEqual(silicon["comparisonState"],"priorNotComparable")
        bad=deepcopy(s["20261116001715"]["current"])
        bad["evidence"]["periods"]["current"]["rows"][0]["printedRatio"]="0.9"
        self.assertFalse(customer.valid_report(bad))

    def test_historical_counterexamples_and_coverage(self):
        audit=json.loads(replay.AUDIT.read_bytes())
        self.assertFalse(audit["independentSample"])
        self.assertFalse(audit["usedForValuation"])
        self.assertEqual(len(audit["coverage"]),10)
        self.assertEqual(len(audit["historicalCases"]),6)
        for row in audit["historicalCases"]:
            for p in ("base","exit"):
                report=row[p]
                if report:
                    self.assertTrue(customer.valid_report(report))
                    self.assertEqual(customer.exposure(report,"current"),row[p+"Exposure"])
                statement=row[p+"AsFiledAbsenceWithoutPeriodTie"]
                if statement:
                    self.assertFalse(statement["cumulativePeriodVerified"])
                    self.assertIsNotNone(customer.NONE.fullmatch(statement["caption"]))
        soop=next(row for row in audit["historicalCases"] if row["case"]=="soop")
        me=next(row for row in audit["historicalCases"] if row["case"]=="me2on")
        self.assertTrue(soop["fiveYearGrowthSuccess"])
        self.assertEqual(soop["baseExposure"]["state"],"explicitNoMaterialCustomer")
        self.assertFalse(me["fiveYearGrowthSuccess"])
        self.assertTrue(me["baseExposure"] or me["baseAsFiledAbsenceWithoutPeriodTie"])

    def test_receipt_api_comparison_and_read_only_publication(self):
        p=customer.seeds()["20261112000058"]
        facts={"recentReceipt":p["current"]["receipt"],"priorPeriodReceipt":p["prior"]["receipt"],"scope":"OFS",
               "periodEnd":"2026-09-30","hasInterim":True,"eventFlags":[],"recent":{"salesWon":112638505767}}
        when=datetime.fromisoformat("2026-12-23T20:43:00+09:00")
        self.assertEqual(customer.build(facts,None,when),p|{"currentOriginalRechecked":False})
        self.assertIsNone(customer.build(facts,None,datetime.fromisoformat("2026-12-22T20:43:00+09:00")))
        self.assertIsNone(customer.build(facts|{"scope":"CFS"},None,when))
        self.assertIsNone(customer.build(facts|{"recent":{"salesWon":1}},None,when))
        status={"status":"held","executionEligible":False}
        t=thesis.build(status,facts,None,when,engine)
        self.assertEqual(t["customerExposureStatus"],"observed")
        self.assertNotIn("businessPriceRequirement",t)
        verify.verify_customer_exposure({"thesisReview":t},"2026-12-23")
        t["customerExposure"]["currentExposure"]["largestCustomer10PctDeclineSalesEffectBps"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified customer"):
            verify.verify_customer_exposure({"thesisReview":t},"2026-12-23")
        t=thesis.build(status,facts|{"eventFlags":[{"receipt":"20261222000001","title":"[기재정정]분기보고서"}]},None,when,engine)
        self.assertEqual(t["customerExposureStatus"],"newerPeriodicReportPending")
        self.assertNotIn("customerExposure",t)


if __name__=="__main__":
    unittest.main()
