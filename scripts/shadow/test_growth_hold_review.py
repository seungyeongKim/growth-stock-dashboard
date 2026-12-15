import unittest

from growth_hold_review import categorize


class HoldReview(unittest.TestCase):
    def test_collection_failure_does_not_conclude_weakness(self):
        classified = categorize(
            {"status": "held", "reasonCodes": ["filingFactsMissing", "autoDilutionUnresolved"]},
            {"status": "openDartRequestFailed"}, None, None)
        self.assertEqual([r["code"] for r in classified["collectionFailure"]], ["filingFetchFailed"])
        self.assertEqual([r["code"] for r in classified["interpretationNeeded"]], ["autoDilutionUnresolved"])
        self.assertEqual(classified["confirmedWeakness"], [])

    def test_missing_original_and_unconfirmed_scope_are_different(self):
        classified = categorize({"status": "held", "reasonCodes": ["autoScopeUnresolved", "autoStatementProofMissing"]},
                                None, None, {"receiptBasis": {"recent": {"issue": "originalMissingOrUnreadable"}}})
        self.assertEqual([r["code"] for r in classified["collectionFailure"]], ["originalFetchFailed"])
        self.assertEqual([r["code"] for r in classified["interpretationNeeded"]], ["autoScopeUnresolved"])

    def test_cutoff_exclusion_is_not_a_collection_failure(self):
        receipt = "20261215901617"
        classified = categorize({"status": "held", "reasonCodes": ["discoveryOriginalsIncomplete"]}, None,
                                {"originalDocuments": {receipt: {"issue": "originalDocumentOutsideCutoff"}}},
                                {"receiptBasis": {"recent": {"receipt": receipt, "issue": "originalMissingOrUnreadable"}}})
        self.assertEqual(classified["collectionFailure"], [])
        self.assertEqual([r["code"] for r in classified["interpretationNeeded"]], ["discoveryOriginalsIncomplete"])

    def test_verified_negative_cash_uses_exact_amount_and_period(self):
        receipt = "20261113000008"
        fields = {"cfoWon": 1000, "tangibleSpendWon": 800, "intangibleSpendWon": 200, "leaseSpendWon": 50}
        result = {"status": "held", "reasonCodes": ["normalizedCashOrEarningsNonPositive"]}
        facts = {"recentReceipt": receipt, "recent": fields, "periodEnd": "2026-09-30"}
        document = {"receipt": receipt, "source": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt}",
                    "cashMatch": dict.fromkeys(fields, True)}
        def classify(doc):
            return categorize(result, facts, None, {"receiptBasis": {"recent": doc}})
        proof, = classify(document)["confirmedWeakness"]
        self.assertEqual(proof["valueWon"], -50)
        self.assertEqual(proof["periodEnd"], "2026-09-30")
        self.assertEqual(classify(document | {"receipt": "20261113000000"})["confirmedWeakness"], [])
        self.assertEqual(classify(document | {"cashMatch": {}})["confirmedWeakness"], [])
        self.assertEqual(classify(document)["interpretationNeeded"][0]["code"], "normalizedCashOrEarningsNonPositive")
        self.assertIsNone(categorize({"status": "calculated"}, facts, None, None))
