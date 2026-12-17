from datetime import date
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
