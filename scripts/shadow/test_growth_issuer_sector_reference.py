import unittest

import growth_issuer_sector_reference as reference


class IssuerSectorReference(unittest.TestCase):
    def test_real_archive_hynix_reports_gaps_and_annual_cycle(self):
        report = reference.load()
        self.assertIsNotNone(report)
        r = reference.assess(report, "000660", "00164779", "CFS", "KOSPI", "반도체 제조업", "20261116001715", "2026-12-18")
        self.assertEqual(r["issuerReportedHistory"]["missingCalendarYears"], 2)
        self.assertEqual(r["annualOriginalHistory"]["nonPositiveOperatingYears"], 1)
        self.assertEqual(r["annualOriginalHistory"]["negativeAfterTangibleYears"], 2)
        self.assertEqual(r["annualOriginalHistory"]["nonPositiveDilutedEpsYears"], 1)
        self.assertFalse(r["terminalMultipleVerified"])
        self.assertFalse(r["usedForValuation"])
        self.assertEqual(r["screenedIndustryPeers"]["peerCount"], 0)
        self.assertIsNone(reference.assess(report, "000660", "00164779", "CFS", "KOSPI", None, None, "2026-12-16"))

    def test_never_transfer_history_or_stale_peer_receipt(self):
        report = reference.load()
        checks = [("99999999", "CFS", "20261116001715"), ("00164779", "OFS", "20261116001715")]
        for corp, scope, receipt in checks:
            r = reference.assess(report, "000660", corp, scope, "KOSPI", "반도체 제조업", receipt, "2026-12-18")
            self.assertNotIn("issuerReportedHistory", r)
            self.assertNotIn("annualOriginalHistory", r)
            self.assertNotIn("screenedIndustryPeers", r)
        r = reference.assess(report, "000660", "00164779", "CFS", "KOSPI", "반도체 제조업", "20261218000001", "2026-12-18")
        self.assertIn("issuerReportedHistory", r)
        self.assertNotIn("screenedIndustryPeers", r)
        self.assertIsNone(reference.assess(report | {"changesValuation": True}, "000660", "00164779", "CFS", "KOSPI", None, None, "2026-12-18"))

    def test_pharmicell_gap_does_not_hide_observed_peak_decline(self):
        r = reference.assess(reference.load(), "005690", "00145163", "OFS", "KOSPI", "전자부품 제조업", "20261112000058", "2026-12-18")
        h = r["issuerReportedHistory"]
        self.assertEqual(h["bothGrewComparisons"], 1)
        self.assertEqual(h["peakToLatestOperatingPct"]["peakYear"], 2022)
        self.assertLess(h["peakToLatestOperatingPct"]["changePct"], -80)
        self.assertEqual(r["screenedIndustryPeers"]["peerCount"], 0)
