import unittest

import review_growth_durability as d
from growth_selection_audit import digest


def row(cohort, year3=None, year5=None, year10=None):
    def point(year, value):
        return None if value is None else {"receipt": f"{year}1114000001", "sales": value[0], "op": value[1]}
    return {"cohort": cohort, "base": {"sales": 1000, "op": 1000}, "y3": point(cohort+3, year3),
            "y5": point(cohort+5, year5), "y10": point(cohort+10, year10)}


class GrowthDurability(unittest.TestCase):
    def test_joint_growth_uses_both_reported_amounts_and_unknown_bounds(self):
        rows = [row(2016, (1331, 1331), (1700, 1500)), row(2016, (2500, -1), (2500, 1)), row(2016)]
        report = d.distribution(rows, 3)
        self.assertEqual((report["eligible"], report["known"], report["unknown"]), (3, 2, 1))
        self.assertEqual(report["jointAnnualGrowthThresholdsPct"]["10"], {"hits": 1, "observedPct": 50.0, "boundsPct": [33.33, 66.67]})

    def test_growth_after_year_three_is_measured_from_year_three_not_initial_base(self):
        rows = [row(2016, (1500, 1500), (1400, 1700), (2000, 2000)), row(2016, (1400, 1400), (1500, 1500)),
                row(2021, (1600, 1600), None), row(2016, (1100, 1100), (2000, 2000))]
        result = d.continued_after_three(rows, 5)
        self.assertEqual((result["initialThreeYearGrowthWinners"], result["laterKnown"], result["laterUnknown"]), (3, 2, 1))
        self.assertEqual(result["growthDuringRemainingYears"]["0"]["hits"], 1)
        self.assertEqual(result["growthDuringRemainingYears"]["5"]["hits"], 0)
        ten = d.distribution(rows, 10)
        self.assertEqual(ten["eligible"], 3)
        self.assertEqual(ten["known"], 1)

    def test_later_revision_does_not_count_as_known(self):
        a = row(2016, (2000, 2000))
        a["y3"]["receipt"] = "20191121000001"
        self.assertEqual(d.distribution([a], 3)["unknown"], 1)

    def test_peer_specific_growth_requires_matching_receipt_market_scope_and_size(self):
        code, receipt = "123456", "20261113000001"
        scan = {"updatedAt": "2026-12-17T05:16:00+09:00"}
        trace = {"scope": "OFS", "industry": "Example", "market": "KOSPI", "rankBaseline": {
            "receipt": receipt, "scope": "OFS", "periodEnd": "2026-09-30", "salesWon": 1000}}
        audit = {"executionEnabled": False, "scanAt": scan["updatedAt"], "scanSha256": digest(scan), "rows": {code: trace}}
        audit["auditSha256"] = digest(audit)
        review = {"asOf": "2026-12-17", "executionEnabled": False, "mode": "dailyCollection", "companies": {code: {
            "status": "calculated", "name": "Sample", "filingEvidenceLedger": {"scope": "OFS", "periodEnd": "2026-09-30",
            "topics": {"dilution": {"cbBaseline": {"receipt": receipt}}}}}}}
        peer = row(2016, (1500, 1500)) | {"market": "Y", "scope": "OFS", "industry": "Example", "industrySource": "KIND"}
        rows = [peer, peer | {"scope": "CFS"}, peer | {"base": {"sales": 3000, "op": 1000}}]
        entry = d.peer_coverage(rows, scan, audit, review)["sameArchivedIndustryMarketScopeRevenueWithinFactorTwo"][code]
        self.assertEqual(entry["matchedHistoricalObservations"], 1)
        self.assertFalse(entry["supportsSpecificTerminalMultiple"])


if __name__ == "__main__":
    unittest.main()
