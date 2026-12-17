from datetime import date
import unittest

from collect_historical_growth_boards import listing_evidence


DAY = date(2019, 11, 20)
HEADER = "<tr><th>주권상장(또는 등록·지정)여부</th><th>주권상장일자</th></tr>"


class HistoricalListingEvidence(unittest.TestCase):
    def test_prefers_issuer_listing_table_and_declines_future_dates(self):
        valid = "<table>" + HEADER + "<tr><tu>주권상장(코스닥상장)</tu><te>2012년 07월 25일</te></tr></table>"
        self.assertEqual(listing_evidence(valid, DAY), {"market": "K", "method": "issuerListingTable", "listedDate": "2012-07-25"})
        self.assertIsNone(listing_evidence(valid.replace("2012", "2020"), DAY))

    def test_can_use_explicit_present_tense_but_not_subsidiary_or_unsupported_heading(self):
        self.assertEqual(listing_evidence("<p>당사의 주권은 코스닥시장에 상장되어 있습니다.</p>", DAY)["market"], "K")
        self.assertIsNone(listing_evidence("<p>당사의 종속회사는 유가증권시장에 상장되어 있습니다.</p>", DAY))
        self.assertIsNone(listing_evidence("<p>당사는 코스닥에 상장할 예정입니다.</p>", DAY))
        self.assertIsNone(listing_evidence("<title>II. 사업의 내용</title><p>당사는 코스닥에 상장되어 있습니다.</p>", DAY))

    def test_conflicting_tables_are_not_guessed(self):
        mixed = ("<table>" + HEADER + "<tr><td>코스닥시장</td><td>2010-02-01</td></tr>"
                 "<tr><td>유가증권시장</td><td>2018-02-01</td></tr></table>")
        self.assertIsNone(listing_evidence(mixed, DAY))
