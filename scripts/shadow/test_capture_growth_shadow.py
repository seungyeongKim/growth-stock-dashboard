import datetime as dt
import importlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

capture = importlib.import_module("capture-growth-shadow")
KST = capture.scan.KST


class TestGrowthShadowCapture(TestCase):
    def test_timestamp_and_session_do_not_promote_intraday_or_old_prices(self):
        now = dt.datetime(2026, 11, 30, 16, tzinfo=KST)
        good = {"localTradedAt": "2026-11-30T15:30:00+09:00", "marketStatus": "CLOSE",
                "tradableStatus": "tradable", "closePriceRaw": "2200", "accumulatedTradingVolumeRaw": "50"}
        self.assertEqual(capture.mark(good, now)["status"], "closeObserved")
        self.assertEqual(capture.mark(dict(good, marketStatus="OPEN"), now)["status"], "notVerifiedClose")
        self.assertEqual(capture.mark(dict(good, localTradedAt="2026-11-29T15:30:00+09:00"), now)["status"], "quoteNotObservedToday")
        self.assertEqual(capture.mark(dict(good, localTradedAt="2026-11-30T15:30:00"), now)["status"], "quoteTimeUnverified")

    def test_date_only_filing_must_predate_the_cutoff(self):
        old, same, future = (("CFS", day + "000001") for day in ("20261127", "20261130", "20261201"))
        self.assertEqual(list(capture.as_filed({old: {}, same: {}, future: {}}, dt.date(2026, 11, 30))), [old])

    def test_controls_have_the_same_quota_and_keep_unmatched_active_rows(self):
        def row(code, track, sales, growth, margin, industry, status="closeObserved"):
            return {"code": code, "track": track, "score": 1 if track else None, "industry": industry, "market": "KOSPI",
                    "metrics": {"scope": "CFS", "sales": sales, "recentGrowth": growth, "operatingMargin": margin},
                    "marketQuote": {"status": status}}
        rows = [row("A", "verified", 100, 15, 13, "tech"), row("B", None, 140, 30, 2, "tech"),
                row("C", None, 140, 20, 20, "tech"), row("D", "profitLed", 800, 10, 8, "tech"),
                row("E", "verified", 50, 20, 20, "other", "notVerifiedClose")]
        result = capture.selection(rows)
        self.assertEqual(result["groups"][0]["salesGrowthOnly"], ["B", "C"])
        self.assertEqual(result["groups"][0]["operatingMarginOnly"], ["C", "A"])
        self.assertEqual(result["groups"][0]["matchedNonSelected"], [["A", "B"]])
        self.assertEqual(result["unmatched"], ["D"])
        self.assertEqual(result["activeOutsideComparableGroups"], ["E"])

    def test_archive_is_write_once_and_tampering_is_detected(self):
        entry = capture.sealed({"state": "incomplete"}, {"version": "test"})
        self.assertTrue(capture.verify(entry))
        with TemporaryDirectory() as root:
            path = Path(root) / "shadow.json"
            capture.save_once(path, entry)
            with self.assertRaises(FileExistsError):
                capture.save_once(path, capture.sealed({"state": "closed"}, {"version": "test"}))
            self.assertIn(b'"incomplete"', path.read_bytes())
        entry["payload"]["state"] = "closed"
        self.assertFalse(capture.verify(entry))
