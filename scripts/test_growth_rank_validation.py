from datetime import date
import unittest

import growth_rank_validation as rank
from growth_selection_audit import freeze
from test_growth_selection_audit import FIRST, SECOND, THIRD, observations, scan


RECEIPT = "20261113000001"


def evidence(sales):
    return {"salesWon": sales, "operatingWon": 20, "scope": "CFS", "receipt": RECEIPT,
            "periodEnd": "2026-09-30", "source": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + RECEIPT}


class RankComparisonTest(unittest.TestCase):
    def fixture(self):
        rows = observations()
        for code in (FIRST, SECOND, THIRD):
            rows[code].update(name=code, market="KOSPI", industry="Fixture industry", scope="CFS",
                              recentReceipt=RECEIPT)
        return scan() | {"recentPeriod": "2026 Q3 누적"}, rows

    def test_pair_matching_uses_threshold_and_does_not_reuse_opposite_side(self):
        bases = {key: evidence(sales) for key, sales in {"a": 100, "b": 270, "x": 100, "y": 40}.items()}
        self.assertEqual([(a, b) for a, b, _ in rank.match_by_size(["a", "b"], ["x", "y"], bases)],
                         [("a", "y"), ("b", "x")])

    def test_freezes_prospective_pairs_without_filling_missing_baselines(self):
        published, rows = self.fixture()
        rows[FIRST]["rankBaseline"], rows[SECOND]["rankBaseline"] = evidence(90), evidence(301)
        ledger = freeze(published, rows, "fixture")
        supplement = {"auditSha256": ledger["auditSha256"], "baselines": {THIRD: evidence(100)}}
        result = rank.plan(published, ledger, supplement)
        self.assertEqual(result["maximumPairsBeforeSizeCheck"], 1)
        self.assertEqual(result["pairs"][0]["shortlisted"], FIRST)
        self.assertEqual(result["pairs"][0]["rankCutoff"], THIRD)
        self.assertEqual(result["unmatched"][SECOND]["reason"], "revenueOutsideThreefold")
        self.assertEqual(result["futureOutcome"]["samePeriodEnd"], "2029-09-30")
        self.assertEqual(result["futureOutcome"]["status"], "notMeasured")
        self.assertEqual(rank.plan(published, ledger)["unmatched"][THIRD]["reason"], "comparableBaselineUnverified")
        with self.assertRaisesRegex(ValueError, "tied to"):
            rank.plan(published, ledger, supplement | {"auditSha256": "stale"})

    def test_wrong_scope_wrong_period_or_after_scan_is_not_used(self):
        _, rows = self.fixture()
        end, scan_day = date(2026, 9, 30), date(2026, 12, 15)
        row = rows[FIRST]
        self.assertTrue(rank.known_basis(row, evidence(100), end, scan_day))
        self.assertFalse(rank.known_basis(row, evidence(100) | {"scope": "OFS"}, end, scan_day))
        self.assertFalse(rank.known_basis(row, evidence(100) | {"periodEnd": "2026-06-30"}, end, scan_day))
        self.assertFalse(rank.known_basis(row, evidence(100), end, date(2026, 11, 1)))


if __name__ == "__main__":
    unittest.main()
