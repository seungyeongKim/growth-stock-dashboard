"""Regression checks for public interim evidence, with no live filings required."""
import copy
from datetime import date
import unittest
from pathlib import Path
import json

import growth_interim_originals as orig
import growth_persistence as research


def statement():
    header = [["손익계산서"],["제27기3분기2026.01.01부터2026.09.30까지"],
              ["제26기3분기2025.01.01부터2025.09.30까지"],["(단위:천원)"]]
    content = [["","제27기3분기","제26기3분기"],["3개월","누적"]*2,
               ["매출액(매출액)","11","30","12","31"],["영업이익(손실)","(3)","2","1","5"]]
    return "".join("<table>"+"".join("<tr>"+"".join("<td>"+x+"</td>" for x in r)+"</tr>"
                                     for r in table)+"</table>" for table in (header,content))


class OriginalWindows(unittest.TestCase):
    def test_rows_and_columns(self):
        html=statement()
        parse=lambda h:orig.read_table(h,"2026-09-30","OFS")
        self.assertEqual(parse(html)["single"],{"salesWon":11000,"operatingWon":-3000})
        self.assertEqual(parse(html)["comparisonCumulative"]["operatingWon"],5000)
        for bad in [html.replace("3개월","누적",1),html.replace("2025.","2024."),
                    html.replace("손익계산서","연결손익계산서"),html.replace("천원","억원"),
                    html.replace("매출액(매출액)","상품매출액"),html.replace("(3)",""),
                    html.replace("</table>","<tr><td>매출액</td></tr></table>")]:
            with self.assertRaises(ValueError):
                parse(bad)

    def test_ambiguous_pair_never_weakens_other_paths(self):
        def node(i,label,document=12):
            return f"var node{i} = {{}};"+"".join(
                f"""node{i}['{key}'] = "{val}";""" for key,val in
                {"text":label,"rcpNo":"20261116000909","dcmNo":document,"eleId":i,
                 "length":91,"offset":20,"dtd":"dart4.xsd"}.items())
        main=node(1,"4-2. 손익계산서")
        pair=main+node(2,"4-3. 포괄손익계산서")
        lookup=lambda text,kind:orig.src.node(text,"20261116000909",kind,"OFS")
        self.assertIn("eleId=1&",lookup(pair,"windowIncome"))
        for text,kind in [(pair,"income"),(pair,"reviewIncome"),(main+main,"windowIncome"),
                          (main+node(2,"4-3. 포괄손익계산서",13),"windowIncome")]:
            with self.assertRaises(ValueError):
                lookup(text,kind)

    def test_archived_comparisons_and_conflicts(self):
        root=Path(__file__).resolve().parents[2]/"data"
        feed=json.loads((root/"daily-valuation-review.json").read_bytes())
        book=json.loads((root/"growth-accounting-evidence.json").read_bytes())
        if feed["asOf"]!="2026-12-30" or (feed.get("scanFollowup") or {}).get("scanAt")!="2026-12-31T03:25:08+09:00":
            self.skipTest("different published session")
        before=copy.deepcopy(feed)
        baseline=research.report(feed)
        proof=research.report(feed,book,today=date(2026,12,31))
        self.assertEqual(proof,book["growthPersistence"])
        self.assertEqual(before,feed)
        recovered={k:x for k,x in proof["items"].items() if "originalMomentum" in x}
        self.assertEqual(len(recovered),12)
        self.assertEqual(sum(x["twoWindows"] for x in recovered.values()),8)
        self.assertEqual(sum("originalCash" in x for x in recovered.values()),6)
        self.assertEqual(sum(x["recentCashWon"] is None for x in recovered.values()),6)
        self.assertEqual(proof["cashGaps"],{"493330":"leaseNoteConflict"})
        self.assertIsNone(recovered["493330"]["recentCashWon"])
        for code,item in baseline["items"].items():
            if code not in recovered:
                self.assertEqual(item,proof["items"][code])
        code="000660"
        sig=recovered[code]
        ident=code+":"+sig["scope"]+":"+sig["recentReceipt"]
        entry=book["records"][ident]
        only={"records":{ident:entry},"executionEnabled":False,"usedForValuation":False}
        for path in ["interimOriginals.documents.recent.comparisonSingle.salesWon",
                     "interimOriginals.documents.prior.cumulative.salesWon",
                     "interimOriginals.documents.recent.receipt","interimOriginals.usedForValuation",
                     "interimOriginals.documents.recent.document.corrected","interimOriginals.executionEnabled",
                     "interimOriginals.documents.prior.document.sha256","interimOriginals.name",
                     "reportedApi.value.periods.directPrior.operatingWon","quarterCheck.value.current.salesWon"]:
            bad=copy.deepcopy(only)
            obj=bad['records'][ident]
            for field in path.split(".")[:-1]:
                obj=obj[field]
            field=path.split(".")[-1]
            obj[field]=obj[field]+1 if type(obj[field]) is int else True
            result=research.report(feed,bad)
            self.assertEqual(result["items"][code]["state"],research.NO_DATA,path)
        fixed=copy.deepcopy(only)
        versions=fixed["records"][ident]["interimOriginals"]["documents"]["recent"]["document"]["versions"]
        versions.append("20261221000001")
        self.assertEqual(research.report(feed,fixed)["items"][code]["state"],research.NO_DATA)
        def offline(url):
            raise OSError("no network")
        for seconds in (0,60):
            result=research.report(feed,only,read=offline,seconds=seconds,today=date(2026,12,31))
            self.assertEqual(result["items"][code]["state"],research.NO_DATA)
            self.assertIn(code,result["originalGaps"])
