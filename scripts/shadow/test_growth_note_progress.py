from copy import deepcopy
import unittest
from unittest.mock import patch

import growth_note_progress as progress
from test_build_growth_paper_evidence import original
from growth_filing_notes import PUBLIC, inspect_item


RECEIPT = "20261116001006"
DAY_ONE = "2026-12-15"
DAY_TWO = "2026-12-16"


def archive(receipt=RECEIPT, changed=""):
    return {receipt: original(receipt, changed + "".join(
        f"<P>일회성 처분이익 {i}억원을 인식하였습니다.</P>" for i in range(1, 70)))}


def indexed(receipt=RECEIPT, *, changed="", scope="OFS"):
    return inspect_item(archive(receipt, changed), receipt, scope, include_actionable_index=True)


class FilingNoteProgress(unittest.TestCase):
    def test_restart_reads_the_next_page_not_the_first_page(self):
        doc = indexed()
        first, a = progress.advance(doc, None, DAY_ONE)
        second, b = progress.advance(indexed(), first, DAY_TWO)
        self.assertEqual((a["indexedBefore"], a["indexedNow"], a["remainingUnindexed"]), (0, 24, 45))
        self.assertEqual((b["indexedBefore"], b["indexedNow"], b["remainingUnindexed"]), (24, 24, 21))
        self.assertTrue(b["priorCheckpointReused"])
        self.assertFalse({r["id"] for r in a["page"]} & {r["id"] for r in b["page"]})
        _, c = progress.advance(indexed(), second, "2026-12-17")
        self.assertEqual(c["status"], "awaitingSemanticReview")
        self.assertEqual(c["remainingUnindexed"], 0)
        self.assertTrue(c["requiresSemanticReview"])
        self.assertFalse(c["clearedForValuation"])
        self.assertEqual(len(inspect_item(archive(), RECEIPT, "OFS")["findings"]), 12)

    def test_same_session_is_idempotent_and_corrections_scope_and_hash_reset(self):
        prior, _ = progress.advance(indexed(), None, DAY_ONE)
        after, same = progress.advance(indexed(), prior, DAY_ONE)
        self.assertEqual(after, prior)
        self.assertTrue(same["sameSessionReuse"])
        self.assertEqual(same["indexedNow"], 0)
        for document, state in ((indexed(changed="<P>본문 정정</P>"), prior),
                                (indexed("20261117000001"), prior), (indexed(scope="CFS"), prior),
                                (indexed(), prior | {"prefixSha256": "invalid"})):
            with self.subTest(document=document["receipt"]):
                _, result = progress.advance(document, state, DAY_TWO)
                self.assertEqual(result["indexedBefore"], 0)
                self.assertTrue(result["resetCheckpoint"])

    def test_public_checkpoint_ignores_same_day_and_preserves_progress_if_fetch_fails(self):
        facts = {"ttm": {"salesWon": 1}, "scope": "OFS", "recentReceipt": RECEIPT,
                 "annualReceipt": DAY_ONE.replace("-", "")+"012345"}
        state, one = progress.update({"originalDocuments": archive()}, facts, None, DAY_ONE)
        self.assertEqual(set(one), {RECEIPT})
        self.assertEqual(one[RECEIPT]["source"], PUBLIC + RECEIPT)
        next_state, two = progress.update({"originalDocuments": {RECEIPT: {}}}, facts, deepcopy(state), DAY_TWO)
        self.assertEqual(next_state["documents"][RECEIPT], state["documents"][RECEIPT])
        self.assertIsNone(two[RECEIPT]["remainingUnindexed"])
        self.assertEqual(two[RECEIPT]["status"], "sourceUnavailable")
        saved = progress.seal({"000001": state}, DAY_ONE)
        self.assertEqual(progress.load({"executionEnabled": False, "filingNoteCheckpoint": saved}), {"000001": state})
        self.assertEqual(progress.load({"executionEnabled": True, "filingNoteCheckpoint": saved}), {})
        self.assertEqual(progress.seal({"000001": state}, "2026-12-31")["issuers"], {"000001": state})
        self.assertEqual(progress.seal({"000001": state}, "2027-02-01")["issuers"], {})
