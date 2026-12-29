import unittest
import copy
import growth_cash_handoff as h
import growth_auto_review as auto
import growth_accounting_review as archive


class CashHandoffTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book=archive.read(archive.BOOK)
        cls.feed=archive.read(archive.FEED)

    def test_saved_public_receipts_and_missing_fields(self):
        for code,item in self.feed["companies"].items():
            f=item.get("accountingFacts") or {}
            key=archive.identity(code,f.get("scope"),(f.get("receipts") or {}).get("recent"))
            row=self.book["records"].get(key,{})
            extra=row.get("dailyCashFollowup")
            if not extra or extra["asOf"]!=self.feed["asOf"]:
                continue
            self.assertFalse(extra["executionEnabled"] or extra["usedForValuation"])
            self.assertEqual(extra["periodEnd"],f["periodEnd"])
            self.assertEqual(extra["receipts"],f["receipts"])
            self.assertEqual(len(extra["gaps"])+len(extra.get("verifiedComparisons",[]))+extra["remaining"],extra["originalCount"])
            self.assertEqual(bool(extra["remaining"]),bool(extra["nextCheck"]))
            copyrow=copy.deepcopy(row)
            copyrow["scope"]="unknown"
            with self.assertRaises(ValueError):
                h.followup(copyrow,item,self.feed["asOf"],None)
            if not extra["proof"]:
                continue
            proof=extra["proof"]
            self.assertEqual(proof["receipts"],f["receipts"])
            for doc in proof["documents"].values():
                self.assertEqual(doc["versions"][0],doc["receipt"])
                self.assertEqual(len(doc["sha256"]),64)
                self.assertEqual(h.source.public(doc["receipt"]),doc["source"])
            facts=f|f["periods"]|{v:f["receipts"][k] for k,v in h.REFS.items()}
            if proof.get("verifiedNotes"):
                import growth_cash_notes as notes
                verified=proof["verifiedNotes"]
                self.assertEqual(verified["receipts"],proof["receipts"])
                self.assertFalse(verified["independentApproval"] or verified["executionEnabled"])
                richer=notes.enrich(facts,verified)
                for hit in proof["rows"]:
                    self.assertEqual(hit["won"],richer[hit["period"]][hit["field"]])
                    if hit["period"]=="prior":
                        self.assertEqual(hit["won"],richer["directPrior"][hit["field"]])
                self.assertEqual(facts["periods"],item["accountingFacts"]["periods"])
                self.assertEqual(set(extra["verifiedComparisons"]),{x["field"]for x in row["cashGaps"]["value"]["prior"]})
                mutated=copy.deepcopy(facts)
                p=next(iter(verified["supplements"]))
                k=next(iter(verified["supplements"][p]))
                mutated[p][k]=1
                with self.assertRaises(ValueError):
                    notes.enrich(mutated,verified)
                continue
            audit=(item["discovery"]["automaticReview"])
            docs=copy.deepcopy(audit["receiptBasis"])
            proof=h.reconcile(docs,facts,lambda *_:proof,item["name"])
            self.assertTrue(proof)
            gaps=auto.comparison_gaps(facts,docs,{},audit["checks"])
            self.assertEqual(len(gaps["cashRowsNeedingReview"])+len(gaps["priorComparisonsNeedingReview"]),extra["remaining"])
            self.assertEqual(bool(h.next_cash(gaps)),bool(extra["remaining"]))
            self.assertIsNone(h.reconcile(copy.deepcopy(audit["receiptBasis"]),facts,
                                          lambda *_:proof|{"scope":"wrong"},item["name"]))
            if proof["taxSubtotals"]:
                evidence=h.bind_tax({p:{h.TAX:facts[p][h.TAX],"receipt":facts[ref]}for p,ref in h.REFS.items()},proof,facts)
                self.assertEqual(h.paid_amount(evidence,facts,"annual"),-facts["annual"][h.TAX])
                changed=copy.deepcopy(evidence)
                changed["prior"]["paymentProof"]["comparison"][2]+=1
                with self.assertRaises(ValueError):
                    h.paid_amount(changed,facts,"annual")
                changed=copy.deepcopy(facts)
                changed["recentReceipt"]="20260101000100"
                with self.assertRaises(ValueError):
                    h.paid_amount(evidence,changed,"prior")

    def test_only_remaining_fields_and_dates(self):
        gaps={"scope":"CFS","cashRowsNeedingReview":[{"period":"prior","field":"intangibleSpendWon"}],
              "priorComparisonsNeedingReview":[{"field":"intangibleSpendWon"}]}
        self.assertIn("무형자산",h.next_cash(gaps))
        self.assertNotIn("유형자산",h.next_cash(gaps))
        self.assertNotIn("법인세",h.next_cash(gaps))
        self.assertIsNone(h.next_cash({"scope":"CFS"}))

    def test_subtotal_and_negative_sign_are_not_enough_without_two_periods(self):
        facts={k:{"cfoWon":80,h.TAX:-20} for k in ("annual","prior","recent","directPrior")}
        sums={k:[80,101,1,-2,-20] for k in ("annual","prior","recent","comparative")}
        self.assertEqual(h.signed_payment(facts,sums)["recent"],20)
        for period in sums:
            bad=copy.deepcopy(sums)
            bad[period][1]+=1
            with self.assertRaises(ValueError):
                h.signed_payment(facts,bad)
        facts["directPrior"][h.TAX]=20
        with self.assertRaises(ValueError):
            h.signed_payment(facts,sums)

    def test_outage_and_wrong_issuer_preserve_hold(self):
        def offline(url):
            raise TimeoutError()
        for read in (offline,lambda u:b"<title>wrong issuer</title>"):
            f={"scope":"CFS","periodEnd":"2026-09-30","recentReceipt":"20261103000001",
               "annualReceipt":"20260319000002","priorPeriodReceipt":"20251113000010",
               "recent":{"cfoWon":0},"annual":{},"prior":{}}
            result=h.session(read)("Company",f,{("recent","cfoWon")})
            self.assertFalse((result or {}).get("rows"))


    def test_live_engine_reuses_positive_payment_only_with_subtotals(self):
        from test_growth_auto_review import auto, official_fixture, fixture, engine, OBSERVED, POLICY, prices
        _,_,facts,review=fixture()
        facts["scope"]="CFS"
        facts["reportedShares"]["commonIssuedShares"]=1200
        for p,values in review["cashEvidence"].items():
            facts[p].update({k:values[k] for k in prices.CASH_FIELDS})
            facts[p][h.TAX]=-abs(facts[p][h.TAX])
        facts["directPrior"]=facts["prior"].copy()
        # Synthetic filing tables, with the operating subtotal closed in each column.
        flows={p:[facts[p]["cfoWon"],facts[p]["cfoWon"]-facts[p][h.TAX],0,0,facts[p][h.TAX]] for p in h.REFS}
        flows["comparative"]=flows["prior"].copy()
        packet={"executionEnabled":False,"periodEnd":facts["periodEnd"],"scope":facts["scope"],
                "receipts":{k:facts[v]for k,v in h.REFS.items()},"taxSubtotals":flows,
                "rows":[{"period":p,"field":h.TAX,"won":-facts[p][h.TAX]} for p in h.REFS]}
        displayed=copy.deepcopy(facts)
        for p in h.REFS:
            displayed[p][h.TAX]=-facts[p][h.TAX]
        raw=official_fixture(displayed)
        quote={"closeWon":8000,"listedShares":1200}
        def build(fetch):
            return auto.build(facts,raw,quote,OBSERVED,engine,engine.filings,viewer=fetch,issuer="Test")
        self.assertIsNone(build(None)[0])
        proof,audit=build(lambda *_:packet)
        self.assertTrue(audit["checks"]["cash"])
        self.assertFalse(audit["comparisonGaps"]["cashRowsNeedingReview"])
        self.assertNotIn("autoCashReconciliationPending",audit["reasonCodes"])
        self.assertIsNotNone(proof)
        self.assertFalse(prices.evaluate(facts,proof,quote,OBSERVED,POLICY,engine)["executionEligible"])
        tampered=copy.deepcopy(proof["cashEvidence"])
        tampered["recent"]["paymentProof"]["parts"][1]+=1
        with self.assertRaises(ValueError):
            h.paid_amount(tampered,facts,"recent")
        held,_=build(lambda *_:packet|{"scope":"OFS"})
        self.assertIsNone(held)
