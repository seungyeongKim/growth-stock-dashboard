import unittest

import growth_accounting_review as accounting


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


if __name__ == "__main__":
    unittest.main()
