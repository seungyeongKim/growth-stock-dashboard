from copy import deepcopy
import unittest

import growth_assumption_reference as reference


POLICY = {"valueYears": 3, "valueReturnBps": 1200, "assumedFeeBpsPerSide": 25}


class ArchivedAssumptionReference(unittest.TestCase):
    def test_exact_grid_and_unverified_claims(self):
        report = reference.load()
        self.assertIsNotNone(report)
        result = reference.joint_reference(report, 0, 12, POLICY)
        self.assertEqual((result["planned"], result["paired"], result["bothAssumptionsObserved"]), (64, 33, 6))
        self.assertEqual((result["proxyEntryGatePicked"], result["pickedPriceOnlyReturnTargetMet"]), (7, 1))
        self.assertFalse(result["usedForValuation"])
        self.assertFalse(result["terminalMultipleVerified"])
        for growth, multiple in ((1, 12), (0, 13), (0.0, 12), (0, 12.0)):
            self.assertIsNone(reference.joint_reference(report, growth, multiple, POLICY))
        self.assertIsNone(reference.joint_reference(report, 0, 12, POLICY | {"valueYears": 5}))
        self.assertIsNone(reference.joint_reference(report | {"changesValuation": True}, 0, 12, POLICY))
        self.assertIsNone(reference.joint_reference(report | {"groups": []}, 0, 12, POLICY))
        corrupt = deepcopy(report)
        corrupt["groups"]["pooled"]["scenarioGrid"] = [{"growthPct": 0, "exitMultiple": 12, "observedJointAchievement": 34}]
        self.assertIsNone(reference.joint_reference(corrupt, 0, 12, POLICY))

    def test_own_history_never_transfers_between_issuers(self):
        report = reference.load()
        own = reference.own_multiple_reference(report, "000660")
        self.assertEqual((own["positiveYears"], own["lossYears"]), (5, 1))
        self.assertEqual((own["trailingPERMin"], own["trailingPERMedian"], own["trailingPERMax"]), (7.284, 16.562, 26.28))
        self.assertFalse(own["terminalMultipleVerified"])
        self.assertFalse(own["usedForValuation"])
        self.assertIsNone(reference.own_multiple_reference(report, "005930"))
        self.assertIsNone(reference.own_multiple_reference(report | {"ownAnnualHynix": []}, "000660"))


if __name__ == "__main__":
    unittest.main()
