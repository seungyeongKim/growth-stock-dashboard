from copy import deepcopy
from datetime import datetime
import json
import unittest

import growth_profit_bridge as profit
import growth_thesis_review as thesis
import replay_growth_profit_bridge as replay
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


class ProfitBridge(unittest.TestCase):
    def test_archived_statement_and_note_results(self):
        s=profit.seeds()
        self.assertEqual(len(s),10)
        self.assertEqual(sum("financeDetails" in r for r in s.values()),5)
        for r in s.values():
            self.assertTrue(profit.valid_report(r["current"]))
            self.assertEqual(profit.compare(r["current"],r["prior"]),r)
            self.assertFalse(r["normalizedProfitVerified"])
        sk=s["20261116001715"]
        self.assertEqual(sk["periods"]["current"]["netFinanceWon"],43651389000000)
        self.assertEqual(sk["financeDetails"]["current"]["netGroupsWon"]["financialAssetValuation"],40256153000000)
        self.assertEqual(sk["financeDetails"]["quarter"]["netGroupsWon"]["financialAssetValuation"],-22918121000000)
        self.assertEqual(sk["financeDetails"]["current"]["netGroupsWon"]["dividends"],13985795000000)
        silicon=s["20261113000882"]
        self.assertEqual(silicon["comparisonState"],"directMatched")
        self.assertEqual(silicon["changes"]["cumulative"]["operatingChangeWon"],54142817852)
        self.assertEqual(silicon["changes"]["cumulative"]["attributableNetChangeWon"],2690001809)
        self.assertEqual(silicon["changes"]["quarter"]["totalNetChangeWon"],-49602843847)
        detail=silicon["financeDetails"]["current"]
        self.assertEqual(detail["netGroupsWon"]["foreignExchange"],-35592767519)
        self.assertEqual(detail["netGroupsWon"]["derivatives"],-6088064282)
        self.assertEqual(sum(detail["netGroupsWon"].values()),-45752595858)
        self.assertFalse(detail["hedgeAttributionVerified"])
        self.assertEqual(silicon["financeDetails"]["comparative"]["netGroupsWon"]["financialAssetValuation"],-7500000000)
        pro=s["20261113000134"]["financeDetails"]["current"]
        self.assertEqual(pro["netGroupsWon"]["reportedFairValueAssetSource"],23354179000)
        self.assertNotIn("financialAssetValuation",pro["netGroupsWon"])
        self.assertEqual(pro["roundingResidualWon"],602)

    def test_direct_partial_tax_and_attribution_not_zero(self):
        s=profit.seeds();p=s["20261112000058"]
        self.assertEqual(p["comparisonState"],"directPartial")
        self.assertEqual({v["field"] for v in p["directUnprintedFields"]},{"taxExpenseWon"})
        old=profit.statement(p["prior"]["statementProof"],p["prior"]["financial"])
        self.assertNotIn("taxExpenseWon",old["current"])
        self.assertEqual(old["current"]["taxArithmeticDifferenceWon"],0)
        self.assertEqual(p["periods"]["comparative"]["taxExpenseWon"],0)
        self.assertEqual(p["changes"]["cumulative"]["taxEffectChangeWon"],-7897427125)
        self.assertEqual(p["changes"]["quarter"]["attributableNetChangeWon"],-488418092)
        san=s["20261116001322"]
        self.assertEqual(san["comparisonState"],"directPartial")
        self.assertEqual({v["field"] for v in san["directUnprintedFields"]},{"attributableNetWon"})
        sam=s["20261113000516"]["periods"]["current"]
        self.assertEqual(sam["taxExpenseWon"],-1506079060)
        sb=s["20261116001659"]
        self.assertEqual(sb["periods"]["comparative"]["discontinuedNetWon"],113119256140)
        self.assertEqual(sb["changes"]["cumulative"]["continuingNetChangeWon"],129721677274)
        self.assertEqual(sb["changes"]["cumulative"]["totalNetChangeWon"],16602421134)

    def test_signs_and_totals_fail_closed(self):
        s=profit.seeds()["20261113000882"];bad=deepcopy(s["current"])
        row=next(x for x in bad["statementProof"] if x["cells"][0]=="기타금융원가(주7,31)")
        row["cells"][2]="67,212,352,703"
        self.assertIsNone(profit.statement(bad["statementProof"],bad["financial"]))
        bad=deepcopy(s["current"])
        row=next(x for p in bad["financeProofs"] for x in p["rows"] if "외환차익(금융수익)" in x["cells"])
        row["cells"][-1]="0"
        self.assertFalse(profit.valid_report(bad))
        bad=deepcopy(s["current"])
        bad["financeProofs"][0]["heading"]["cells"][0]=bad["financeProofs"][0]["heading"]["cells"][0].replace("(연결)","(별도)")
        self.assertFalse(profit.valid_report(bad))

    def test_actual_candidate_bindings_and_read_only_recheck(self):
        p=profit.seeds()["20261113000882"];c=p["current"]["financial"];prior=p["prior"]["financial"]
        def amounts(r,period):
            u=r["income"]["unitWon"]
            return {"salesWon":r["income"]["rows"]["sales"][period]*u,"operatingWon":r["income"]["rows"]["operating"][period]*u}
        facts={"recentReceipt":c["receipt"],"priorPeriodReceipt":prior["receipt"],"scope":"CFS","periodEnd":c["periodEnd"],
               "hasInterim":True,"eventFlags":[],"recent":amounts(c,"current"),"prior":amounts(c,"comparative"),"directPrior":amounts(prior,"current")}
        when=datetime.fromisoformat("2026-12-24T20:43:00+09:00")
        self.assertEqual(profit.build(facts,None,when),p|{"currentOriginalRechecked":False})
        self.assertIsNone(profit.build(facts|{"recent":{}},None,when))
        self.assertIsNone(profit.build(facts,None,datetime.fromisoformat("2026-12-23T20:43:00+09:00")))
        result={"status":"held","executionEligible":False}
        t=thesis.build(result,facts,None,when,engine)
        self.assertEqual(t["profitBridgeStatus"],"observed")
        self.assertNotIn("businessPriceRequirement",t)
        self.assertTrue(any("외환·파생상품" in x for x in t["growthFeasibility"]["nextEvidence"]))
        verify.verify_profit_bridge({"thesisReview":t},"2026-12-24")
        t["profitBridge"]["periods"]["current"]["taxExpenseWon"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified profit bridge"):
            verify.verify_profit_bridge({"thesisReview":t},"2026-12-24")
        t=thesis.build(result,facts|{"eventFlags":[{"receipt":"20261223000001","title":"[기재정정]분기보고서"}]},None,when,engine)
        self.assertEqual(t["profitBridgeStatus"],"newerPeriodicReportPending")
        self.assertNotIn("profitBridge",t)

    def test_historical_coverage_is_not_prediction(self):
        a=json.loads(replay.AUDIT.read_bytes())
        self.assertEqual(len(a["coverage"]),10)
        self.assertEqual(sum(r["directState"]=="directMatched" for r in a["coverage"]),3)
        self.assertEqual(sum(r["directState"]=="directPartial" for r in a["coverage"]),2)
        self.assertFalse(a["independentSample"])
        self.assertEqual(len(a["historicalCases"]),6)
        self.assertEqual([r["case"] for r in a["historicalCases"] if r["base"] and r["exit"]],["skhynix"])


if __name__=="__main__":
    unittest.main()
