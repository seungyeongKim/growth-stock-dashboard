from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
import unittest
from unittest.mock import patch

import growth_shareholder_growth as share
import replay_growth_shareholder as replay
import growth_thesis_review as thesis
import verify_growth_publication as verify
from test_build_growth_paper_evidence import engine


class ShareholderGrowth(unittest.TestCase):
    def test_original_scoped_dated_columns_and_per_share_unit(self):
        blocks=[
            ("heading",["2-2. 연결 포괄손익계산서"],None),
            ("row",["제 3기 3분기 2026.01.01 부터 2026.09.30 까지"],1),
            ("row",["제 2기 3분기 2025.01.01 부터 2025.09.30 까지"],1),
            ("row",["(단위 : 백만원)"],1),
            ("row",["3개월","누적","3개월","누적"],2),
            ("row",["기본주당이익 (단위 : 원)","138","506","146","410"],2),
            ("row",["희석주당이익 (단위 : 원)","(5)","490","140","400"],2),
            ("heading",["2-3. 연결 자본변동표"],None)]
        result=share.parse_statement(blocks,"CFS",date(2026,9,30))
        self.assertEqual(result["basic"]["ytdWon"],506)
        self.assertEqual(result["diluted"]["quarterWon"],-5)
        self.assertIsNone(share.parse_statement(blocks,"OFS",date(2026,9,30)))
        self.assertIsNone(share.parse_statement(blocks,"CFS",date(2026,6,30)))
        bad=deepcopy(blocks); bad[5][1][0]="기본주당이익"; bad[6][1][0]="희석주당이익"
        self.assertIsNone(share.parse_statement(bad,"CFS",date(2026,9,30)))
        bad=deepcopy(blocks); bad[4][1][1]="3개월"
        self.assertIsNone(share.parse_statement(bad,"CFS",date(2026,9,30)))

    def test_actual_archive_and_comparative_mismatch(self):
        records=share.seeds()
        self.assertEqual(len(records),6)
        self.assertEqual(sum(r["prior"] is not None for r in records.values()),2)
        p=records["20261112000058"]; s=records["20261113000516"]
        self.assertEqual(p["comparison"]["diluted"]["ytdGrowthBps"],2341)
        self.assertEqual(p["comparison"]["diluted"]["quarterGrowthBps"],-548)
        self.assertEqual(s["comparison"]["diluted"]["ytdGrowthBps"],19053)
        self.assertEqual(s["comparison"]["diluted"]["quarterGrowthBps"],8804)
        changed=deepcopy(p["prior"]); changed["rows"]["basic"]["ytdWon"]+=1
        self.assertNotIn("ytdGrowthBps",share.compare(p["current"],changed)["comparison"]["basic"])
        self.assertEqual(share.compare(p["current"],changed)["comparison"]["basic"]["ytdState"],"directMismatch")
        self.assertNotIn("ytdGrowthBps",records["20261116001715"]["comparison"]["diluted"])

    def test_receipt_binding_retention_and_price_independence(self):
        p=share.seeds()["20261112000058"]
        facts={"recentReceipt":p["current"]["receipt"],"priorPeriodReceipt":p["prior"]["receipt"],"scope":"OFS",
               "periodEnd":"2026-09-30","hasInterim":True,"eventFlags":[]}
        when=datetime.fromisoformat("2026-12-23T20:43:00+09:00")
        r=share.build(facts,None,when)
        self.assertFalse(r["currentOriginalRechecked"])
        self.assertFalse(r["priorOriginalRechecked"])
        self.assertFalse(r["forecastVerified"])
        self.assertIsNone(share.build(facts,None,datetime.fromisoformat("2026-12-22T20:43:00+09:00")))
        self.assertIsNone(share.build(facts|{"scope":"CFS"},None,when,previous=r))
        self.assertIsNone(share.build(facts|{"recentReceipt":"20261201000001"},None,when,previous=r))
        held={"status":"held","executionEligible":False}
        t=thesis.build(held,facts,None,when,engine)
        self.assertIn("shareholderGrowth",t)
        self.assertNotIn("businessPriceRequirement",t)
        verify.verify_shareholder({"thesisReview":t},"2026-12-23")
        t["shareholderGrowth"]["comparison"]["basic"]["ytdGrowthBps"]+=1
        with self.assertRaisesRegex(ValueError,"Unverified shareholder"):
            verify.verify_shareholder({"thesisReview":t},"2026-12-23")
        revised=facts|{"eventFlags":[{"receipt":"20261222000001","title":"[기재정정]분기보고서"}]}
        self.assertNotIn("shareholderGrowth",thesis.build(held,revised,None,when,engine))

    def test_fixed_three_year_outcomes_include_multiple_compression(self):
        r=replay.historical()
        self.assertEqual(r["matched"],33)
        self.assertEqual(r["bothGrew"]["n"],12)
        self.assertEqual(r["bothGrew"]["epsGrowth10"],12)
        self.assertEqual(r["bothGrew"]["multipleDeclined"],9)
        self.assertEqual(r["bothGrew"]["returnHurdleMet"],4)
        read=Path.read_bytes
        def lf_checkout(path):
            data=read(path)
            return data.replace(b"\r\n",b"\n") if path.name=="growth-assumption-basis-2026-12-17.json" else data
        with patch.object(Path,"read_bytes",lf_checkout):
            self.assertEqual(replay.historical(),r)


if __name__=="__main__":
    unittest.main()
