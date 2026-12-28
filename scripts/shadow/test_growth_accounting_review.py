import unittest
from copy import deepcopy

import growth_accounting_review as accounting
import growth_normalization_bridge as bridge
import growth_earnings_cash_quality as quality
import growth_momentum as momentum


class AccountingEvidenceTests(unittest.TestCase):
    def test_archived_owner_snapshot_does_not_mix_ytd_or_restated_periods(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        row = self.fixture("196170", "20261116001577")
        market = {"items":[{"code":row["code"], "scope":row["scope"], "recentReceipt":row["recentReceipt"],
                            "annualReceipt":row["summary"]["annualReceipt"]}]}
        data = accounting.read(accounting.SNAPSHOTS)
        company = data["companies"][row["code"]]
        def replay(c):
            with TemporaryDirectory() as tmp, patch.object(accounting, "ROOT", Path(tmp)):
                path=Path(tmp)/"archive.json"
                path.write_text(json.dumps(data | {"companies":{row["code"]:c}}),encoding="utf-8")
                book=accounting.empty()
                cloned=deepcopy(row)
                del cloned["reportedStatementSnapshot"]
                book["records"][accounting.identity(row["code"],row["scope"],row["recentReceipt"])]=cloned
                accounting.put_snapshot_owner(book,market,path)
                return cloned.get("reportedStatementSnapshot",{}).get("value",{})
        p=replay(company)
        self.assertEqual(p["annual"]["ownerWon"],141666024710)
        self.assertEqual(p["singleQuarter"]["ownerWon"],42971017763)
        self.assertEqual(p["ownerWon"],143087194005)
        self.assertFalse(p["originalVerified"])
        self.assertFalse(p["usedForValuation"])
        year=company["annual"][-1]
        for change in ({"fsDiv":"OFS"},{"receipt":"20260323001111"},{"revenue":1},
                       {"ownerNet":year["netIncome"]},{"cumulativeOwnerNet":None}):
            self.assertNotIn("annual",replay(company | {"annual":[year | change]}))
        interim=company["latestInterim"]
        for change in ({"receipt":"20261116000001"},{"revenue":1},{"operatingProfit":1},{"ownerNet":None}):
            self.assertNotIn("singleQuarter",replay(company | {"latestInterim":interim|change}))

    def test_auto_quarter_replays_exact_periods_before_it_can_be_retained(self):
        current = {"salesWon":100, "operatingWon":25}
        prior = {"salesWon":80, "operatingWon":10}
        observed = {"observedOn":"2026-11-17"}
        base = {"scope":"CFS", "recentReceipt":"20261113000134", "periodEnd":"2026-09-30"}
        q = base | {"basis":"reconciledReportedQuarterAndCumulativeApi","priorReceipt":"20251114000077",
                    "usedForValuation":False} | momentum.compare_interim(
                        current, prior, {"salesWon":270, "operatingWon":62}, {"salesWon":185, "operatingWon":28})
        row = dict(base)
        accounting.store_quarter(row, q, observed)
        self.assertEqual(row["quarterCheck"]["value"]["current"], current)
        self.assertEqual(row["quarterCumulative"]["value"]["current"]["salesWon"], 270)
        for update in ({"scope":"OFS"}, {"periodEnd":"2026-06-30"}, {"recentReceipt":"20261113000135"},
                       {"priorReceipt":"20261201000001"}, {"usedForValuation":True},
                       {"latestQuarter":q["latestQuarter"] | {"current":current | {"salesWon":101}}}):
            row = dict(base)
            accounting.store_quarter(row, q | update, observed)
            self.assertNotIn("quarterCheck",row)
            self.assertNotIn("quarterCumulative",row)

    @classmethod
    def setUpClass(cls):
        cls.book = accounting.read(accounting.BOOK)

    def fixture(self, code, receipt, scope="CFS"):
        return self.book["records"][accounting.identity(code, scope, receipt)]

    def test_seed_facts_revalidate_and_cannot_clear_execution(self):
        r = self.fixture("039200", "20261113001110")
        p = r["reportedApi"]["value"]
        self.assertEqual(p["periods"]["recent"]["ownerWon"], 16020014116)
        b = accounting.empty()
        accounting.put_facts(b, "039200", p, {"observedOn": p["observedOn"]})
        self.assertEqual(b["records"]["039200:CFS:20261113001110"]["reportedApi"]["value"], p)
        accounting.put_facts(b, "000001", p | {"usedForValuation": True}, {"observedOn": p["observedOn"]})
        self.assertEqual(len(b["records"]), 1)

    def test_missing_spend_is_not_zero_and_negative_cash_bound_is_explicit(self):
        self.assertIsNone(accounting.post({"cfoWon": -20, "tangibleSpendWon": 12, "intangibleSpendWon": 0}))
        self.assertEqual(accounting.post({"cfoWon": -20, "tangibleSpendWon": 12, "intangibleSpendWon": 0, "leaseSpendWon": 3}), -35)
        r = self.fixture("025560", "20261113000612")
        partial = {k: r[k] for k in ("code", "scope", "recentReceipt", "kindReview")}
        c = accounting.summarize(partial, {})["cash"]["recent"]
        self.assertIsNone(c["matchedPostInvestmentWon"])
        self.assertEqual(c["upperBoundWon"], -19133258561)
        self.assertEqual(c["upperBoundBasis"], "kindTangibleOnly")

    def test_pamcell_historical_adjustment_and_cash_decline_are_not_approval(self):
        s = self.fixture("005690", "20261112000058", "OFS")["summary"]
        n = s["historicalAdjustment"]
        self.assertFalse(n["currentApproval"])
        self.assertEqual(n["periods"]["recent"]["adjustedOwnerWon"], 30246295888)
        self.assertEqual(n["periods"]["recent"]["stressedCashWon"], 8806109850)
        self.assertLess(s["matchedCashChangeWon"], 0)
        self.assertFalse(s["usedForValuation"])

    def test_original_cash_is_distinct_from_api_and_cash_trend(self):
        s = self.fixture("080220", "20261113000183")["summary"]
        self.assertTrue(s["directCashComparison"])
        self.assertLess(s["cash"]["recent"]["matchedPostInvestmentWon"], -105_000_000_000)
        self.assertGreater(s["reported"]["recent"]["operatingWon"], 348_000_000_000)
        self.assertIsNone(s["historicalAdjustment"])
        s = self.fixture("214450", "20261113001686")["summary"]
        c = s["cash"]["recent"]
        self.assertGreater(c["matchedPostInvestmentWon"] if c["matchedPostInvestmentWon"] is not None else c["apiPostInvestmentWon"], 45_000_000_000)

    def test_no_records_for_different_scope_or_receipt(self):
        self.assertNotIn("005690:CFS:20261112000058", self.book["records"])
        self.assertIsNone(accounting.record(accounting.empty(), "005690", "OFS", "20261224000100", "2026-09-30", "2026-12-24"))

    def test_durable_book_summaries_are_reproducible(self):
        self.assertFalse(self.book["executionEnabled"])
        self.assertFalse(self.book["usedForValuation"])
        for key, row in self.book["records"].items():
            self.assertEqual(key, accounting.identity(row["code"], row["scope"], row["recentReceipt"]))
            self.assertFalse(row["usedForValuation"])
            self.assertEqual(row["summary"], accounting.summarize(row, self.book["annualCash"], row["summary"]["annualReceipt"]))
            self.assertNotIn("reviewCeilingWon", row["summary"])

    def test_alteogen_snapshot_binds_cumulative_owner_not_quarter_or_total(self):
        r = self.fixture("196170", "20261116001577")
        p = r["reportedStatementSnapshot"]["value"]
        self.assertEqual(p["ownerWon"], 143087194005)
        self.assertEqual(p["priorAsFiledOwnerWon"], 72427694045)
        self.assertFalse(p["originalVerified"])
        self.assertFalse(p["usedForValuation"])
        self.assertIsNone(r["summary"]["historicalAdjustment"])
        b = accounting.empty()
        accounting.put_snapshot_owner(b, {"items": [{"code": "196170", "scope": "OFS", "recentReceipt": p["receipt"]}]}, accounting.SNAPSHOTS)
        self.assertFalse(b["records"])

    def test_protek_reconciles_tax_scope_and_only_adjusts_separate_net(self):
        seed = accounting.read(bridge.SEED)
        p = bridge.protek(seed)
        self.assertEqual(p["scopes"]["CFS"]["priorPeriodTaxExpenseEffectWon"], -87342000)
        self.assertEqual(p["scopes"]["OFS"]["standaloneNetWithoutPriorPeriodTaxWon"], 56182931110)
        self.assertNotIn("standaloneNetWithoutPriorPeriodTaxWon", p["scopes"]["CFS"])
        self.assertFalse(p["consolidatedOwnerAdjustmentVerified"])
        self.assertFalse(p["normalizationVerified"])
        wrong = deepcopy(seed)
        wrong["OFS"]["taxNote"]["rows"][1]["cells"][1] = "1"
        self.assertIsNone(bridge.protek(wrong))
        self.assertIsNone(bridge.protek(dict(seed, OFS=seed["CFS"])))

    def test_signed_tax_cash_comparison_and_original_only_cash(self):
        tax = bridge.tax_cash(-1506079060, -1189244870, "originalStatement", "originalAndApi")
        self.assertEqual(tax["expenseLessPaidWon"], -316834190)
        self.assertIsNone(bridge.tax_cash(0, None, "originalStatement", "reportedApi"))
        r = self.fixture("053610", "20261113000134")
        row = {k:r[k] for k in ("code", "scope", "recentReceipt", "cashOriginalReplay", "reportedApi")}
        c = accounting.summarize(row, {})["cash"]["recent"]
        self.assertEqual(c["originalReplayPostInvestmentWon"], 1769688619)
        # If the complete API row is not present, do not call the original a cross-check.
        self.assertEqual(c["matchedPostInvestmentWon"] is not None, accounting.post(c["apiAmounts"]) is not None)
        p = deepcopy(r["cashOriginalReplay"]["value"])
        p["rows"]["leaseSpendWon"]["won"] = 0
        self.assertIsNone(bridge.validate_cash_original(r["recentReceipt"], p))

    def test_hynix_cash_statement_reconciles_without_promoting_profit(self):
        r = self.fixture("000660", "20261116001715")
        self.assertEqual(r["summary"]["cash"]["recent"]["matchedPostInvestmentWon"], 113251145000000)
        self.assertIsNone(r["summary"]["historicalAdjustment"])

    def test_reconciled_statement_needs_same_scope_same_document_and_exact_api_amount(self):
        for code, receipt, expected in [("214450", "20261113001686", 45556314782), ("071970", "20261116001343", 156373334000)]:
            row = deepcopy(self.fixture(code, receipt))
            original = row["cashDrivers"]["value"]
            cash = accounting.summarize(row, {})["cash"]["recent"]
            self.assertTrue(cash["cfoStatementReconciled"])
            self.assertEqual(cash["matchedPostInvestmentWon"], expected)
            for k, value in (("documentSha256", "0"*64), ("scope", "OFS"), ("receipt","20261115000001"), ("periodEnd","2026-06-30")):
                bad = deepcopy(row)
                bad["cashDrivers"]["value"][k] = value
                self.assertIsNone(accounting.summarize(bad, {})["cash"]["recent"]["matchedPostInvestmentWon"])
            original["currentAmounts"]["cfoWon"] += 1
            self.assertIsNone(accounting.summarize(row, {})["cash"]["recent"]["matchedPostInvestmentWon"])
        pharma = self.fixture("214450", "20261113001686")["summary"]
        self.assertTrue(pharma["directCashComparison"])
        self.assertEqual(pharma["matchedCashChangeWon"], -46374616878)
        self.assertIsNone(pharma["matchedTrailingCashWon"])
        engine = self.fixture("071970", "20261116001343")["summary"]
        self.assertFalse(engine["directCashComparison"])
        self.assertEqual(engine["earningsCashQuality"]["comparison"], "reconcilePrior")
        self.assertNotIn("changeWon", engine["earningsCashQuality"])

    def test_conflicting_tax_direction_withholds_gap_not_cash_or_tax_expense(self):
        r = self.fixture("483650", "20261116000110")
        s = r["summary"]
        self.assertTrue(s["taxPaymentConflict"])
        self.assertIsNone(s["taxCashDifference"])
        self.assertEqual(s["earningsCashQuality"]["afterTax"]["taxExpenseWon"], 29047628608)
        self.assertEqual(s["cash"]["recent"]["matchedPostInvestmentWon"], 98063948195)

    def test_total_cash_conversion_uses_matching_group_denominator_and_signed_minority(self):
        r = self.fixture("053610", "20261113000134")
        q = r["summary"]["earningsCashQuality"]
        self.assertEqual(q["afterTax"]["wholeNetWon"], 64439972038)
        self.assertEqual(q["afterTax"]["minorityWon"], -181296557)
        self.assertEqual(q["operatingCashToNetBps"], 2019)
        self.assertEqual(sum(q["ownerChangeDriversWon"].values()), q["ownerChangeWon"])
        self.assertTrue(q["operatingUpCashDown"])
        self.assertFalse(q["normalizedVerified"])
        self.assertFalse(q["usedForValuation"])
        self.assertIsNone(quality.attribution(q["afterTax"], "OFS"))
        self.assertIsNone(quality.attribution(q["afterTax"] | {"taxExpenseWon": 1}, "CFS"))
        self.assertIsNone(quality.attribution(q["afterTax"] | {"minorityWon": None}, "CFS"))
        self.assertIsNone(quality.attribution(q["afterTax"] | {"minorityWon": False}, "CFS"))
        altered = deepcopy(r)
        altered["kindReview"]["value"]["periods"]["recent"]["cfoWon"] += 1
        self.assertIsNone(accounting.summarize(altered, {})["earningsCashQuality"])

    def test_incomplete_outflows_and_nonpositive_net_have_no_conversion_multiple(self):
        r = self.fixture("098120", "20261116002180")
        q = r["summary"]["earningsCashQuality"]
        self.assertTrue(q["operatingUpCashDown"])
        self.assertNotIn("postCashToNetBps", q)
        c = deepcopy(r["kindReview"]["value"])
        c["periods"]["recent"].update(pretaxWon=0, taxExpenseWon=0, ownerWon=0, minorityWon=0)
        sample = {k:r[k] for k in ("code", "scope", "recentReceipt", "kindReview")}
        sample["kindReview"] = {"value": c}
        s = accounting.summarize(sample,{})["earningsCashQuality"]
        self.assertEqual(s["afterTax"]["wholeNetWon"], 0)
        self.assertNotIn("operatingCashToNetBps", s)
        self.assertNotIn("postCashToNetBps", s)

    def test_new_daily_packet_works_without_local_backfill_and_needs_direct_comparative(self):
        r = self.fixture("000660", "20261116001715")
        row = {k:deepcopy(r[k]) for k in ("code", "scope", "periodEnd", "recentReceipt", "reportedApi", "profitBridge")}
        s = accounting.summarize(row, {})["earningsCashQuality"]
        self.assertEqual(s["basis"], "reportedDartRows")
        self.assertEqual(s["comparison"], "directPriorApi")
        self.assertEqual(s["afterTax"]["wholeNetWon"], 174044095000000)
        self.assertNotIn("ownerChangeDriversWon", s)
        row["reportedApi"]["value"]["directPriorMatchedFields"].remove("cfoWon")
        s = accounting.summarize(row, {})["earningsCashQuality"]
        self.assertEqual(s["comparison"], "reconcilePrior")
        self.assertNotIn("operatingUpCashDown", s)
        row["profitBridge"]["value"]["periods"]["current"]["totalNetWon"] += 1
        self.assertNotIn("afterTax", accounting.summarize(row, {})["earningsCashQuality"])
        row["reportedApi"]["value"]["scope"] = "OFS"
        self.assertIsNone(accounting.summarize(row, {})["earningsCashQuality"])

    def test_decline_drivers_require_original_direct_match_and_signed_roll_forward(self):
        r = deepcopy(self.fixture("214450", "20261113001686"))
        s = r["summary"]["earningsCashQuality"]
        self.assertEqual(s["operatingCashDriversWon"]["assetLiabilityEffectWon"], -35393308141)
        self.assertEqual(sum(s["operatingCashDriversWon"].values()), s["changeWon"]["cfoWon"])
        r["cashDrivers"]["value"]["changeWon"]["assetLiabilityEffectWon"] += 1
        self.assertNotIn("operatingCashDriversWon", accounting.summarize(r,{})["earningsCashQuality"])
        r["cashDrivers"]["value"]["comparisonState"] = "directMismatch"
        self.assertFalse(accounting.summarize(r,{})["directCashComparison"])


if __name__ == "__main__":
    unittest.main()
