"""Small DART table fixtures. No test contacts the live service."""
import unittest
from copy import deepcopy
import growth_owner_source as source
import growth_attribution_notes as notes
import growth_accounting_review as accounting
import growth_screen_recheck as screen_check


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
    def test_cash_positive_details_require_exact_outflow_and_correct_scope(self):
        head=table([["연결 현금흐름표"],["제 6 기 3분기 2026.01.01 부터 2026.09.30 까지"],
                    ["제 5 기 3분기 2025.01.01 부터 2025.09.30 까지"],["(단위 : 천원)"]])
        doc=head+table([["","제6기3분기","제5기3분기"],["영업활동현금흐름",50,30],
                      ["투자활동으로인한현금유출액","(12)","(6)"],["유형자산의취득",10,5],
                      ["무형자산의취득",2,1],["재무활동현금흐름",20,10]])
        def amounts(d):
            return screen_check.cash(d,"2026-09-30","CFS",1)[0]
        self.assertEqual(amounts(doc)["tangibleSpendWon"],10000)
        self.assertNotIn("leaseSpendWon",amounts(doc))
        self.assertNotIn("tangibleSpendWon",amounts(doc.replace("(12)","(11)")))
        with self.assertRaises(source.Gap):
            screen_check.cash(doc,"2026-09-30","OFS",1)

    def test_no_cash_total_with_comparative_or_api_conflict(self):
        v=dict(cfoWon=10,tangibleSpendWon=3,intangibleSpendWon=2,leaseSpendWon=1,taxFlowWon=-1)
        docs={"recent":{"values":v,"comparison":v.copy()},"prior":{"values":v.copy()}}
        row={"summary":{"cash":{"recent":{},"prior":{}}}}
        self.assertEqual(screen_check.cross_cash(docs,row)["afterSpendWon"],4)
        docs["prior"]["values"]["cfoWon"]+=1
        self.assertNotIn("afterSpendWon",screen_check.cross_cash(docs,row))
        docs["prior"]["values"]=v
        row["summary"]["cash"]["recent"]["apiAmounts"]={"leaseSpendWon":0}
        self.assertNotIn("afterSpendWon",screen_check.cross_cash(docs,row))

    def test_cash_timeout_never_installs_an_empty_review_on_a_new_screen(self):
        refs={"annual":"20260323000313","recent":"20261113001062","prior":"20251114001409"}
        old={"receipts":refs,"state":"comparisonConflict","noteReconciliation":{"status":"pending"}}
        row={"originalAttribution":deepcopy(old)}
        proof={"state":"sourceUnavailable","schema":1,"receipts":refs,"usedForValuation":False,
               "executionEnabled":False,"scope":"CFS","code":"123456","periodEnd":"2026-09-30"}
        from unittest.mock import patch
        with patch.object(screen_check,"supplement",side_effect=OSError()):
            screen_check.attach(row,{},proof,None,"2026-12-30T23:22:17+09:00")
            self.assertEqual(row["originalAttribution"],old)
            self.assertEqual(row["screenRecheck"]["issue"],"cashReviewPending")
            self.assertFalse(row["screenRecheck"]["usedForValuation"])

    def test_replay_public_receipts_not_inputs(self):
        book,market=accounting.read(accounting.BOOK),accounting.read(accounting.SCAN)
        for c in market["items"]:
            row=book["records"].get(accounting.identity(c["code"],c["scope"],c["recentReceipt"]),{})
            e=row.get("screenRecheck")
            if not e or len(e["documents"])!=2:
                continue
            self.assertFalse(e["usedForValuation"] or e["executionEnabled"])
            for k,doc in e["documents"].items():
                self.assertEqual(doc["receipt"],e["receipts"][k])
                self.assertEqual(doc["source"],source.public(doc["receipt"]))
                self.assertEqual(doc["versions"][0],doc["receipt"])
                self.assertEqual(len(doc["sha256"]),64)
            for k,v in screen_check.cross_cash(e["documents"],row).items():
                self.assertEqual(e[k],v)
            if "allocationSupport" in e:
                self.assertFalse(e["allocationSupport"]["statementClearance"])
                self.assertNotEqual(e["incomeState"],"matched")
            if e.get("conflicts") or e.get("missing"):
                self.assertNotEqual(len(e["verified"]),len(screen_check.PATTERNS))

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

    def test_currency_converts_before_comparing_and_unknown_units_fail(self):
        for unit,multiplier in (("원",1),("천원",1000),("백만원",1000000)):
            doc=filing().replace("단위 : 원","단위 : "+unit)
            self.assertEqual(source.parse_income(doc,"2026-09-30")["current"]["ownerWon"],11*multiplier)

    def test_wrong_period_unit_scope_sign_and_wrong_subtotal_never_pass(self):
        for before,after in (("3개월","누적"),("09.30","06.30"),("단위 : 원","단위 : 달러"),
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
