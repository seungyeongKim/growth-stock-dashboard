from copy import deepcopy
import unittest

import growth_business_evidence as business
import growth_review_prices as prices
import growth_thesis_review as thesis
import verify_growth_publication as verifier
from test_build_growth_paper_evidence import OBSERVED, engine, original, bundle, listed
from test_growth_review_prices import fixture
from test_run_growth_paper import POLICY


def tr(*cells):
    return "<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"


def business_xml(*, estimate=True, amount="900", invalid_unit=False, confidential=False):
    capacity = ("<P>2026년 3분기 생산능력 (단위 : 시간)</P><TABLE>" +
                tr("사업부문", "가동가능시간", "실제가동시간", "평균가동률") + tr("합계", "100", "85", "85%") + "</TABLE>")
    order = "<P>라. 수주상황</P>"
    if confidential:
        order += "<P>주요 고객사와 장기공급 계약을 체결하고 있습니다.</P><P>계약 총액과 기간은 영업비밀로 기재를 생략합니다.</P>"
    else:
        order += ("<P>(단위 : " + ("천USD" if invalid_unit else "천EA, 백만원") + ")</P><TABLE>" +
                  tr("품목", "수주일자", "납기", "수주총액", "기납품액", "수주잔고") +
                  tr("수량", "금액", "수량", "금액", "수량", "금액") +
                  tr("합계", "100", "1300", "40", "400", "60", amount) + "</TABLE>")
        if estimate:
            order += "<P>2029년까지 납품예상수량에 평균단가를 적용하여 추정하였으며 납품 수량은 변동될 수 있습니다.</P>"
    return ("<TITLE>II. 사업의 내용</TITLE><TITLE>3. 원재료 및 생산설비</TITLE>" + capacity +
            "<TITLE>4. 매출 및 수주상황</TITLE>" + order + "<TITLE>III. 재무에 관한 사항</TITLE>")


