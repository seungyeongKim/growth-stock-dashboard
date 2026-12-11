import unittest

import growth_value_adjustments as value
from test_run_growth_paper import ANNUAL, POLICY, RECEIPT


SRC = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261113000123"
OTHER = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261113000124"
PRIOR = "20251114000111"


def facts():
    return {"annual": {"ownerWon": 25_000_000}, "ttm": {"ownerWon": 28_000_000}, "hasInterim": True,
            "annualReceipt": ANNUAL, "recentReceipt": RECEIPT, "priorPeriodReceipt": PRIOR,
            "reportedShares": {"allIssuedSharesFloor": 1200}}


def note(fid, source=SRC):
    return {"id": fid, "source": source, "requiresResolution": True}


def removal(source):
    return {"kind": "nonRecurring", "basis": "afterTaxAttributableKRW", "basisExplanation": "synthetic bridge",
            "removeOwnerEarningsWon": {"annual": 5_000_000, "recent": 2_000_000, "prior": 4_000_000},
            "periodReceipts": {"annual": ANNUAL, "recent": RECEIPT, "prior": PRIOR}, "sources": source}


def capital(src=SRC, shares=100, price=10_000, cash=1_000_000):
    return {"kind": "convertibleBond", "outstandingBalanceVerified": True, "incrementalShares": shares, "receiptBasis": RECEIPT,
            "sources": [src], "outstandingPrincipalWon": shares*price, "verifiedMinimumConversionPriceWon": price,
            "fullCashSettlementWon": cash}


def assumptions():
    return {"lowPER": 10, "highPER": 14, "lowGrowthBps": 0, "highGrowthBps": 500}


class ValuationAdjustments(unittest.TestCase):
    def test_earnings_are_counted_once_when_two_notes_reference_same_effect(self):
        options = {"normalizedEarningsWon": 24_000_000, "noteResolutions": {
            fid: {"treatment": "removedFromNormalizedEarnings", "effectId": "one-effect"} for fid in ("x", "y")},
            "ownerEarningsEffects": {"one-effect": removal([SRC, OTHER])}}
        out = value.earnings_bridge(facts(), options, [note("x"), note("y", OTHER)])
        self.assertEqual(out["reductionsOwnerWon"], {"annual": 5_000_000, "recent": 2_000_000, "prior": 4_000_000})
        self.assertEqual(out["ttmReductionOwnerWon"], 3_000_000)
        self.assertEqual(out["adjustedOwnerWon"], {"annual": 20_000_000, "ttm": 25_000_000})
        self.assertEqual(out["valuationBaseOwnerWon"], 20_000_000)

    def test_value_bridge_rejects_revenue_and_missing_period_notation(self):
        options = {"normalizedEarningsWon": 24_000_000,
                   "noteResolutions": {"x": {"treatment": "removedFromNormalizedEarnings", "effectId": "earn"}},
                   "ownerEarningsEffects": {"earn": removal([SRC])}}
        using_revenue = options | {"ownerEarningsEffects": {"earn": removal([SRC]) | {"basis": "totalRevenueKRW"}}}
        with self.assertRaisesRegex(value.InputGap, "NotAfterTax"):
            value.earnings_bridge(facts(), using_revenue, [note("x")])
        with self.assertRaisesRegex(value.InputGap, "PeriodOrReconciliation"):
            value.earnings_bridge(facts() | {"hasInterim": False}, options, [note("x")])
        with self.assertRaisesRegex(value.InputGap, "NotMappedToFiscalReceipts"):
            value.earnings_bridge(facts() | {"priorPeriodReceipt": ANNUAL}, options, [note("x")])

    def test_cash_and_shares_never_charge_the_same_instrument_twice(self):
        issues = {"one": capital(), "two": capital(OTHER, shares=200, price=8000, cash=2_000_000)}
        cfg = {"sharesBeforeModeledInstruments": 1200, "dilutedShares": 1500, "modeledSettlementExcludedFromBase": True,
               "noteResolutions": {k: {"treatment": "includedInShareBasis", "instrumentId": k} for k in issues},
               "capitalInstruments": issues}
        branches = value.capital_scenarios(facts(), cfg, [note("one"), note("two", OTHER)])
        observed = {(r["shares"], r["grossCashStressWon"]) for r in branches}
        self.assertEqual(observed, {(1500, 0), (1300, 2_000_000), (1400, 1_000_000), (1200, 3_000_000)})
        out = value.bounds(assumptions(), 25_000_000, branches, POLICY)
        self.assertEqual(out["entryCeilingWon"], min(b["lowWon"] for b in out["branches"]))
        self.assertEqual(out["upperValueWon"], max(b["highWon"] for b in out["branches"]))

    def test_capital_unknown_or_reused_cash_basis_fails_closed(self):
        cfg = {"sharesBeforeModeledInstruments": 1200, "dilutedShares": 1300, "modeledSettlementExcludedFromBase": True,
               "noteResolutions": {"cb": {"treatment": "includedInShareBasis", "instrumentId": "cb"}},
               "capitalInstruments": {"cb": capital() | {"fullCashSettlementWon": None}}}
        with self.assertRaisesRegex(value.InputGap, "CashSettlementUnknown"):
            value.capital_scenarios(facts(), cfg, [note("cb")])
        with self.assertRaisesRegex(value.InputGap, "settlementNotSeparated"):
            value.capital_scenarios(facts(), cfg | {"modeledSettlementExcludedFromBase": False}, [note("cb")])
        cfg["capitalInstruments"]["cb"] = capital() | {"incrementalShares": 99}
        with self.assertRaisesRegex(value.InputGap, "ShareCountDoesNotMatch"):
            value.capital_scenarios(facts(), cfg, [note("cb")])
        cfg["capitalInstruments"]["cb"] = capital()
        limited_facts = facts() | {"materialEventOriginals": {"observed": [
            {"source": SRC, "conversionOfferDraft": {"proposedFaceWon": 500_000, "initialConversionPriceWon": 10_000}}
        ]}}
        with self.assertRaisesRegex(value.InputGap, "DoNotReconcileToIssuanceNotice"):
            value.capital_scenarios(limited_facts, cfg, [note("cb")])

    def test_stress_can_exhaust_equity_without_returning_negative_stock_price(self):
        branches = [{"name": "fullCash", "shares": 1200, "grossCashStressWon": 1_000_000_000, "settlements": {"one": "cash"}}]
        out = value.bounds(assumptions(), 25_000_000, branches, POLICY)
        self.assertEqual(out["entryCeilingWon"], 0)
