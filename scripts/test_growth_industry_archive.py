from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import compare_growth_selection_matched as compare
import growth_industry_archive as archive
import scan_market_growth as scan


OBSERVED = datetime.fromisoformat("2019-11-20T20:12:00+09:00")
A, B = "000001", "000002"
CORP = "00000001"


class GrowthIndustryArchive(unittest.TestCase):
    def setUp(self):
        self.minimum = patch.object(archive, "MIN_MARKET", {"KOSPI": 1, "KOSDAQ": 1})
        self.minimum.start()
        self.addCleanup(self.minimum.stop)
        self.markets = {"KOSPI": {A: {"market": "KOSPI", "industry": "Tools"}},
                        "KOSDAQ": {B: {"market": "KOSDAQ", "industry": "Machinery"}}}
        self.issuer = {"code": A, "corp": CORP, "market": "Y", "industry": "Later label", "industrySource": "KIND"}

    def capture(self, at=OBSERVED, started=None):
        return archive.freeze(self.markets, {A: CORP}, started or at - timedelta(seconds=5), at, "OpenDART filing index")

    def test_capture_freezes_the_day_once_even_if_the_source_changes(self):
        original = self.capture()
        self.assertEqual(original["coverage"], {"boards": {"KOSDAQ": 1, "KOSPI": 1}, "issuers": 2,
                                                "withIndustry": 2, "withIndustryAndDartId": 1})
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self.assertEqual(archive.save(directory, original), "archived")
            self.markets["KOSPI"][A]["industry"] = "Robotics"
            self.assertEqual(archive.save(directory, self.capture(OBSERVED + timedelta(hours=1))), "alreadyArchived")
            stored, = directory.iterdir()
            self.assertEqual(json.loads(stored.read_text(encoding="utf-8")), original)

    def test_rejects_corruption_duplicates_missing_market_and_cross_midnight(self):
        snapshot = self.capture()
        mutated = deepcopy(snapshot)
        mutated["rows"][A][1] = "Different"
        with self.assertRaisesRegex(ValueError, "Unverified"):
            archive.validate(mutated, OBSERVED.date())
        with self.assertRaisesRegex(ValueError, "time window"):
            self.capture(started=OBSERVED - timedelta(days=1))
        self.markets["KOSDAQ"][A] = {"market": "KOSDAQ", "industry": "Equipment"}
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            self.capture()
        self.markets.pop("KOSDAQ")
        with self.assertRaisesRegex(ValueError, "Both"):
            self.capture()

    def test_strict_mode_never_substitutes_a_later_snapshot_or_latest_label(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            archive.save(directory, self.capture(OBSERVED + timedelta(days=1)))
            output, status = compare.dated_industries([self.issuer], "2019-11-20", directory)
            self.assertEqual(status["issuerCounts"], {"cutoffSnapshotMissing": 1})
            self.assertIsNone(output[0]["industry"])
            archive.save(directory, self.capture())
            issuers = [self.issuer, self.issuer | {"corp": "00000009"}, self.issuer | {"market": "K"},
                       self.issuer | {"code": "000009"}]
            output, status = compare.dated_industries(issuers, "2019-11-20", directory)
            self.assertEqual([r["industry"] for r in output], ["Tools", None, None, None])
            self.assertEqual(output[0]["industrySource"], "KIND_DATED")
            self.assertEqual(status["issuerCounts"], {"datedKindVerified": 1, "issuerIdentityUnconfirmed": 2,
                                                     "notListedInCutoffSnapshot": 1})

    def test_industry_only_never_requests_prices_or_publishes_a_market_scan(self):
        with TemporaryDirectory() as tmp, patch.object(sys, "argv", ["scan", "--industry-only", "--industry-archive", tmp]), \
                patch.dict(scan.os.environ, {"DART_API_KEY": "fixture", "GITHUB_ACTIONS": "true"}), \
                patch.object(scan, "filing_codes", return_value={A: CORP}), patch.object(scan, "try_kind", return_value=self.markets), \
                patch.object(scan, "market_prices") as prices, patch.object(scan, "OUTPUT", Path(tmp) / "main.json"):
            scan.main()
            prices.assert_not_called()
            self.assertFalse(scan.OUTPUT.exists())
            saved, = Path(tmp).glob("*.json")
            self.assertEqual(json.loads(saved.read_text(encoding="utf-8"))["coverage"]["issuers"], 2)
