from copy import deepcopy
from datetime import datetime
import json
import unittest

import growth_research_investment as research
import growth_thesis_review as thesis
import replay_growth_research_investment as replay
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


class ResearchInvestment(unittest.TestCase):
    def test_existing_source_amounts_and_comparison_scope(self):
        s=research.seeds()
        self.assertEqual(len(s),8)
        for r in s.values():
            self.assertTrue(research.valid_report(r["current"]))
            self.assertEqual(research.compare(r["current"],r["prior"]),r)
            self.assertFalse(r["usedForValuation"])
        sk=s["20261116001715"]
        a=sk["currentResearch"]["expense"]
        self.assertEqual(a["researchCostWon"],10094842000000)
        self.assertEqual(a["capitalizedWon"],399827000000)
        self.assertEqual(a["expenseClassifiedWon"],9695015000000)
        self.assertEqual(a["capitalizedShareBps"],396)
        self.assertEqual(sk["asFiledComparative"]["expense"]["researchCostWon"],4647270000000)
        self.assertEqual(sk["changes"]["expense"]["growthBps"],11722)
        self.assertEqual(sk["changes"]["expense"]["source"],"currentReportComparative")
        self.assertTrue(sk["expenseAndBusinessMatch"])
        p=s["20261112000058"]
        self.assertEqual(p["currentResearch"]["business"]["researchCostWon"],5900000000)
        self.assertEqual(p["currentResearch"]["business"]["grantBasis"],"afterGrant")
        self.assertEqual(p["changes"]["business"]["growthBps"],2487)
        self.assertEqual(p["changes"]["business"]["source"],"directPrior")
        self.assertNotIn("capitalizedWon",p["currentResearch"]["business"])
        sam=s["20261113000516"]
        self.assertEqual(sam["changes"]["business"]["intensityChangeBps"],-591)
        self.assertNotIn("capitalizedWon",sam["currentResearch"]["business"])
        self.assertNotIn("20261116001322",s)  # Scope of business table not explicit.
        self.assertNotIn("20261113000882",s)

    def test_development_rollforward_and_specific_project(self):
        h=research.seeds()["20261113001605"];a=h["currentResearch"]["asset"]
        self.assertEqual(a["closingWon"],71541882000)
        self.assertEqual(a["internalIncreaseWon"],13240585000)
        self.assertEqual(a["movementsWon"]["상각"],-3287084000)
        self.assertEqual(a["movementsWon"]["손상"],-211211000)
        self.assertEqual(h["developmentIncreaseLessReportedCapitalizationWon"],154585000)
        self.assertIn("verifyDevelopmentImpairment",h["followupChecks"])
        p=research.seeds()["20261113001686"];a=p["currentResearch"]["asset"];project=p["currentResearch"]["project"]
        self.assertEqual(a["closingWon"],701004800)
        self.assertEqual(a["movementsWon"]["상각"],-225322974)
        self.assertEqual(project["carryingWon"],a["closingWon"])
        self.assertEqual(project["remainingAmortizationMonths"],28)
        self.assertFalse(project["commercialReturnVerified"])
        self.assertNotIn("business",p["currentResearch"])
        bad=deepcopy(p["current"])
        row=next(x for x in bad["notes"]["project"]["current"]["rows"] if x["cells"][0]=="개발비" and len(x["cells"])==2)
        row["cells"][1]="1"
        self.assertFalse(research.valid_report(bad))
        bad=deepcopy(h["current"])
        row=next(x for x in bad["notes"]["asset"]["current"]["rows"] if x["cells"][0]=="손상")
        row["cells"][6]="(1)"
        self.assertFalse(research.valid_report(bad))

    def test_wrong_period_scope_ratio_and_missing_values_rejected(self):
        r=research.seeds()["20261112000058"]["current"]
        self.assertIsNone(research.parse_business(r["business"],r|{"scope":"CFS"}))
        bad=deepcopy(r);bad["business"]["separateEvidence"]=[]
        self.assertFalse(research.valid_report(bad))
        bad=deepcopy(r);bad["business"]["rows"][0]["cells"][1]="제59기"
        self.assertFalse(research.valid_report(bad))
        bad=deepcopy(r)
        row=next(x for x in bad["business"]["rows"] if x["cells"][0].startswith("연구개발비/매출액"))
        row["cells"][1]="15.2%"
        self.assertFalse(research.valid_report(bad))
        sk=research.seeds()["20261116001715"]["current"]
        bad=deepcopy(sk)
        row=next(x for x in bad["notes"]["expense"]["current"]["rows"] if x["cells"][0]=="개발비자산화")
        row["cells"][2]="-"
        self.assertFalse(research.valid_report(bad))

    def test_historical_coverage_limits(self):
        a=json.loads(replay.AUDIT.read_bytes())
        self.assertFalse(a["independentSample"])
        self.assertEqual(len(a["coverage"]),10)
        self.assertEqual(sum(bool(r["observations"]) for r in a["coverage"]),8)
        self.assertEqual(sum(bool(r["directPrior"]) for r in a["coverage"]),2)
        self.assertEqual(len(a["historicalCases"]),6)
        paired=[r for r in a["historicalCases"] if r["base"] and r["exit"]]
        self.assertEqual([r["case"] for r in paired],["skhynix"])
        self.assertEqual(paired[0]["base"]["currentResearch"]["business"]["researchToSalesBps"],982)
        self.assertEqual(paired[0]["exit"]["currentResearch"]["business"]["researchToSalesBps"],427)

    def test_held_publication_and_correction(self):
        p=research.seeds()["20261112000058"]
        def amounts(period):
            return {"salesWon":research.won(p["current"],period,"sales"),"operatingWon":research.won(p["current"],period,"operating")}
        facts={"recentReceipt":p["current"]["receipt"],"priorPeriodReceipt":p["prior"]["receipt"],"scope":"OFS",
               "periodEnd":"2026-09-30","hasInterim":True,"eventFlags":[],
               "recent":amounts("current"),"prior":amounts("comparative"),"directPrior":amounts("comparative")}
        when=datetime.fromisoformat("2026-12-24T20:43:00+09:00")
        self.assertEqual(research.build(facts,None,when),p|{"currentOriginalRechecked":False})
        self.assertIsNone(research.build(facts|{"recent":{}},None,when))
        self.assertIsNone(research.build(facts|{"prior":{"salesWon":100,"operatingWon":50}},None,when))
        self.assertIsNone(research.build(facts,None,datetime.fromisoformat("2026-12-23T20:43:00+09:00")))
        result={"status":"held","executionEligible":False}
        t=thesis.build(result,facts,None,when,engine)
        self.assertEqual(t["researchInvestmentStatus"],"observed")
        self.assertNotIn("businessPriceRequirement",t)
        verify.verify_research_investment({"thesisReview":t},"2026-12-24")
        t["researchInvestment"]["changes"]["business"]["growthBps"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified research"):
            verify.verify_research_investment({"thesisReview":t},"2026-12-24")
        t=thesis.build(result,facts|{"eventFlags":[{"receipt":"20261223000001","title":"[기재정정]분기보고서"}]},None,when,engine)
        self.assertEqual(t["researchInvestmentStatus"],"newerPeriodicReportPending")
        self.assertNotIn("researchInvestment",t)


if __name__=="__main__":
    unittest.main()
