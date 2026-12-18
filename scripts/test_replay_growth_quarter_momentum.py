from copy import deepcopy
import unittest

from growth_selection_audit import digest
import replay_growth_quarter_momentum as study


def evidence():
    code, receipt = "123456", "20261113000001"
    old = {"year": 2025, "reportCode": "11014", "fsDiv": "CFS", "receipt": "20251113000001", "revenue": 100, "operatingProfit": 20}
    recent = old | {"year": 2026, "receipt": receipt, "revenue": 130, "operatingProfit": 21,
                    "priorComparable": {"revenue": 100, "operatingProfit": 20}}
    snap = {"updatedAt": "2026-12-01T08:00:00", "companies": {code: {"code": code, "name": "Sample", "status": "ok",
             "latestInterim": recent, "priorInterim": old}}}
    item = {"code": code, "scope": "CFS", "recentReceipt": receipt, "recentGrowth": 25, "recentOperatingGrowth": 30}
    scan = {"updatedAt": "2026-12-17T05:16:00+09:00", "tracks": {"verified": {"items": [item]}}}
    audit = {"executionEnabled": False, "scanAt": scan["updatedAt"], "scanSha256": digest(scan),
             "rows": {code: {"scope": "CFS", "recentReceipt": receipt, "rankBaseline": {"receipt": receipt, "scope": "CFS", "periodEnd": "2026-09-30"}}}}
    audit["auditSha256"] = digest(audit)
    review = {"mode": "dailyCollection", "executionEnabled": False, "asOf": "2026-12-17", "companies": {code: {}}}
    return snap, scan, audit, review


class ReplayQuarterMomentum(unittest.TestCase):
    def test_matching_archived_scan_is_used_only_for_dated_observation(self):
        result = study.replay(*evidence())
        self.assertEqual(result["matchingQuarterCount"], 1)
        self.assertEqual(result["dailyReviewMatches"], 1)
        self.assertFalse(result["changesValuation"])
        obs = result["companies"]["123456"]["observation"]
        self.assertEqual(obs["quarterVsYtdOperatingGrowth"], "lower")
        self.assertNotIn("earlierYearToDateExcludingQuarter", obs)

    def test_changed_scan_or_current_receipt_prevents_mixing_evidence(self):
        snap, scan, audit, review = evidence()
        altered = deepcopy(scan)
        altered["tracks"]["verified"]["items"][0]["recentGrowth"] = 999
        with self.assertRaises(ValueError):
            study.replay(snap, altered, audit, review)
        snap["companies"]["123456"]["latestInterim"]["receipt"] = "20261201000001"
        self.assertEqual(study.replay(snap, scan, audit, review)["matchingQuarterCount"], 0)


if __name__ == "__main__":
    unittest.main()
