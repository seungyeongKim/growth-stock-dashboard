import unittest
from copy import deepcopy

import growth_accounting_review as accounting
import growth_normalization_bridge as bridge


class AccountingEvidenceTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
