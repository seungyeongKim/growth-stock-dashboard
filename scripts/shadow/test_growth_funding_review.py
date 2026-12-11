import importlib
import unittest

import growth_funding_review as funding
from test_run_growth_paper import ANNUAL, CODE, POLICY, RECEIPT, capture, evidence, record


engine = importlib.import_module("run-growth-paper")
SOURCE = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+RECEIPT
REVIEW = engine.local("2026-11-30T18:00:00+09:00")
FACTS = {"recentReceipt": RECEIPT, "periodEnd": "2026-09-30", "sources": [SOURCE], "eventFlags": []}
INSTRUMENTS = {k: {"kind": "convertibleBond", "fullCashSettlementWon": 100, "sources": [SOURCE]} for k in ("a", "b")}


def packet(total=180, reserve=10):
    return {"receiptBasis": RECEIPT, "priorityCashUsesReconciled": True, "verifiedAt": REVIEW.isoformat(),
            "obligations": {k: {"earliestCashOn": day, "amountWon": 100, "source": SOURCE, "publicOn": "2026-11-13"}
                            for k,day in (("a","2027-01-15"), ("b","2027-02-15"))},
            "availableFunds": [{"fundId": "ordinary-cash", "kind": "unrestrictedCash", "verifiedAvailable": True,
                                "source": SOURCE, "publicOn": "2026-11-13", "availableOn": "2026-11-13",
                                "expiresOn": "2027-02-15", "amountWon": total, "reservedForOtherCashUsesWon": reserve}]}


def market_evidence(plan=None):
    return evidence(entryCeilingWon=10000, upperValueWon=14500,
                    valuationBridge={"valuation": {"settlementNeutralLowWon": 11000, "branches": [
                        {"name":"jointCash", "grossCashStressWon":200, "lowWon":10000, "settlements":{"a":"cash", "b":"cash"}}]},
                        "settlementFunding": plan or {"status":"unverified"}})


class FundingClassificationTests(unittest.TestCase):
    def test_one_cash_pool_cannot_pay_two_bonds_twice(self):
        approved = funding.funding_plan(packet(), FACTS, INSTRUMENTS, REVIEW, engine)
        basis = funding.cash_coverage(approved, {"a":"cash", "b":"cash"}, "2026-12-01")
        self.assertEqual(basis["uncoveredWon"], 30)
        self.assertEqual([leg["uncoveredWon"] for leg in basis["payments"]], [0, 30])
        self.assertEqual(funding.cash_coverage(approved, {"a":"convert", "b":"cash"},
                                              "2026-12-01")["uncoveredWon"], 0)
        duplicated = packet()
        duplicated["availableFunds"].append(duplicated["availableFunds"][0] | {"fundId":"new-name"})
        self.assertEqual(funding.funding_plan(duplicated, FACTS, INSTRUMENTS, REVIEW, engine)["status"], "unverified")

    def test_funds_not_available_by_the_deadline_do_not_reduce_the_gap(self):
        late = packet()
        late["availableFunds"][0]["availableOn"] = "2027-02-01"
        approved = funding.funding_plan(late, FACTS, INSTRUMENTS, REVIEW, engine)
        self.assertEqual(funding.cash_coverage(approved, {"a":"cash", "b":"cash"}, "2026-12-01")["uncoveredWon"], 100)
        self.assertIsNone(funding.cash_coverage(approved, {"a":"cash", "b":"cash"}, "2027-02-01")["uncoveredWon"])
        late["availableFunds"][0]["publicOn"] = "2026-11-11"
        self.assertEqual(funding.funding_plan(late, FACTS, INSTRUMENTS, REVIEW, engine)["status"], "unverified")

    def test_recheck_reasons_do_not_relax_the_entry_ceiling(self):
        day = "2026-12-01"
        for total, want in ((None,"watchCapitalEvidence"), (170,"watchFundingShortfall"), (220,"watchGrossStressReview")):
            plan = funding.funding_plan(packet(total), FACTS, INSTRUMENTS, REVIEW, engine) if total else None
            registry = {"schema":1, "issuers":{CODE:market_evidence(plan)}}
            state = engine.run(capture(day, record(day, 10500)), registry, POLICY)
            self.assertEqual(state["report"]["assessments"][CODE]["state"], want)
            self.assertIsNone(state["report"]["nextIntent"])
            self.assertEqual(state["report"]["assessments"][CODE]["recheck"]["alsoRecheckAtOrBelowGrossCeilingWon"],10000)
            expensive = engine.run(capture(day,record(day,11500)),registry,POLICY)
            self.assertEqual(expensive["report"]["assessments"][CODE]["state"],"watchPrice")
            inside = engine.run(capture(day,record(day,9900)),registry,POLICY)
            self.assertEqual(inside["report"]["nextIntent"]["limitWon"],10000)

    def test_financing_alert_is_not_confused_with_any_other_filing_gap(self):
        day = "2026-12-01"
        bare = {"schema":1,"issuers":{}}
        snapshot = capture(day,record(day,10400))
        audit = {"issuerFacts":{CODE:{"status":"newOrUncheckedCapitalScopeEvent",
                                      "eventFlags":[{"receipt":ANNUAL, "title":"전환사채권 발행결정"}]}}}
        state = engine.run(snapshot,bare,POLICY,filing_audit=audit)
        self.assertEqual(state["report"]["assessments"][CODE]["state"],"watchCapitalEvidence")
        audit["issuerFacts"][CODE]["eventFlags"][0]["title"] = "회사합병 결정"
        state = engine.run(snapshot,bare,POLICY,filing_audit=audit)
        self.assertEqual(state["report"]["assessments"][CODE]["state"], "needsData")
