from copy import deepcopy
from datetime import datetime
import json
import unittest

import growth_acquisition_evidence as acquisition
import growth_scope_roster as scope
import growth_thesis_review as thesis
import replay_growth_acquisition_evidence as replay
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


def facts_for(c,p=None):
    def amounts(r,period):
        u=r["income"]["unitWon"]
        return {"salesWon":r["income"]["rows"]["sales"][period]*u,"operatingWon":r["income"]["rows"]["operating"][period]*u}
    return {"recentReceipt":c["receipt"],"priorPeriodReceipt":p["receipt"] if p else None,"scope":"CFS",
            "periodEnd":c["periodEnd"],"hasInterim":True,"eventFlags":[],"recent":amounts(c,"current"),
            "prior":amounts(c,"comparative"),"directPrior":amounts(p,"current") if p else amounts(c,"comparative")}


class AcquisitionEvidence(unittest.TestCase):
    def test_actual_purchase_allocations_and_cash_flows(self):
        s=acquisition.seeds()
        self.assertEqual(len(s),3)
        for r in s.values():
            self.assertTrue(acquisition.valid_report(r))
            self.assertTrue(r["cashReconciliation"]["matched"])
            self.assertFalse(r["organicGrowthVerified"])
            self.assertFalse(r["investmentReturnVerified"])
        h=s["20261113001605"];p=s["20261113001686"];b=s["20261116001659"]
        self.assertEqual(h["transaction"]["considerationWon"],12575688000)
        self.assertEqual(h["transaction"]["identifiableNetAssetsWon"],-2360156000)
        self.assertEqual(h["transaction"]["reportedGoodwillWon"],14935844000)
        self.assertEqual(h["cashReconciliation"]["residualWon"],151)
        self.assertTrue(h["transaction"]["measurementProvisional"])
        self.assertEqual(p["transaction"]["considerationWon"],36426430003)
        self.assertEqual(p["cashReconciliation"]["asFiledNetCashWon"],-32207831178)
        self.assertEqual(p["assetExpansion"]["acquiredShareOfPositiveNetChangeBps"],5099)
        self.assertEqual(p["assetExpansion"]["acquiredWon"],42004305931)
        self.assertEqual(b["transaction"]["considerationWon"],534333330461)
        self.assertNotIn("reportedGoodwillWon",b["transaction"])
        self.assertEqual(b["cashReconciliation"]["basis"],"acquiredCashLessConsiderationOnly")
        self.assertEqual(b["reportedSubsidiary"]["salesWon"],133656798323)
        self.assertEqual(b["reportedSubsidiary"]["netIncomeWon"],-5853257500)
        self.assertFalse(b["reportedSubsidiary"]["consolidatedContributionVerified"])

    def test_inconsistent_allocation_and_wrong_period_rejected(self):
        p=acquisition.seeds()["20261113001686"]
        bad=deepcopy(p);r=next(x for x in bad["transactionProof"]["detail"] if x["cells"][0]=="취득일현재인식한유형자산")
        r["cells"][-1]="1"
        self.assertIsNone(acquisition.analyze(bad))
        bad=deepcopy(p);r=next(x for x in bad["transactionProof"]["detail"] if x["cells"][0]=="취득일")
        r["cells"][-1]="2025-07-31"
        self.assertIsNone(acquisition.analyze(bad))
        bad=deepcopy(p);bad["cashProof"]["row"]["cells"][-2]="(1)"
        self.assertFalse(acquisition.valid_report(bad))
        bad=deepcopy(p);bad["assetExpansion"]["acquiredShareOfPositiveNetChangeBps"]=10000
        self.assertFalse(acquisition.valid_report(bad))

    def test_historical_coverage_and_read_only_thesis(self):
        a=json.loads(replay.AUDIT.read_bytes())
        self.assertEqual(len(a["coverage"]),10)
        self.assertEqual(sum(r["acquisitionAllocationVerified"] for r in a["coverage"]),3)
        self.assertEqual(len(a["historicalCases"]),6)
        self.assertTrue(all(not r["base"] and not r["exit"] for r in a["historicalCases"]))
        p=acquisition.seeds()["20261113001686"];facts=facts_for(p["current"])
        when=datetime.fromisoformat("2026-12-24T20:43:00+09:00")
        self.assertEqual(acquisition.build(facts,None,when),p|{"currentOriginalRechecked":False})
        self.assertIsNone(acquisition.build(facts|{"recent":{}},None,when))
        self.assertIsNone(acquisition.build(facts,None,datetime.fromisoformat("2026-12-23T20:43:00+09:00")))
        result={"status":"held","executionEligible":False}
        t=thesis.build(result,facts,None,when,engine)
        self.assertEqual(t["acquisitionEvidenceStatus"],"observed")
        self.assertNotIn("businessPriceRequirement",t)
        self.assertIn("CosmeticGroupUSA",t["growthFeasibility"]["nextEvidence"][0])
        verify.verify_acquisition({"thesisReview":t},"2026-12-24")
        t["acquisitionEvidence"]["cashReconciliation"]["matched"]=False
        with self.assertRaisesRegex(ValueError,"Unverified acquisition"):
            verify.verify_acquisition({"thesisReview":t},"2026-12-24")
        t=thesis.build(result,facts|{"eventFlags":[{"receipt":"20261223000001","title":"[기재정정]분기보고서"}]},None,when,engine)
        self.assertEqual(t["acquisitionEvidenceStatus"],"newerPeriodicReportPending")
        self.assertNotIn("acquisitionEvidence",t)

    def test_silicon_two_direct_scope_roster(self):
        p=scope.seeds()["20261113000882"]
        self.assertEqual(scope.compare(p["current"],p["prior"]),p)
        self.assertEqual((p["directPriorNames"],p["currentNames"],p["matchedNames"]),(12,21,12))
        self.assertEqual(len(p["newReportedNames"]),9)
        self.assertEqual(p["newNamesWithLoss"],7)
        self.assertEqual(p["newNamesReportedNetIncomeSubtotalWon"],-866470815)
        self.assertEqual(p["directComparativeSubsidiaryResults"],{"matched":9,"mismatched":0,"unconfirmed":3})
        self.assertFalse(p["consolidatedContributionVerified"])
        self.assertFalse(p["legalIdentityVerified"])
        japan=next(x for x in p["newReportedNames"] if x["location"]=="일본")
        self.assertEqual(japan["previousYearEndStakeBps"],5000)
        self.assertIsNone(japan["reportedSubsidiaryResults"]["salesWon"])
        facts=facts_for(p["current"]["financial"],p["prior"]["financial"])
        when=datetime.fromisoformat("2026-12-24T20:43:00+09:00")
        self.assertEqual(scope.build(facts,None,when),p|{"bothOriginalsRechecked":False})
        self.assertIsNone(scope.build(facts|{"directPrior":{"salesWon":1,"operatingWon":1}},None,when))
        self.assertIsNone(scope.build(facts,None,datetime.fromisoformat("2026-12-23T20:43:00+09:00")))
        result={"status":"held","executionEligible":False}
        t=thesis.build(result,facts,None,when,engine)
        self.assertIn("연결 대상 명칭",t["growthFeasibility"]["nextEvidence"][0])
        verify.verify_scope_roster({"thesisReview":t},"2026-12-24")
        t["scopeRoster"]["newNamesReportedNetIncomeSubtotalWon"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified consolidation roster"):
            verify.verify_scope_roster({"thesisReview":t},"2026-12-24")
        t=thesis.build(result,facts|{"eventFlags":[{"receipt":"20261223000001","title":"[기재정정]분기보고서"}]},None,when,engine)
        self.assertNotIn("scopeRoster",t)


if __name__=="__main__":
    unittest.main()
