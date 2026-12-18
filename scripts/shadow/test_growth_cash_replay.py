from copy import deepcopy
import unittest

import replay_growth_cash_evidence as replay


def captured_tax_audit():
    # The 2026-12-17 daily audit for 317450, reduced to the two observed tax rows.
    prior, recent = "20251112000453", "20261116000964"
    prior_digest = "9a593333906e4db367fc6e49949a30e78480918742d83e3be469cb72402bdc4c"
    recent_digest = "9f6cc0001ee14b6acc9b613252a3bfc31cfec90b8109d1bdf463f6259bba7d49"
    refs = {"prior": {"receipt": prior, "documentSha256": prior_digest, "source": replay.filing.PUBLIC_DOC + prior},
            "recent": {"receipt": recent, "documentSha256": recent_digest, "source": replay.filing.PUBLIC_DOC + recent}}
    old = {"block": 753, "printed": ["법인세의 납부", "22,204,611,254", "22,483,364,095"],
           "unitWon": 1, "won": -22_204_611_254}
    new = {"block": 626, "printed": ["법인세환급(납부)", "(21,809,823,750)", "(22,204,611,254)"],
           "unitWon": 1, "won": 21_809_823_750}
    docs = {p: refs[p] | {"cashRows": {"cashTaxPaidWon": row}, "cashMatch": {"cashTaxPaidWon": p == "recent"}}
            for p, row in (("prior", old), ("recent", new))}
    mismatch = refs["prior"] | {"period": "prior", "field": "cashTaxPaidWon", "state": "amountMismatch",
                                "statementWon": 22_204_611_254, "originalWon": -22_204_611_254}
    return {"receiptBasis": docs, "comparisonGaps": {"clearanceImplied": False, "scope": "CFS", "periodEnd": "2026-09-30",
            "priorComparisonsNeedingReview": [], "cashRowsNeedingReview": [mismatch]}}


class CashReplay(unittest.TestCase):
    def test_saved_actual_payment_is_replayed_without_repricing(self):
        audit = captured_tax_audit()
        feed = {"schema": 1, "mode": "dailyCollection", "executionEnabled": False, "asOf": "2026-12-17",
                "companies": {"317450": {"name": "Sample", "status": "held", "discovery": {"automaticReview": audit}}}}
        result = replay.replay(feed)
        self.assertEqual(result["taxPresentationCount"], 1)
        self.assertEqual(result["cashTrendCount"], 0)
        self.assertFalse(result["changesValuation"])
        record = result["companies"]["317450"]
        self.assertEqual(record["taxPresentation"]["paymentWon"], 22_204_611_254)
        self.assertEqual(record["publishedStatusUnchanged"], "held")
        self.assertEqual(audit["receiptBasis"]["prior"]["cashRows"]["cashTaxPaidWon"]["won"], -22_204_611_254)

    def test_missing_comparison_or_changed_original_cannot_resolve_mismatch(self):
        audit = captured_tax_audit()
        changed = deepcopy(audit)
        changed["comparisonGaps"]["priorComparisonsNeedingReview"].append({"field": "cashTaxPaidWon"})
        self.assertIsNone(replay.archived_tax(changed))
        changed = deepcopy(audit)
        changed["receiptBasis"]["recent"]["cashRows"]["cashTaxPaidWon"]["printed"][2] = "(22,204,611,253)"
        self.assertIsNone(replay.archived_tax(changed))
        changed = deepcopy(audit)
        changed["receiptBasis"]["prior"]["documentSha256"] = "a" * 64
        self.assertIsNone(replay.archived_tax(changed))


if __name__ == "__main__":
    unittest.main()
