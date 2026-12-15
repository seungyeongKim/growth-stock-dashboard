import unittest

from audit_growth_statement_sections import compare, sections


RECEIPT = "20261116001006"


def node(title, position="0", receipt=RECEIPT):
    fields = {"text": title, "rcpNo": receipt, "dcmNo": "12345678", "eleId": "24", "offset": position,
              "length": "200", "dtd": "dart4.xsd"}
    return "var node2 = {};\n" + "\n".join(f'''node2['{key}'] = "{value}";''' for key, value in fields.items())


class PublicStatementAudit(unittest.TestCase):
    def test_dated_scope_and_unique_statement_required(self):
        cash = node("2-5. 연결현금흐름표")
        separate = node("4-5. 현금흐름표", "14")
        wrong_receipt = node("2-3. 연결포괄손익계산서", receipt="20261113000182")
        tree = "\n".join([cash, separate, wrong_receipt, node("2-4. 연결재무제표 주석")])
        self.assertEqual(set(sections(tree, RECEIPT, "CFS")), {"cash"})
        self.assertEqual(sections(tree, RECEIPT, "OFS")["cash"][1]["offset"], "14")
        self.assertEqual(sections(tree + "\n" + cash, RECEIPT, "CFS"), {})

    def test_public_amount_does_not_fill_unverified_original_comparison(self):
        found = {"cash": {"rows": {"cfoWon": {"won": 100}, "leaseSpendWon": {"won": 0}}}}
        old = {"cashRows": {"cfoWon": {"won": 90}, "leaseSpendWon": {"won": 0}},
               "cashMatch": {"cfoWon": True, "leaseSpendWon": False}}
        rows = compare(found, RECEIPT, old)
        self.assertEqual(rows["cfoWon"]["state"], "amountMismatch")
        self.assertEqual(rows["leaseSpendWon"]["state"], "archivedComparisonUnverified")
        self.assertIsNone(rows["leaseSpendWon"]["archivedMatchedWon"])
        self.assertEqual(rows["pretaxWon"]["state"], "publicRowUnverified")
