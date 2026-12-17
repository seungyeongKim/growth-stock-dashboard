import unittest

import growth_scan_followup as followup
from test_build_growth_paper_evidence import engine


class ScanFollowup(unittest.TestCase):
    def setUp(self):
        self.previous = {"schema": 1, "mode": "dailyCollection", "asOf": "2026-12-16",
                         "observedAt": "2026-12-16T21:35:26+09:00", "executionEnabled": False,
                         "companies": {"005690": {"closeWon": 999, "reviewCeilingWon": 2400}},
                         "discovery": {"screenedAt": "2026-12-15T16:00:18+09:00"}}
        self.now = engine.local("2026-12-17T05:25:00+09:00")
        self.scan = {"updatedAt": "2026-12-17T05:16:09+09:00",
                     "tracks": {"verified": {"items": [{"priceTime": "2026-12-16T15:30:00+09:00"}]}}}

    def basis(self, previous=None, scan=None, now=None):
        return followup.basis(self.previous if previous is None else previous, self.scan if scan is None else scan,
                              now or self.now, ["verified"], engine.local)

    def test_uses_quote_session_not_scan_publication_day(self):
        observed, scanned = self.basis()
        self.assertEqual(observed.date().isoformat(), "2026-12-16")
        self.assertEqual(scanned.date().isoformat(), "2026-12-17")

    def test_rejects_stale_mixed_future_and_unverified_dates(self):
        for time in ("2026-12-15T15:30:00+09:00", "2026-12-17T05:17:00+09:00", "2026-12-16", None):
            bad = {"verified": {"items": [self.scan["tracks"]["verified"]["items"][0], {"priceTime": time}]}}
            with self.subTest(time=time), self.assertRaisesRegex(followup.Skip, "scanSessionNotProven"):
                self.basis(scan=self.scan | {"tracks": bad})
        with self.assertRaisesRegex(followup.Skip, "scanSessionNotProven"):
            self.basis(scan=self.scan | {"updatedAt": "2026-12-17T05:30:00+09:00"})

    def test_stops_if_same_scan_already_used_or_next_market_open_passed(self):
        with self.assertRaisesRegex(followup.Skip, "noNewScan"):
            self.basis(previous=self.previous | {"discovery": {"screenedAt": self.scan["updatedAt"]}})
        with self.assertRaisesRegex(followup.Skip, "outsideFollowupWindow"):
            self.basis(now=engine.local("2026-12-17T09:00:00+09:00"))
        with self.assertRaisesRegex(followup.Skip, "noDailyReviewToSupplement"):
            self.basis(previous=self.previous | {"executionEnabled": True})

    def test_rejects_a_supplement_that_can_overwrite_a_primary_company_or_execute(self):
        _, scanned = self.basis()
        for supplement in (self.previous, self.previous | {"companies": {}, "executionEnabled": True}):
            with self.assertRaisesRegex(ValueError, "no data was changed"):
                followup.append(self.previous, supplement, scanned, self.now, 0, {}, {})
