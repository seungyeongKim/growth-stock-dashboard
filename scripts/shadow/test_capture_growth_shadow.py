import datetime as dt
import importlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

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

    def test_paper_interims_use_stock_code_for_annual_lookup_and_corp_code_for_request(self):
        day = dt.datetime(2026, 11, 30, 17, tzinfo=KST)
        codes = {"000001": "00900001", "000002": "00900002", "000003": "00900003"}
        listings = {"KOSPI": {code: {"code": code, "market": "KOSPI", "excluded": None} for code in codes},
                    "KOSDAQ": {}}
        annual = {("CFS", "20260331000001"): {
            "sales": {"thstrm_amount": "150", "frmtrm_amount": "120", "bfefrmtrm_amount": "100"},
            "operating": {"thstrm_amount": "30", "frmtrm_amount": "20"},
            "net": {"thstrm_amount": "25"}}}
        recent = {("CFS", "20261113000001"): {
            "sales": {"thstrm_add_amount": "120", "frmtrm_add_amount": "100"},
            "operating": {"thstrm_add_amount": "24", "frmtrm_add_amount": "16"},
            "net": {"thstrm_add_amount": "20"}}}
        with (patch.dict(capture.os.environ, {"DART_API_KEY": "test-only"}),
              patch.object(capture.dt, "datetime", wraps=dt.datetime) as clock,
              patch.object(capture.scan, "try_kind", return_value=listings),
              patch.object(capture.scan, "market_prices", return_value={}),
              patch.object(capture.scan, "dart_codes", return_value=codes),
              patch.object(capture.scan, "fetch_financials",
                           side_effect=[{"000001": annual}, {"000001": recent}]) as fetch):
            clock.now.return_value = day
            payload = capture.collect({"frozenOn": "2026-11-27"}, allow_dart=True,
                                      paper_discovery=True, held_codes={"000002"})

        fetch.assert_any_call("test-only", ["00900001", "00900002", "00900003"], 2025, "11011")
        self.assertEqual(fetch.call_args.args, ("test-only", ["00900001", "00900002"], 2026, "11014"))
        self.assertEqual(payload["coverage"]["comparableMetrics"], 1)
        self.assertEqual(payload["rows"][0]["financialStatus"], "financialPass")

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
