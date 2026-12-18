from copy import deepcopy
import json
import unittest

import growth_earnings_capital_interpretation as i
import growth_evidence_ledger as ledger
import growth_review_prices as prices
import replay_growth_earnings_capital as replay
from test_build_growth_paper_evidence import original


END = "2026-09-30"
RECEIPT = "20261113000301"
AS_OF = "2026-12-17"


def heading(text):
    return ("heading", [text], None)


def rows(values, table=1):
    return [("row", row, table) for row in values]


def current_disposal():
    return [heading("연결재무제표 주석"), heading("24. 기타영업외이익과 기타영업외비용 (연결)")] + rows([
        ["당분기", "(단위 : 천원)"], ["구분", "3개월", "누적"],
        ["유형자산처분이익", "6,451", "6,451"], ["유형자산처분손실", "8,801", "8,801"]])


def vm_stock_bridge():
    return [heading("4. 주식의 총수 등")] + rows([
        ["(기준일 :", "2026년 09월 30일", ")", "(단위 : 주)"],
        ["구분", "보통주식", "기타주식", "합계", "비고"],
        ["Ⅳ. 발행주식의 총수(Ⅱ-Ⅲ)", "26,556,065", "-", "26,556,065", "-"]], 1) + [
        heading("연결재무제표 주석"), heading("10. 자본금과 주식발행초과금 (연결)")] + rows([
        ["구분", "유통보통 주식수", "보통주 자본금", "주식발행초과금"],
        ["2026년 1월 1일", "24,411,695", "10", "10"],
        ["전환상환우선주 보통주 전환", "1,554,770", "10", "10"],
        ["주식매입선택권 행사", "589,600", "10", "10"],
        ["2026년 9월 30일", "26,556,065", "10", "10"]], 2)


def facts(common=None):
    f = {"scope": "CFS", "hasInterim": True, "periodEnd": END, "recentReceipt": RECEIPT}
    if common is not None:
        f["reportedShares"] = {"commonIssuedShares": common}
    return f