class BusinessEvidence(unittest.TestCase):
    def setUp(self):
        _, _, self.facts, review = fixture()
        self.receipt = self.facts["recentReceipt"]
        self.result = prices.evaluate(self.facts, review, {"closeWon": 8000, "listedShares": 1200}, OBSERVED, POLICY, engine)

    def capture(self, **kw):
        return {"originalDocuments": {self.receipt: original(self.receipt, business_xml(**kw))}}

    def extract(self, **kw):
        return business.from_original(self.capture(**kw), self.receipt, self.facts["scope"], self.facts["periodEnd"], OBSERVED.date().isoformat())

    def test_estimated_backlog_and_hours_never_become_sales_coverage(self):
        report = self.extract()
        self.assertEqual(report["orders"]["state"], "estimatedDemandBacklog")
        self.assertEqual(report["orders"]["estimateThroughYear"], 2029)
        self.assertEqual(report["orders"]["tables"][0]["reportedBacklogWon"], 900_000_000)
        self.assertFalse(report["orders"]["firmCommitmentVerified"])
        self.assertFalse(report["forecastRevenueVerified"])
        self.assertEqual(report["capacity"][0]["physicalHeadroomPct"], 17.65)
        self.assertFalse(report["capacity"][0]["salesCapacityVerified"])

    def test_omitted_and_malformed_numbers_are_not_zero_or_confirmed(self):
        report = self.extract(confidential=True)
        self.assertEqual(report["orders"]["state"], "contractTermsNotDisclosed")
        self.assertEqual(report["orders"]["tables"], [])
        self.assertEqual(self.extract(estimate=False)["orders"]["state"], "reportedBacklogCommitmentUnverified")
        self.assertEqual(self.extract(amount="901")["orders"]["tables"], [])
        self.assertEqual(self.extract(invalid_unit=True)["orders"]["tables"], [])
        missing = business.from_original({}, self.receipt, self.facts["scope"], self.facts["periodEnd"], OBSERVED.date().isoformat())
        self.assertEqual(missing["state"], "originalNotCollected")
        raw = self.capture()
        raw["originalDocuments"][self.receipt]["archiveSha256"] = "0" * 64
        self.assertEqual(business.from_original(raw, self.receipt, self.facts["scope"], self.facts["periodEnd"], OBSERVED.date().isoformat())["state"], "originalUnavailable")

    def test_compare_requirements_only_for_approved_and_same_period_basis(self):
        data = thesis.build(self.result, self.facts, None, OBSERVED, engine, raw=self.capture())
        assessment = data["growthFeasibility"]
        self.assertEqual(assessment["state"], "forwardRevenueEvidenceInsufficient")
        self.assertFalse(assessment["annualSalesCoverageVerified"])
        self.assertEqual([x["multiple"] for x in assessment["requiredGrowthScenarios"]], [12, 15])
        self.assertEqual(assessment["orderEvidenceState"], "estimatedDemandBacklog")
        held = thesis.build(prices.held(["issuerReviewMissing"]), self.facts, None, OBSERVED, engine, raw=self.capture())
        self.assertEqual(held["growthFeasibility"]["state"], "valuationBasisPending")
        self.assertNotIn("requiredGrowthScenarios", held["growthFeasibility"])
        self.assertNotIn("businessPriceRequirement", held)
        verifier.verify_business_feasibility({"status": "held", "thesisReview": held})
        held["growthFeasibility"]["annualSalesCoverageVerified"] = True
        with self.assertRaisesRegex(ValueError, "Unverified business feasibility"):
            verifier.verify_business_feasibility({"status": "held", "thesisReview": held})
        changed = deepcopy(self.facts)
        changed["eventFlags"] = [{"receipt": "20261129000001", "title": "[기재정정]분기보고서"}]
        self.assertNotIn("businessFilingEvidence", thesis.build(self.result, changed, None, OBSERVED, engine, raw=self.capture()))

    def test_business_notice_does_not_become_a_capital_event(self):
        raw = bundle()
        page = raw["events"][0]
        page["list"].append(listed("20261129000001", "단일판매ㆍ공급계약체결"))
        page["total_count"] += 1
        r = page["list"][0]
        common = (raw["events"], r["corp_code"], OBSERVED.strftime("%Y%m%d"), r["rcept_no"])
        self.assertEqual(engine.filings.event_coverage(*common), [])
        self.assertEqual(len(engine.filings.event_coverage(*common, all_titles=True)), 2)

    def test_retains_only_same_receipt_business_evidence_and_explicitly_marks_old_capture(self):
        first = self.extract()
        missing = {"state": "originalNotCollected", "receipt": self.receipt}
        held = business.retain(first, missing, self.facts, "2026-12-22")
        self.assertTrue(held["carriedForward"])
        self.assertEqual(held["capturedOn"], OBSERVED.date().isoformat())
        self.assertEqual(held["currentOriginalState"], "originalNotCollected")
        self.assertEqual(held["orders"], first["orders"])
        self.assertEqual(business.retain(first, missing, self.facts | {"recentReceipt": "20261129000001"}, "2026-12-22"), missing)

    def test_backlog_rollforward_excludes_assumption_that_net_additions_are_firm_orders(self):
        extra = ("<TITLE>II. 사업의 내용</TITLE><TITLE>3. 원재료 및 생산설비</TITLE>"
                 "<P>생산 가동률(당분기)</P><TABLE>" + tr("회사", "품목", "생산능력", "생산실적", "가동률") +
                 tr("본사", "엔진", "1,050천BHP", "1,064천BHP", "101.3%") + "</TABLE>"
                 "<P>진행 중인 투자 [기준일 : 2026년 09월 30일] (단위 : 억원)</P><TABLE>" +
                 tr("사업부문", "회사", "구분", "투자기간", "투자대상자산", "투자효과", "총투자액", "기투자액(당분기분)", "향후투자액") +
                 tr("엔진", "본사", "생산설비", "'25.06~'27.06", "기계장치", "생산능력증가", "855", "190(160)", "665") +
                 tr("합 계", "855", "190(160)", "665") + "</TABLE><TITLE>4. 매출 및 수주상황</TITLE>"
                 "<P>마. 수주상황(당분기)</P><P>(단위 : 백만원)</P><TABLE>" +
                 tr("품목", "수주일자", "납기", "기초수주잔액", "신규증감", "기납품액", "기말수주잔고") +
                 tr("수량", "금액", "수량", "금액", "수량", "금액", "수량", "금액") +
                 tr("합 계", "-", "1,127,743", "-", "1,053,751", "-", "-450,370", "-", "1,731,124") +
                 "</TABLE><P>주) 환율 변동 및 계약 금액 변경에 따른 증감액을 포함합니다.</P><TITLE>III. 재무에 관한 사항</TITLE>")
        raw = {"originalDocuments": {self.receipt: original(self.receipt, extra)}}
        out = business.from_original(raw, self.receipt, self.facts["scope"], self.facts["periodEnd"], OBSERVED.date().isoformat())
        order = out["orders"]["tables"][0]
        self.assertEqual(order["reportedBacklogWon"], 1_731_124_000_000)
        self.assertFalse(order["newFirmOrdersVerified"])
        self.assertTrue(out["capacity"][0]["aboveRatedCapacity"])
        self.assertEqual(out["capacity"][0]["physicalHeadroomPct"], 0)
        plan = out["investmentPlans"][0]
        self.assertEqual(plan["reportedRemainingInvestmentWon"], 66_500_000_000)
        self.assertFalse(plan["completionVerified"])

    def test_sales_mix_requires_reported_total_and_direct_prior_match(self):
        receipt, prior = self.receipt, self.facts["priorPeriodReceipt"]
        def xml(a, b):
            return ("<TITLE>II. 사업의 내용</TITLE><TITLE>4. 매출 및 수주상황</TITLE><P>매출실적 (단위 : 백만원)</P><TABLE>" +
                    tr("매출유형", "품목", "제59기3분기", "제58기", "제57기") + tr("제품", "주력", str(a), "99", "88") +
                    tr("기타", "기타", str(b), "20", "10") + tr("합계", str(a+b), "119", "98") + "</TABLE><TITLE>III. 재무에 관한 사항</TITLE>")
        raw = {"originalDocuments": {receipt: original(receipt, xml(90, 70)), prior: original(prior, xml(60, 60))}}
        facts = deepcopy(self.facts)
        facts["recent"]["salesWon"] = 160_000_000
        facts["prior"]["salesWon"] = facts["directPrior"]["salesWon"] = 120_000_000
        data = business.from_original(raw, receipt, facts["scope"], facts["periodEnd"], OBSERVED.date().isoformat(), sales_won=160_000_000)
        self.assertEqual(data["salesMix"]["parts"][0]["sharePct"], 56.25)
        comp = business.compare_sales_mix(raw, facts, data, OBSERVED.date().isoformat())
        self.assertEqual(comp["parts"][1]["changeWon"], 30_000_000)
        self.assertFalse(comp["sameBusinessCompositionVerified"])
        self.assertNotIn("salesMix", business.from_original(raw, receipt, facts["scope"], facts["periodEnd"], OBSERVED.date().isoformat(), sales_won=165_000_000))
        facts["directPrior"]["salesWon"] += 1
        self.assertIsNone(business.compare_sales_mix(raw, facts, data, OBSERVED.date().isoformat()))

    def test_unchanged_mix_is_a_condition_not_a_forecast(self):
        t = thesis.build(self.result, self.facts, None, OBSERVED, engine)
        evidence = {"salesMix": {"futureSalesVerified": False, "reportedTotalSalesWon": 1000,
                                 "parts": [{"label": "A", "reportedSalesWon": 800, "sharePct": 80},
                                           {"label": "B", "reportedSalesWon": 200, "sharePct": 20}]}}
        a = business.assess(t, evidence)
        self.assertFalse(a["forecastVerified"])
        for r, req in zip(a["requiredGrowthScenarios"], t["businessPriceRequirement"]["rows"], strict=True):
            self.assertEqual(r["unchangedMixRequirement"]["requiredTerminalPrimarySalesWon"], (req["requiredTerminalSalesAtSameConversionWon"]*800+999)//1000)
            self.assertFalse(r["unchangedMixRequirement"]["futureMixVerified"])


if __name__ == "__main__":
    unittest.main()
