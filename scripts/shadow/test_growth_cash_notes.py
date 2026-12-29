"""Offline controls for three independent original-report reconciliations."""
import copy
import unittest
from unittest.mock import patch

import growth_accounting_review as account
import growth_cash_handoff as h
import growth_cash_notes as n
import growth_owner_source as src


class CashNotesTests(unittest.TestCase):
    def test_blank_requires_two_subtotals_and_no_acquisition_in_the_asset_note(self):
        tb=[["","1","2"],["투자활동현금흐름","(25)","(25)"],["유형자산의취득","(30)","(30)"],
            ["보증금의감소","5","5"],["무형자산의취득","",""],["재무활동현금흐름","1","1"]]
        def assets(label):
            return [["구분",label+"분기"],["기초장부가액","취득","대체","상각/손상차손","기말장부가액"],
                    ["기타무형자산","80","-","-","(3)","77"],["합계","80","-","-","(3)","77"]]
        tabs=[(1,assets("당"),"(단위:천원)"),(3,assets("전"),"(단위:천원)")]
        self.assertEqual(n.no_purchase(tb,1,tabs,"prior")["won"],0)
        for row,col,change in ((1,1,"(26)"),(4,1,"(10)"),(4,0,"기타"),(3,0,"분류미확인")):
            other=copy.deepcopy(tb)
            other[row][col]=change
            with self.assertRaises(ValueError):
                n.no_purchase(other,1,tabs,"prior")
        for i in (2,3,4,5):
            other=copy.deepcopy(tabs)
            other[0][1][2][i]="1"
            with self.assertRaises(ValueError):
                n.no_purchase(tb,1,other,"prior")

    def test_lease_direction_unit_rounding_and_duplicate(self):
        tb=[["","1","2"],["재무활동현금흐름","(271,560,125)","(271,560,125)"],
            ["금융리스부채의상환","(271,560,125)","(271,560,125)"],["현금및현금성자산에대한환율변동효과","1","2"]]
        def group(t):
            return [["구분",t+"기초","재무활동현금흐름","비현금흐름",t+"분기말"],["이자비용","설정"],
                    ["리스부채(유동)","300,000","-","-","-","300,000"],
                    ["리스부채(비유동)","300,000","(271,560)","-","-","28,440"]]
        notes=[(4,group("당"),"(단위:천원)"),(6,group("전"),"(단위:천원)")]
        self.assertEqual(n.lease(tb,1,notes,"prior")["won"],271560125)
        for amount in ("(271,559)","(271,561)","271,560",""):
            changed=copy.deepcopy(notes)
            changed[0][1][3][2]=amount
            with self.assertRaises(ValueError):
                n.lease(tb,1,changed,"prior")
        with self.assertRaises(ValueError):
            n.lease(tb[:3]+tb[2:],1,notes,"prior")
        with self.assertRaises(ValueError):
            n.lease(tb,1,[(4,notes[0][1],"(단위:원)"),notes[1]],"prior")

    def test_split_rows_must_foot_and_must_not_include_property_or_double_count(self):
        tb=[["","1","2"],["투자활동현금흐름","(56)",""],["건물의취득","20",""],
            ["건설중인자산의증가","5",""],["투자부동산(건물)의취득","(30)",""],
            ["산업재산권의증가","1",""],["재무활동현금흐름","1","1"]]
        _,parts,subtotal=n.investment(tb,1)
        self.assertEqual(subtotal,-56)
        self.assertEqual(sum(parts[n.PPE].values()),25)
        self.assertEqual(sum(parts[n.IA].values()),1)
        with self.assertRaises(ValueError):
            n.investment(tb[:3]+tb[2:],1)
        with self.assertRaises(ValueError):
            n.investment(tb[:3]+tb[4:],1)
        tb[3][0]="분류되지않은현금유출"
        with self.assertRaises(ValueError):
            n.investment(tb,1)

    def test_comparison_and_correction_cannot_be_assumed(self):
        end="2026-09-30"
        def pair(p):
            return {"won":5,"sectionWon":100,"noteThousand":0} if p!="recent" else {"won":6,"sectionWon":101,"noteThousand":0}
        def original(p,k):
            return (p,{})
        with patch.object(n,"validate_period",side_effect=lambda body,nt,day,s,p,k:pair(p)):
            result,_=n.certify(original,dict(prior=end,annual=end,recent=end),"OFS","lease")
            self.assertEqual(result[n.LEASE]["prior"],5)
        def altered(body,nt,day,s,p,k):
            return pair(p)|({"won":6} if p=="comparison" else {})
        with patch.object(n,"validate_period",side_effect=altered):
            with self.assertRaises(ValueError):
                n.certify(original,dict(prior=end,annual=end,recent=end),"OFS","lease")
        main='<title>Sample/분기보고서/2025.11.13</title><select id="family"><option selected value="rcpNo=20251113000001">분기보고서</option><option value="rcpNo=20251118000004">[정정]분기보고서</option></select>'
        with self.assertRaises(src.Gap):
            src.bound_sections(lambda _:main.encode(),"20251113000001","Sample","2025-09-30","OFS")

    def test_public_packet_cannot_change_a_price_or_a_reported_amount(self):
        book,feed=account.read(account.BOOK),account.read(account.FEED)
        observed=set()
        for row in book["records"].values():
            extra=row.get("dailyCashFollowup") or {}
            proof=(extra.get("proof") or {}).get("verifiedNotes")
            if not proof or extra["asOf"]!=feed["asOf"]:
                continue
            observed.add(proof["method"])
            org=feed["companies"][row["code"]]
            self.assertEqual(org["status"],"held")
            f=org["accountingFacts"]
            facts=f|f["periods"]|{ref:f["receipts"][p] for p,ref in h.REFS.items()}|{"sources":org["sources"]}
            fresh=h.recover(facts,org["name"],lambda *_:{"originalComparison":proof})
            self.assertIsNot(fresh,facts)
            self.assertEqual(extra["remaining"],0)
            self.assertEqual(fresh["directPrior"],fresh["directPrior"]|{k:fresh["prior"][k] for k in proof["supplements"].get("directPrior",{})})
            for field in n.ROW_KEYS:
                self.assertIs(type(fresh["prior"][field]),int)
            self.assertIs(h.recover(facts,org["name"],None),facts)
            self.assertIs(h.recover(facts,"Wrong issuer",lambda *_:{"originalComparison":proof}),facts)
            self.assertIs(h.recover(facts,org["name"],lambda *_:{"originalComparison":proof|{"scope":"?"}}),facts)
            self.assertIs(h.recover(facts,org["name"],lambda *_:{"originalComparison":proof|{"periodEnd":"2026-06-30"}}),facts)
            self.assertEqual(f["periods"],org["accountingFacts"]["periods"])
        if feed["asOf"]=="2026-12-28" and all(cd in feed["companies"]for cd in ("005690","025560","220260")):
            self.assertEqual(observed,{"zero","components","lease"})
