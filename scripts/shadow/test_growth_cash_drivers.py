from copy import deepcopy
from datetime import date, datetime
import unittest

import growth_cash_drivers as cash
import growth_thesis_review as thesis
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


class CashDrivers(unittest.TestCase):
    def test_statement_scope_period_and_reconciliation(self):
        blocks = [
            ("heading", ["2-4. 연결현금흐름표"], None),
            ("row", ["제3기 3분기 2026.01.01 부터 2026.09.30 까지"], 1),
            ("row", ["제2기 3분기 2025.01.01 부터 2025.09.30 까지"], 1),
            ("row", ["(단위 : 천원)"], 1),
            ("row", ["", "제3기 3분기", "제2기 3분기"], 2),
            ("row", ["영업활동현금흐름", "70", "80"], 2),
            ("row", ["당기순이익", "100", "80"], 2),
            ("row", ["비현금항목 등의 조정", "10", "10"], 2),
            ("row", ["영업활동으로 인한 자산 부채의 변동", "(35)", "(5)"], 2),
            ("row", ["매출채권의 감소(증가)", "(35)", "(5)"], 2),
            ("row", ["법인세 납부", "(5)", "(5)"], 2),
            ("row", ["투자활동현금흐름", "(10)", "(12)"], 2),
        ]
        end = date(2026,9,30)
        parsed = cash.parse_statement(blocks, "CFS", end)
        self.assertEqual(parsed["unitWon"], 1000)
        self.assertEqual(parsed["statement"]["detail"][0]["current"], -35)
        self.assertIsNone(cash.parse_statement(blocks, "OFS", end))
        self.assertIsNone(cash.parse_statement(blocks, "CFS", date(2026,6,30)))
        bad = deepcopy(blocks)
        bad[5][1][1] = "71"
        self.assertIsNone(cash.parse_statement(bad, "CFS", end))
        bad = deepcopy(blocks)
        bad[4][1][1:] = list(reversed(bad[4][1][1:]))
        self.assertIsNone(cash.parse_statement(bad, "CFS", end))
        bad = deepcopy(blocks)
        bad[9][1][1] = "(34)"
        self.assertNotIn("detail", cash.parse_statement(bad, "CFS", end)["statement"])

    def test_verified_archives_and_cash_drivers(self):
        s = cash.seeds()
        self.assertEqual(len(s), 7)
        for r in s.values():
            self.assertTrue(cash.valid_report(r["current"]))
            self.assertEqual(cash.compare(r["current"], r["prior"]), r)
        self.assertEqual(sum(r["comparisonState"]=="directMatched" for r in s.values()), 3)
        self.assertEqual(sum("assetLiabilityEffectWon" in r["currentAmounts"] for r in s.values()), 5)
        pharma = s["20261113001686"]
        self.assertEqual(pharma["comparisonState"], "directMatched")
        self.assertEqual(pharma["changeWon"]["cfoWon"], -29587095351)
        self.assertEqual(pharma["changeWon"]["assetLiabilityEffectWon"], -35393308141)
        self.assertEqual(pharma["changeWon"]["cfoExcludingAssetLiabilityEffectWon"], 5806212790)
        p = s["20261112000058"]
        self.assertEqual(p["changeWon"]["cfoWon"], 7700924447)
        self.assertEqual(p["changeWon"]["assetLiabilityEffectWon"], -7247491988)
        self.assertEqual(p["changeWon"]["cfoExcludingAssetLiabilityEffectWon"], 14948416435)
        divergent = deepcopy(p["prior"])
        divergent["statement"]["cfo"]["current"] += 1
        divergent["statement"]["financial"][0]["current"] += 1
        self.assertEqual(cash.compare(p["current"],divergent)["comparisonState"], "directMismatch")
        self.assertEqual(cash.compare(p["current"],divergent)["changeWon"], {})
        pr = s["20261113000134"]
        self.assertEqual(pr["changeWon"]["cfoWon"], -4278641105)
        self.assertEqual(pr["currentAmounts"]["namedOperatingCashEffectsWon"]["receivables"], -27996037118)
        hd = s["20261116001343"]
        self.assertEqual(hd["current"]["noteDetail"]["basis"], "reportedAssetLiabilitySubtotal")
        self.assertEqual(hd["currentAmounts"]["namedOperatingCashEffectsWon"]["customerAdvance"], 159191252000)
        sk = s["20261116001715"]
        self.assertEqual(sk["current"]["noteDetail"]["basis"], "generatedCashSubtotal")
        self.assertEqual(sk["currentAmounts"]["namedOperatingCashEffectsWon"]["receivables"], -47437967000000)
        self.assertNotIn("assetLiabilityEffectWon", sk["currentAmounts"])
        self.assertNotIn("assetLiabilityEffectWon", s["20261113000516"]["currentAmounts"])
        bad = deepcopy(hd["current"])
        bad["noteDetail"]["current"]["rows"][0]["amount"] += 1
        self.assertFalse(cash.valid_report(bad))

    def test_receipt_and_publication_revalidation(self):
        p = cash.seeds()["20261112000058"]
        facts = {"recentReceipt":p["current"]["receipt"], "scope":"OFS","periodEnd":"2026-09-30",
                 "priorPeriodReceipt":p["prior"]["receipt"], "hasInterim":True,"eventFlags":[]}
        when = datetime.fromisoformat("2026-12-23T20:43:00+09:00")
        self.assertEqual(cash.build(facts,None,when), p|{"currentOriginalRechecked":False})
        self.assertIsNone(cash.build(facts,None,datetime.fromisoformat("2026-12-22T20:43:00+09:00")))
        self.assertIsNone(cash.build(facts|{"scope":"CFS"},None,when))
        self.assertIsNone(cash.build(facts,{"originalDocuments":{facts["recentReceipt"]:{"zipBase64":"corrupt"}}},when))
        held = {"status":"held","executionEligible":False}
        t = thesis.build(held,facts,None,when,engine)
        self.assertIn("operatingCashDrivers",t)
        self.assertNotIn("businessPriceRequirement",t)
        verify.verify_cash_drivers({"thesisReview":t},"2026-12-23")
        t["operatingCashDrivers"]["changeWon"]["cfoWon"] += 1
        with self.assertRaisesRegex(ValueError,"Unverified operating cash drivers"):
            verify.verify_cash_drivers({"thesisReview":t},"2026-12-23")
        revised = facts | {"eventFlags":[{"receipt":"20261222000001","title":"[기재정정]분기보고서"}]}
        self.assertNotIn("operatingCashDrivers", thesis.build(held,revised,None,when,engine))


if __name__ == "__main__":
    unittest.main()
