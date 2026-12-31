"""Exercise both sides of the downloaded DART statements without network access."""
from pathlib import Path
from copy import deepcopy
import json
import unittest

import growth_interim_cash as cash


class InterimCash(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        book=json.loads((Path(__file__).resolve().parents[2]/"data/growth-accounting-evidence.json").read_bytes())
        cls.entries={r["code"]:r for r in book["records"].values()
                     if (r.get("interimOriginals") or {}).get("cashDocuments") and r["periodEnd"]=="2026-09-30"}

    def inputs(self, code):
        if code not in self.entries:
            self.skipTest("not in current published packet")
        row=deepcopy(self.entries[code])
        return row["interimOriginals"]["cashDocuments"],row["reportedApi"]["value"],row

    def test_same_receipt_both_years_and_no_authorization(self):
        for code,amount in {"000660":113251145000000,"053610":1769688619,"089970":85482068090,
                            "098120":-2811071711,"219130":9489180412,"389260":48028095727}.items():
            with self.subTest(code=code):
                pair,api,row=self.inputs(code)
                result=cash.match(pair,api,row)
                self.assertIs(result["executionEnabled"],False)
                self.assertIs(result["usedForValuation"],False)
                self.assertEqual(result["periods"]["recent"]["cashAfterInvestmentAndFinancingLeaseWon"],amount)
                api["periods"]["directPrior"]["cfoWon"]+=1
                with self.assertRaisesRegex(ValueError,"cashApiMismatch"):
                    cash.match(pair,api,row)

    def test_missing_lease_field_is_not_zero(self):
        pair,api,row=self.inputs("053610")
        self.assertEqual(cash.match(pair,api,row)["periods"]["prior"]["leaseSpendWon"],239618978)
        cash.find(pair["recent"]["financing"],cash.LEASE)[2]="(239,618,979)"
        with self.assertRaisesRegex(ValueError,"cashColumnsMismatch"):
            cash.match(pair,api,row)

    def test_positive_details_require_reconciled_subtotals(self):
        pair,api,row=self.inputs("389260")
        cash.find(pair["recent"]["investing"],cash.PPE)[1]="6,052,735,730"
        with self.assertRaisesRegex(ValueError,"outflowSubtotal"):
            cash.match(pair,api,row)

    def test_split_must_not_disappear(self):
        pair,api,row=self.inputs("098120")
        self.assertEqual(cash.match(pair,api,row)["periods"]["recent"]["constructionWon"],2662250306)
        cash.find(pair["recent"]["investing"],cash.CIP)[1]=""
        with self.assertRaises(ValueError):
            cash.match(pair,api,row)

    def test_missing_intangibles_require_two_notes_and_complete_subtotals(self):
        for case in ("rollforward","subtotal","source"):
            pair,api,row=self.inputs("219130")
            if case=="rollforward":
                pair["prior"]["note"]["balancesThousand"][0][2]+=1
            elif case=="subtotal":
                pair["recent"]["investing"][0][1]="0"
            else:
                pair["recent"]["note"]["document"]["versions"].append("20261224000001")
            with self.assertRaises(ValueError):
                cash.match(pair,api,row)

    def test_reclassification_is_not_an_approval(self):
        pair,api,row=self.inputs("493330")
        with self.assertRaisesRegex(ValueError,"leaseNoteConflict"):
            cash.match(pair,api,row)
        pair["prior"]["note"]["currentLeaseThousand"][1]+=10
        with self.assertRaisesRegex(ValueError,"leaseBridgeMismatch"):
            cash.match(pair,api,row)
