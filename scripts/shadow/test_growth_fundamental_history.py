from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

import growth_fundamental_history as history
import growth_issuer_sector_reference as issuer
import growth_review_prices as prices
import verify_growth_publication as verify
from test_growth_review_prices import fixture
from test_build_growth_paper_evidence import engine, OBSERVED
from test_run_growth_paper import POLICY


CORP = "12345678"


class FundamentalHistory(unittest.TestCase):
    def test_reviewed_loss_is_kept_without_market_price(self):
        _,_,facts,review = fixture()
        review["cashEvidence"]["recent"]["pretaxWon"] = 300_000_000
        hashes = {facts[k]:"a"*64 for k in ("annualReceipt","recentReceipt","priorPeriodReceipt")}
        result = prices.evaluate(facts,review,{"closeWon":8000,"listedShares":1200},OBSERVED,POLICY,engine)
        self.assertEqual(result["status"],"held")
        packet = history.capture("000001",CORP,facts,review,hashes,OBSERVED,POLICY,engine)
        self.assertIsNotNone(packet)
        self.assertLess(packet["periods"]["recent"]["stressedCashWon"],0)
        self.assertFalse(packet["usedForValuation"])
        self.assertIsNone(history.capture("000001",CORP,facts,review,{},OBSERVED,POLICY,engine))
        self.assertIsNone(history.capture("000001",CORP,facts,review|{"status":"hold"},hashes,OBSERVED,POLICY,engine))
        self.assertIsNone(history.capture("000001",CORP,facts,review|{"financialBasisSha256":"b"*64},hashes,OBSERVED,POLICY,engine))
        s = history.summarize([packet],"000001",CORP,facts["scope"],OBSERVED.date().isoformat(),current_basis=packet["basisId"])
        self.assertEqual(s["directlyLinkedSamePeriodCount"],2)
        self.assertFalse(s["threeYearPathObserved"])
        self.assertEqual(s["positiveBothPeriods"],1)

    @staticmethod
    def seed():
        return json.loads(history.SEED.read_bytes())[0]

    def test_archive_actual_normalized_comparison_is_not_a_three_year_forecast(self):
        p = self.seed()
        self.assertTrue(history.valid_packet(p))
        s = history.summarize([p],p["code"],p["corp"],p["scope"],"2026-12-22")
        self.assertEqual([v["adjustedOwnerWon"] for v in s["samePeriodPoints"]],[24540690686,30246295888])
        self.assertEqual([v["stressedCashWon"] for v in s["samePeriodPoints"]],[17122840453,8806109850])
        self.assertEqual(s["decliningCashComparisons"],1)
        self.assertFalse(s["threeYearPathObserved"])
        self.assertFalse(s["currentBasisObserved"])
        self.assertIsNone(history.summarize([p],p["code"],p["corp"],"CFS","2026-12-22"))
        tampered=deepcopy(p)
        tampered["periods"]["recent"]["stressedCashWon"]+=1
        self.assertFalse(history.valid_packet(tampered))

    def test_longitudinal_chain_requires_exact_prior_receipt_and_amounts(self):
        p = self.seed()
        def seal(r):
            r["basisId"]=history.normalized.digest({k:v for k,v in r.items() if k not in {"basisId","firstObservedOn","reviewSession","archiveProof"}})
            return r
        def shift(old):
            q=deepcopy(old)
            q.pop("archiveProof",None)
            y=int(q["periodEnd"][:4])+1
            q["periodEnd"]=f"{y}-09-30"
            q["reviewSession"]=q["firstObservedOn"]=f"{y}-12-22"
            for k in ("annual","recent"):
                a=q["periods"][k]
                a["periodEnd"]=f"{int(a['periodEnd'][:4])+1}{a['periodEnd'][4:]}"
                a["receipt"]=str(int(a["receipt"][:4])+1)+a["receipt"][4:]
            q["periods"]["prior"]=deepcopy(old["periods"]["recent"])
            return seal(q)
        q=shift(p)
        r=shift(q)
        self.assertTrue(all(history.valid_packet(x) for x in (p,q,r)))
        s=history.summarize([p,q,r],p["code"],p["corp"],p["scope"],"2028-12-22")
        self.assertEqual(s["directlyLinkedSamePeriodCount"],4)
        self.assertTrue(s["threeYearPathObserved"])
        # Instead of misrepresenting a tax change, a different hash on the
        # directly compared report is a legitimate reason to stop the chain.
        q=shift(p)
        q["periods"]["recent"]["documentSha256"]="b"*64
        seal(q)
        s=history.summarize([p,q,r],p["code"],p["corp"],p["scope"],"2028-12-22")
        self.assertEqual(s["directlyLinkedSamePeriodCount"],2)

    def test_archive_annual_recoveries_and_seed_integrity(self):
        ref=issuer.load()["auditedAnnualSeries"]
        actual=issuer.investment_reference()
        hynix=issuer.annual_investment(ref["000660"],actual["000660"])["recovery"]
        vm=issuer.annual_investment(ref["089970"],actual["089970"])["recovery"]
        self.assertEqual(hynix["episodes"][0]["coveredOnYear"],2024)
        self.assertEqual(hynix["episodes"][0]["deficitWon"],8276691000000)
        self.assertEqual(vm["episodes"][0]["outstandingWon"],204207632)
        self.assertFalse(vm["projectPaybackVerified"])
        self.assertIsNone(issuer.annual_investment(ref["000660"],actual["089970"]))
        book=history.update({},"2026-12-22",[])
        self.assertTrue(history.valid_book(book))
        self.assertEqual(len(book["records"]),1)
        self.assertEqual(len(book["reportedCashRecords"]),12)
        self.assertEqual(history.update({"fundamentalHistory":book},"2026-12-22",[]),book)
        next_book=history.update({"fundamentalHistory":book},"2026-12-23",[])
        self.assertEqual(len(next_book["reportedCashRecords"]),16)
        self.assertTrue(history.valid_book(next_book))
        summary=history.cash_summary(book["reportedCashRecords"][next(c for c,ps in book["reportedCashRecords"].items() if ps[0]["code"]=="252990")],
                                    "252990",next(c for c,ps in book["reportedCashRecords"].items() if ps[0]["code"]=="252990"),"OFS","2026-12-22")
        self.assertEqual(summary["points"][0]["reportedPostInvestmentWon"],9651223338)
        feed={"asOf":"2026-12-22","fundamentalHistory":book,"companies":{}}
        verify.verify_fundamentals(feed,None)
        p=self.seed()
        normalized=history.summarize(book["records"][p["corp"]],p["code"],p["corp"],p["scope"],feed["asOf"])
        feed["companies"]={p["code"]:{"thesisReview":{"fundamentalHistory":normalized}},
                           "252990":{"thesisReview":{"annualCashHistory":summary}}}
        verify.verify_fundamentals(feed,None)
        corrupt=deepcopy(feed)
        corrupt["companies"][p["code"]]["thesisReview"]["fundamentalHistory"]["threeYearPathObserved"]=True
        with self.assertRaisesRegex(ValueError,"summary differs"):
            verify.verify_fundamentals(corrupt,None)
        broken=deepcopy(feed)
        broken["fundamentalHistory"]["records"]={}
        with self.assertRaisesRegex(ValueError,"evidence changed"):
            verify.verify_fundamentals(broken,feed)


if __name__=="__main__":
    unittest.main()
