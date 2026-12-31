"""Research-only separation of the latest quarter, cumulative cash and the review queue."""
import copy
from datetime import date, timedelta
import json
from pathlib import Path
import unittest
from types import SimpleNamespace

import growth_persistence as p
import growth_hold_rechecks as queue


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.day=date(2026,12,30)
        self.code="111111"
        old={"salesWon":100,"operatingWon":10}
        now={"salesWon":130,"operatingWon":18}
        self.q=p.momentum.compare_interim(now,old,{"salesWon":365,"operatingWon":46},
                                          {"salesWon":300,"operatingWon":30})
        self.momentum={"schema":1,"basis":"reconciledReportedQuarterAndCumulativeApi","usedForValuation":False,
                       "periodEnd":"2026-09-30","recentReceipt":"20261113000182","priorReceipt":"20251113000181","scope":"CFS"} | self.q
        self.facts={"basis":"reportedDartStatementRows","scope":"CFS","periodEnd":"2026-09-30","usedForValuation":False,
                    "observedOn":str(self.day),"receipts":{"recent":"20261113000182","prior":"20251113000181"},
                    "directPriorMatchedFields":["salesWon","operatingWon"],
                    "periods":{"recent":{"salesWon":365,"operatingWon":46},"prior":{"salesWon":300,"operatingWon":30},
                               "directPrior":{"salesWon":300,"operatingWon":30}}}
        self.row={"name":"test","accountingFacts":self.facts,"thesisReview":{"quarterMomentum":self.momentum},
                  "discovery":{"sourceEvidenceReady":True,"automaticReview":{"checks":{"events":True}}}}

    def test_failed_matching_never_supplies_a_positive_hint(self):
        self.assertEqual(p.review_row(self.row,self.day)["state"],"cashPending")
        for path,value in [(("accountingFacts","periods","directPrior","operatingWon"),29),
                           (("accountingFacts","periods","recent","salesWon"),364),
                           (("accountingFacts","usedForValuation"),True),
                           (("thesisReview","quarterMomentum","scope"),"OFS"),
                           (("thesisReview","quarterMomentum","latestQuarter","prior","operatingWon"),0),
                           (("thesisReview","quarterMomentum","latestQuarter","operatingProfitGrowthPct"),999),
                           (("thesisReview","quarterMomentum","recentReceipt"),"20270101000001")]:
            r=copy.deepcopy(self.row)
            t=r
            for key in path[:-1]:
                t=t[key]
            t[path[-1]]=value
            self.assertEqual(p.review_row(r,self.day),{"state":p.NO_DATA})

    def test_separate_comparison_uses_full_precision_and_rejects_cash_deterioration(self):
        from unittest.mock import patch
        for amount,expected in [(-1,"cashDeficit"),(0,"cashDeficit"),(10,"cashLag"),(12,"cashLag"),(15,p.JOINT)]:
            with patch.object(p,"matched_cash",return_value=(10,amount)):
                self.assertEqual(p.review_row(self.row,self.day)["state"],expected)
        self.row["discovery"]["automaticReview"]["checks"]["events"]=False
        with patch.object(p,"matched_cash",return_value=(10,15)):
            self.assertEqual(p.review_row(self.row,self.day)["state"],"documentPending")

    def test_ytd_can_hide_a_loss_in_the_final_period_and_is_not_repeated_growth(self):
        z=p.momentum.compare_interim({"salesWon":75,"operatingWon":-3},{"salesWon":100,"operatingWon":10},
                                   self.facts["periods"]["recent"],self.facts["periods"]["prior"])
        self.momentum.update(z)
        result=p.review_row(self.row,self.day)
        self.assertEqual(result["state"],p.CRITICAL)
        self.assertTrue(result["ytdProfitUp"])
        self.assertFalse(result["twoWindows"])

    def test_hold_capacity_and_review_limits_are_different(self):
        state={str(i).zfill(6):{"lastSeen":str(self.day),"lastChecked":"2026-12-14",
              "pinned":i<12,"nextCheckOn":"2026-12-28"} for i in range(72)}
        self.assertEqual(len(queue.bounded(state)),72)
        state["000060"]["researchTie"]={"state":p.CRITICAL,"on":"2026-12-14","receipt":"20261113000001"}
        state["000059"]["researchTie"]={"state":p.JOINT,"on":"2026-12-14","receipt":"20261113000002"}
        chosen,waiting=queue.select(state,{},self.day,8)
        self.assertEqual([c for c in chosen if not state[c]["pinned"]],["000060","000059"])
        self.assertEqual(len(chosen),4)
        self.assertEqual(waiting,68)
        state["000061"]["lastChecked"]="2026-12-11"
        selected,_=queue.select(state,{"000062":["20261229000001"]},self.day,8)
        self.assertEqual([c for c in selected if not state[c]["pinned"]][:2],["000062","000061"])
        self.assertEqual(selected["000062"]["trigger"],"newFiling")
        state["000060"]["nextCheckOn"]="2027-01-15"
        self.assertNotIn("000060",queue.select(state,{},self.day,8)[0])
        self.assertNotIn("000059",queue.select(state,{},self.day+timedelta(days=31),8)[0])

    def test_public_feed_binds_proofs_for_both_packets_without_execution(self):
        repo=Path(__file__).resolve().parents[2]
        feed=json.loads((repo/"data/daily-valuation-review.json").read_text(encoding="utf8"))
        frozen=copy.deepcopy(feed)
        report=p.report(feed)
        self.assertEqual(feed,frozen)
        if report is None:
            return
        self.assertFalse(report["executionEnabled"] or report["usedForValuation"])
        self.assertEqual(set(report["items"]),set(p.candidates(feed)))
        if feed["asOf"]!="2026-12-30" or report["followupAt"]!="2026-12-31T03:25:08+09:00":
            return
        self.assertEqual(len(report["items"]),28)
        self.assertEqual(report["summary"][p.NO_DATA],12)
        self.assertEqual(report["summary"][p.JOINT],1)
        self.assertEqual(report["summary"][p.CRITICAL],1)
        e=SimpleNamespace(CODE=p.re.compile("[0-9A-Z]{6}"))
        ledger=queue.load(feed,{}, {}, self.day+timedelta(days=1), e)
        discovered={k for k,r in p.candidates(feed).items() if r.get("discovery")}
        self.assertEqual(len(discovered),16)
        self.assertTrue(discovered.issubset(ledger))
        self.assertEqual(ledger["458870"]["nextCheckOn"],feed["companies"]["458870"]["recheck"]["nextCheckOn"])
        self.assertTrue(all(ledger[c]["lastChecked"]==feed["asOf"] for c in discovered))
        isolated=copy.deepcopy(feed)
        isolated["scanFollowup"]["asOf"]="2026-12-29"
        self.assertEqual(len(p.candidates(isolated)),20)
        for key in ("recent","prior"):
            bad=copy.deepcopy(feed["companies"]["170920"])
            cash=bad["discovery"]["automaticReview"]["cashTrend"]
            cash["periods"][key]["receipt"]="20251201000001"
            self.assertEqual(p.review_row(bad,self.day)["state"],"cashPending")
