from copy import deepcopy
import unittest

import growth_value_revision as revision
import test_growth_valuation_watch as watch_tests


class ValueRevision(unittest.TestCase):
    def test_only_new_review_basis_adds_a_record(self):
        fixture = watch_tests.ValuationWatch()
        fixture.setUp()
        record = fixture.fresh()
        approval = record["lastApproved"]
        corp = "12345678"
        revision.capture(record, approval | {"closeWon": 100}, corp, "2026-12-02", [])
        self.assertEqual(record["valueRevisionSummary"]["observations"], 1)
        changed = deepcopy(approval)
        changed["valuationBaseWon"] += 1000
        changed["assumptions"]["lowGrowthBps"] = -100
        changed["reviewCeilingWon"] -= 100
        revision.capture(record, changed, corp, "2026-12-03", ["financialBasisChanged"])
        s = record["valueRevisionSummary"]
        self.assertEqual(s["observations"], 2)
        self.assertEqual(set(s["changedComponents"]), {"earningsOrCashBase", "growth", "reviewPrice"})
        self.assertEqual(s["previousCeilingWon"], approval["reviewCeilingWon"])
        revision.current_identity(record, corp)
        self.assertTrue(record["valueRevisionIdentityVerified"])
        revision.current_identity(record, "87654321")
        self.assertFalse(record["valueRevisionIdentityVerified"])