class InterpretDart(unittest.TestCase):
    def test_disposal_rows_are_pretax_and_missing_side_is_not_zero(self):
        result = i.interpret_original(current_disposal(), facts(), "회사", pretax=89_965_198_782)["earnings"]
        pair = result["groups"]["tangibleDisposal"]
        self.assertEqual(pair["reportedNetPretaxWon"], -2_350_000)
        self.assertEqual(pair["entries"]["gain"]["reportedEffectWon"], 6_451_000)
        self.assertEqual(pair["entries"]["loss"]["reportedEffectWon"], -8_801_000)
        self.assertIsNone(pair["afterTaxOwnerAdjustmentWon"])
        self.assertFalse(result["usedForValuation"])
        partial = i.interpret_original(current_disposal()[:-1], facts(), "회사")["earnings"]["groups"]["tangibleDisposal"]
        self.assertIsNone(partial["reportedNetPretaxWon"])
        duplicate = i.interpret_original(current_disposal() + [current_disposal()[-2]], facts(), "회사")["earnings"]
        self.assertNotIn("gain", duplicate["groups"]["tangibleDisposal"]["entries"])
        self.assertEqual(len(duplicate["unclassifiedDurationOrSign"]), 2)

    def test_wide_table_uses_current_cumulative_not_quarter_or_prior(self):
        blocks = [heading("연결재무제표 주석"), heading("33. 금융수익 및 금융비용 (연결)")] + rows([
            ["(단위 : 천원)"], ["구분", "당분기", "전분기"], ["직전3개월", "누적", "직전3개월", "누적"],
            ["파생상품평가이익", "-", "296,643", "9", "999,999"],
            ["파생상품평가손실", "-", "1,269,755", "0", "0"]])
        got = i.interpret_original(blocks, facts(), "회사")["earnings"]["groups"]["derivativeValuation"]
        self.assertEqual(got["reportedNetPretaxWon"], -973_112_000)
        self.assertEqual(got["treatment"], "hedgeAndAttributionNeeded")
        self.assertNotIn("earnings", i.interpret_original(blocks[:2] + blocks[3:], facts(), "회사"))
        self.assertNotIn("earnings", i.interpret_original(blocks, facts() | {"scope": "OFS"}, "회사"))

    def test_share_bridge_excludes_completed_movements_but_detects_later_count_gap(self):
        out = i.interpret_original(vm_stock_bridge(), facts(), "브이엠", 26_586_065)["dilution"]["shareBridge"]
        self.assertEqual((out["convertedCommonShares"], out["exercisedOptionShares"], out["closingCommonShares"]),
                         (1_554_770, 589_600, 26_556_065))
        self.assertEqual(out["additionalSharesForCompletedChanges"], 0)
        self.assertEqual(out["listedMinusPeriodCommon"], 30_000)
        self.assertFalse(out["latestShareBasisVerified"])
        self.assertNotIn("dilution", i.interpret_original(vm_stock_bridge(), facts(26_556_066), "브이엠"))
        unknown = vm_stock_bridge()
        unknown.insert(-1, ("row", ["기타 증자", "0", "10", "10"], 2))
        self.assertNotIn("dilution", i.interpret_original(unknown, facts(), "브이엠"))
        self.assertNotIn("dilution", i.interpret_original(vm_stock_bridge()[:1]+vm_stock_bridge()[2:], facts(), "브이엠"))

    def test_parent_option_columns_and_eps_text_are_period_observations(self):
        blocks = [heading("연결재무제표 주석"), heading("23. 주식기준보상 (연결)")] + rows([
            ["당분기"], ["구분", "와이즈버즈", "한국정보인증"],
            ["구분", "주식선택권 수량", "행사가격", "주식선택권 수량", "행사가격"],
            ["분기말", "161,138", "10", "34,473", "20"]]) + [heading("27. 주당이익 (연결)"),
            ("text", ["당기와 전기 중 희석증권을 보유하지 않으므로 희석주당이익을 별도 표시하지 않았습니다."], None)]
        out = i.interpret_original(blocks, facts(), "한국정보인증")["dilution"]
        self.assertEqual((out["options"]["parentOptions"], out["options"]["otherIssuerOptions"]), (34473, 161138))
        self.assertFalse(out["options"]["settlementAndCurrentBalanceVerified"])
        self.assertFalse(out["periodStatement"]["currentDilutionVerified"])
        self.assertTrue(out["periodStatement"]["potentialInstrumentAlsoReported"])
        self.assertNotIn("options", i.interpret_original(blocks, facts(), "다른회사")["dilution"])

    def test_live_evidence_path_preserves_held_status(self):
        blocks = current_disposal()
        body = "<TITLE>연결재무제표 주석</TITLE><TITLE>24. 기타영업외이익과 기타영업외비용 (연결)</TITLE><TABLE>" + "".join(
            "<TR>" + "".join(f"<TD>{c}</TD>" for c in v) + "</TR>" for kind, v, _ in blocks if kind == "row") + "</TABLE>"
        got = ledger.build(AS_OF, prices.held(["issuerReviewMissing"]), facts(), issuer_name="회사",
                           raw={"originalDocuments": {RECEIPT: original(RECEIPT, body)}})
        self.assertEqual(got["valuationStatus"], "held")
        self.assertFalse(got["changesValuationRules"])
        e = got["topics"]["earnings"]["interpretation"]
        self.assertFalse(e["usedForValuation"])
        self.assertEqual(e["groups"]["tangibleDisposal"]["reportedNetPretaxWon"], -2_350_000)

    def test_replay_frozen_sections_and_do_not_reprice(self):
        archived, outside = (json.loads(p.read_bytes()) for p in (replay.ARCHIVE, replay.OUTSIDE))
        vm = {"comparisonGaps": {"scope": "CFS", "periodEnd": END,
              "shareBasis": {"receipt": RECEIPT, "verifiedListed": 26_586_065}}, "receiptBasis": {"recent": {"receipt": RECEIPT}}}
        daily = {"schema": 1, "mode": "dailyCollection", "executionEnabled": False, "asOf": AS_OF,
                 "companies": {"089970": {"discovery": {"automaticReview": vm}}}}
        report = replay.replay(archived, outside, daily)
        self.assertFalse(report["changesValuation"])
        self.assertEqual((report["earningsCompanyCount"], report["dilutionCompanyCount"]), (5, 6))
        self.assertEqual(report["companies"]["089970"]["dilution"]["shareBridge"]["listedMinusPeriodCommon"], 30_000)
        self.assertEqual(report["companies"]["083650"]["earnings"]["groups"]["derivativeValuation"]["grossGainPctOfReportedPretax"], 31.3)
        terms = report["companies"]["131290"]["dilution"]["instruments"]
        self.assertEqual([(t["reportedConvertibleShares"], t["parentShareTreatment"]) for t in terms],
                         [(418999, "currentTermsUnverified"), (509519, "excludeOtherIssuer")])
        changed = deepcopy(archived)
        changed["companies"]["089970"]["capital"]["shareBridge"]["closing"]["value"] += 30_000
        self.assertNotIn("089970", replay.replay(changed, outside, daily)["companies"])


if __name__ == "__main__":
    unittest.main()
