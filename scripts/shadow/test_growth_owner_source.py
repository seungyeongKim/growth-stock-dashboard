"""Small DART table fixtures. No test contacts the live service."""
import unittest
from copy import deepcopy
import growth_owner_source as source
import growth_attribution_notes as notes
import growth_accounting_review as accounting


def table(rows):
    return "<table>"+"".join("<tr>"+"".join("<td>"+str(v)+"</td>" for v in row)+"</tr>" for row in rows)+"</table>"


def filing():
    return table([["연결 포괄손익계산서"],["제 6 기 3분기 2026.01.01 부터 2026.09.30 까지"],
                  ["제 5 기 3분기 2025.01.01 부터 2025.09.30 까지"],["(단위 : 원)"]])+table([
        ["","제6기3분기","제5기3분기"],["3개월","누적","3개월","누적"],["수익(매출액)",20,80,9,36],
        ["영업이익(손실)",2,3,4,5],["법인세비용차감전순이익(손실)",5,6,7,8],
        ["3분기순이익(손실)","(7)",10,2,5],["기타포괄손익",1,3,1,1],["3분기순이익(손실)의귀속","","","",""],
        ["지배기업의소유주","(8)",11,2,5],["비지배지분",1,"(1)",0,0],
        ["3분기총포괄이익(손실)의귀속","","","",""],["지배기업의소유주",88,111,22,55],["비지배지분",1,1,0,0]])


class OriginalSourceTests(unittest.TestCase):
    def test_comparative_classification_never_waives_a_one_won_difference(self):
        obs=next(v["originalAttribution"] for v in accounting.read(accounting.BOOK)["records"].values()
                 if v["code"]=="227950" and v["recentReceipt"]=="20261113001062")
        rec=obs["noteReconciliation"]
        self.assertEqual(rec["state"], "classificationSupported")
        self.assertEqual(rec["receipts"],obs["receipts"])
        self.assertEqual(obs["state"],"comparisonConflict")
        self.assertFalse(rec["statementClearance"])
        self.assertFalse(rec["executionEnabled"])
        self.assertFalse(rec["usedForValuation"])
        for key,doc in rec["documents"].items():
            self.assertEqual(doc["income"]["sha256"],obs["documents"][key]["sha256"])
            self.assertEqual(len(doc["notes"]["sha256"]),64)
        def replay(d):
            return notes.reconcile(obs,d["ownerEpsBasisWon"],d["equity"],d["finance"])
        gaps=replay(rec)["allocationResidualsWon"]
        self.assertEqual((gaps["current"],gaps["quarterEps"],gaps["movement"]),(1,1,84588))
        for field in ("expenseQuarterWon","expenseYtdWon","cashAddbackWon","cashNetWon","comparativeEndWon"):
            bad=deepcopy(rec)
            bad["finance"][field]+=1
            with self.assertRaises(source.Gap):
                replay(bad)
        bad=deepcopy(rec)
        bad["equity"]["recent"]["profit"]["ownerWon"]-=1
        with self.assertRaises(source.Gap):
            replay(bad)
        self.assertEqual(notes.review(obs,"issuer",lambda u:(_ for _ in ()).throw(TimeoutError()))["state"],"pending")

    def test_unit_period_and_correction_protection(self):
        sample=[[["(단위:원)"],["내역","당분기","전분기"],["3개월","누적"]*2,
                ["지배기업보통주지분순이익(손실)","(21)","100","13","82"]]]
        self.assertEqual(notes.cash_and_eps(sample,True),[-21,100])
        self.assertEqual(notes.cash_and_eps(sample,False),[13,82])
        with self.assertRaises(source.Gap):
            notes.cash_and_eps(sample*2,True)
        sample[0][0]=["(단위:천원)"]
        with self.assertRaises(source.Gap):
            notes.cash_and_eps(sample,True)
        doc=b'<title>X/Quarterly/2026.11.13</title><select id="family">rcpNo=20261113001062 rcpNo=20261210000001</select>'
        with self.assertRaises(source.Gap):
            source.bound_sections(lambda _:doc,"20261113001062","X","2026-09-30")

    def test_three_month_sign_and_comprehensive_section(self):
        d=source.parse_income(filing(),"2026-09-30")
        self.assertEqual([d[k]["ownerWon"] for k in ("quarter","current","priorQuarter","comparative")],[-8,11,2,5])
        self.assertEqual(d["quarter"]["totalWon"],-7)
        self.assertEqual(d["current"]["minorityWon"],-1)

    def test_wrong_period_unit_scope_sign_and_wrong_subtotal_never_pass(self):
        for before,after in (("3개월","누적"),("09.30","06.30"),("단위 : 원","단위 : 천원"),
                             ("연결 포괄","포괄"),("(8)","(9)"),("지배기업의소유주","계속영업지배기업의소유주"),
                             ("3분기순이익(손실)의귀속","총포괄손익의귀속")):
            with self.subTest(after=after):
                result=filing().replace(before,after)
                try:
                    x=source.parse_income(result,"2026-09-30")
                except source.Gap:
                    continue
                self.assertNotIn("ownerWon",x["current"])

    def test_blank_minority_never_fills_a_missing_parent(self):
        missing=filing().replace("<td>(8)</td>","<td></td>")
        with self.assertRaises(source.Gap):
            source.parse_income(missing,"2026-09-30")

    def test_originals_recheck_without_network_and_keep_unmatched_comparatives(self):
        book,screen=accounting.read(accounting.BOOK),accounting.read(accounting.SCAN)
        checked=0
        for r in book["records"].values():
            proof=r.get("originalAttribution")
            if not proof or proof["state"] not in ("matched","comparisonConflict"):
                continue
            raw=proof["documents"]
            self.assertFalse(proof["usedForValuation"])
            self.assertFalse(proof["executionEnabled"])
            for x in raw.values():
                self.assertEqual(len(x["sha256"]),64)
                self.assertEqual(x["source"],source.public(x["receipt"]))
            c=next((v for v in screen["items"] if v["code"]==r["code"] and v["recentReceipt"]==r["recentReceipt"] and
                    v["annualReceipt"]==proof["receipts"]["annual"] and v["scope"]==r["scope"]),None)
            if not c:
                continue
            self.assertEqual(source.compare(raw,r,c),proof["differences"])
            bad=deepcopy(raw)
            bad["recent"]["periods"]["current"]["ownerWon"]+=1
            with self.assertRaises(source.Gap):
                source.compare(bad,r,c)
            with self.assertRaises(source.Gap):
                source.compare(raw,r,c|{"annualReceipt":"20250102000001"})
            self.assertEqual(source.review(r,c,lambda url:(_ for _ in ()).throw(TimeoutError()))["state"],"sourceUnavailable")
            if r["code"]=="227950":
                self.assertEqual(proof["differences"]["current:allocationResidualWon"],1)
                self.assertEqual(proof["state"],"comparisonConflict")
            checked+=1
        if screen["updatedAt"].startswith("2026-12-24"):
            self.assertGreaterEqual(checked,4)

    def test_missing_source_does_not_leak_into_unrelated_issuer(self):
        for rc in ("1",None,"20261113001062?key=x","20261113001062/test"):
            with self.assertRaises(source.Gap):
                source.public(rc)
