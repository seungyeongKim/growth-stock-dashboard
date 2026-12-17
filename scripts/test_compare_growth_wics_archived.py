from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import compare_growth_wics_archived as study


class HistoricalWicsStudy(unittest.TestCase):
    def test_wics_date_is_local_and_weekend_is_preceding_weekday(self):
        self.assertEqual(study.wics_date("/Date(1479394800000)/"), date(2016, 11, 18))
        self.assertEqual(study.wics_date("2021-11-18T15:00:00Z"), date(2021, 11, 19))
        self.assertEqual(study.previous_weekday(date(2021, 11, 20)), date(2021, 11, 19))

    def test_dart_market_comes_from_the_dated_listing_table_not_page_text(self):
        original = """<p>유가증권시장</p><table>
        <tr><th>주권상장(또는 등록·지정)여부</th><th>주권상장일자</th><th>특례상장</th></tr>
        <tr><td>주권상장(코스닥상장)</td><td>2012년 07월 25일</td><td>-</td></tr></table>"""
        self.assertEqual(study.market_from_table(original, date(2019, 11, 20)), "K")
        self.assertIsNone(study.market_from_table(original, date(2010, 11, 20)))
        self.assertIsNone(study.market_from_table("<p>유가증권시장</p>", date(2019, 11, 20)))

    def test_unverified_board_is_contained_in_the_provisional_result(self):
        row = {"code": "000001", "corp": "00000001", "market": "Y", "name": "Company", "base": {"receipt": "20191115000001"}}
        members = {row["code"]: [("Company", "G4530")]}
        with patch.object(study, "dart_market", return_value=(None, "originalUnavailable")):
            strict, provisional, reason = study.attach(row, members, date(2019, 11, 20), None, cached_only=True)
            self.assertIsNone(strict)
            self.assertEqual(provisional["industry"], "G4530")
            self.assertEqual(reason, "originalUnavailable")
        with patch.object(study, "dart_market", return_value=("K", "verified")):
            strict, provisional, _ = study.attach(row, members, date(2019, 11, 20), None, cached_only=True)
            self.assertEqual(strict["market"], "K")
            self.assertEqual(provisional, strict)

    def test_batch_evidence_must_bind_same_issuer_receipt_and_trading_day(self):
        row = {"code": "000001", "corp": "00000001", "market": "Y", "name": "Company", "base": {"receipt": "20191115000001"}}
        cohort = b"cohort bytes"
        evidence = {"code": row["code"], "corp": row["corp"], "receipt": row["base"]["receipt"],
                    "market": "K", "documentSha256": "1" * 64, "method": "issuerListingTable", "listedDate": "2015-07-28"}
        day = date(2019, 11, 20)
        packet = {"schema": 1, "mode": study.BOARD_MODE, "executionEnabled": False, "tradeDate": day.isoformat(),
                  "cohortSha256": sha256(cohort).hexdigest(), "source": study.DART_ORIGINALS, "checked": 1,
                  "records": {row["corp"]: evidence}, "statuses": {"verified": 1}}
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "packet.json"
            src.write_text(json.dumps(packet), encoding="utf-8")
            boards, _ = study.read_boards(src, [row], cohort, day)
            members = {row["code"]: [("Company", "G4530")]}
            record, status = study.attach_boards(row, members, boards)
            self.assertEqual((record["market"], status), ("K", "verified"))
            self.assertEqual(study.attach_boards(row, members, {}), (None, "historicalMarketUnconfirmed"))
            for update in ({"receipt": "20191116000001"}, {"listedDate": "2019-11-21"}):
                bad = packet | {"records": {row["corp"]: evidence | update}}
                src.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    study.read_boards(src, [row], cohort, day)
