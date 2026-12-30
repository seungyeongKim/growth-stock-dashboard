import io
import json
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import patch

import scan_market_growth as scan


def html(board="유가", n=650):
    return "<html><table>"+"".join(
        f"<tr><td>회사{i}</td><td>{board}</td><td>{i:06}</td><td>전자</td>"
        "<td>부품</td><td>2020</td><td>12월</td></tr>" for i in range(n))+"</table></html>"


class Response(io.BytesIO):
    def geturl(self):
        return scan.KIND


class ListingTests(TestCase):
    def test_utf8_with_and_without_bom_and_legacy_excel_html(self):
        for enc in ("utf-8-sig","utf-8","cp949"):
            with self.subTest(enc=enc), patch.object(scan,"fetch",return_value=html().encode(enc)), redirect_stdout(io.StringIO()) as out:
                rows=scan.listings("KOSPI")
                self.assertEqual(rows["000002"]["name"],"회사2")
                self.assertEqual(json.loads(out.getvalue())["encoding"],enc)

    def test_second_client_is_still_official_and_board_specific(self):
        with patch.object(scan,"fetch",side_effect=RuntimeError("KIND: connection failed")), \
             patch.object(scan,"time"), patch.object(scan,"urlopen",return_value=Response(html().encode("cp949"))) as opened, \
             redirect_stdout(io.StringIO()) as out:
            self.assertEqual(len(scan.listings("KOSPI")),650)
            self.assertTrue(opened.call_args.args[0].full_url.startswith(scan.KIND+"?"))
            self.assertIn(scan.MARKETS["KOSPI"],opened.call_args.args[0].full_url)
            self.assertEqual([json.loads(x)["status"] for x in out.getvalue().splitlines()],["failed","verified"])

    def test_no_silent_decode_no_leak_and_no_cross_board_acceptance(self):
        for blob in (b"\xef\xbb\xbf<html>\xff",b"<html>secret</html>",html("코스닥").encode(),html(n=20).encode(),
                     b"PK\x03\x04",b"<html>\xffsecret",b""):
            with patch.object(scan,"fetch",return_value=blob), patch.object(scan,"time"), \
                 patch.object(scan,"urlopen",return_value=Response(blob)), redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(RuntimeError):
                    scan.listings("KOSPI")
                self.assertNotIn("secret",out.getvalue())
                events=[json.loads(x)for x in out.getvalue().splitlines()]
                self.assertEqual(len(events),2)
                self.assertTrue(all(x["status"]=="failed" and x["cause"] for x in events))
