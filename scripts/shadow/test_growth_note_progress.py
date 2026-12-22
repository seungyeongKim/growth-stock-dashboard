from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

import growth_note_progress as progress
from test_build_growth_paper_evidence import original
from growth_filing_notes import PUBLIC, inspect_item


RECEIPT = "20261116001006"
DAY_ONE = "2026-12-15"
DAY_TWO = "2026-12-16"
PAGE = progress.PAGE_SIZE
TOTAL = 2 * PAGE + 21


def archive(receipt=RECEIPT, changed="", total=TOTAL):
    return {receipt: original(receipt, changed + "".join(
        f"<P>일회성 처분이익 {i}억원을 인식하였습니다.</P>" for i in range(1, total + 1)))}


def indexed(receipt=RECEIPT, *, changed="", scope="OFS"):
    return inspect_item(archive(receipt, changed), receipt, scope, include_actionable_index=True)


class FilingNoteProgress(unittest.TestCase):
    def reserved_fixture(self):
        codes = ["000001", "000002"]
        first, _ = progress.advance(indexed(), None, DAY_ONE)
        old = {c: {"lastSeenOn": DAY_ONE, "documents": {RECEIPT: deepcopy(first)}} for c in codes}
        previous = {"executionEnabled": False, "filingNoteCheckpoint": progress.seal(old, DAY_ONE)}
        rows = {c: {"dartCorpCode": "01234567", "metrics": {"scope": "OFS", "recentReceipt": RECEIPT}} for c in codes}
        return codes, previous, rows

    def test_reserved_advance_uses_one_original_and_only_the_same_receipt(self):
        codes, previous, rows = self.reserved_fixture()
        updates, ledger = {}, progress.load(previous)
        fetch = Mock(return_value=archive()[RECEIPT])
        report = progress.resume_reserved(previous, rows, updates, ledger, DAY_TWO, fetch)
        fetch.assert_called_once_with(RECEIPT)
        self.assertEqual((report["state"], report["code"], report["indexedBefore"], report["indexedNow"],
                          report["previousRemaining"], report["remainingUnindexed"]), ("resumed", codes[0], PAGE, PAGE, PAGE + 21, 21))
        self.assertIs(report["priorCheckpointReused"], True)
        self.assertIs(report["clearedForValuation"], False)
        self.assertEqual(ledger[codes[1]], progress.load(previous)[codes[1]])
        report = progress.continuity(previous, updates, progress.seal(ledger, DAY_TWO), set(), DAY_TWO)
        self.assertEqual(report["states"], {"resumed": 1, "notSelectedThisRun": 1})
        self.assertEqual(report["indexedItemsThisRun"], PAGE)
        self.assertEqual(report["queueFlow"], {"previousRemainingItems": 2 * (PAGE + 21), "resumedItems": PAGE,
                                              "indexCompletedDocuments": 0, "newOrChangedPendingDocuments": 0,
                                              "newOrChangedPendingItems": 0})
        self.assertEqual(progress.resume_reserved(previous, rows, updates, ledger, DAY_TWO, fetch),
                         {"state": "reservedAlreadyAttemptedThisSession"})
        fetch.assert_called_once()

    def test_normal_progress_does_not_starve_parked_current_receipts(self):
        codes, previous, rows = self.reserved_fixture()
        ledger = progress.load(previous)
        doc, report = progress.advance(indexed(), ledger[codes[0]]["documents"][RECEIPT], DAY_TWO)
        ledger[codes[0]] = {"lastSeenOn": DAY_TWO, "documents": {RECEIPT: doc}}
        updates = {codes[0]: {RECEIPT: report}}
        fetch = Mock(return_value=archive()[RECEIPT])
        result = progress.resume_reserved(previous, rows, updates, ledger, DAY_TWO, fetch)
        self.assertEqual((result["state"], result["code"]), ("resumed", codes[1]))
        self.assertFalse(result["clearedForValuation"])
        fetch.assert_called_once_with(RECEIPT)
        self.assertEqual(progress.continuity(previous, updates, progress.seal(ledger, DAY_TWO), set(), DAY_TWO)["states"],
                         {"resumed": 2})
        # A subsequent same-session capture must retain the reservation marker.
        saved = ledger[codes[1]]["documents"][RECEIPT]
        captured, _ = progress.advance(indexed(), saved, DAY_TWO)
        self.assertEqual(captured, saved)
        self.assertEqual(progress.resume_reserved(previous, rows, updates, ledger, DAY_TWO, fetch),
                         {"state": "reservedAlreadyAttemptedThisSession"})
        fetch.assert_called_once()

    def test_pending_checkpoints_survive_candidate_turnover_and_cache_age(self):
        codes, previous, rows = self.reserved_fixture()
        old = progress.load(previous)
        pending = old[codes[0]]["documents"][RECEIPT]
        complete = pending | {"offset": pending["total"]}
        expired = "2027-02-01"
        # Newer completed checkpoints may fill the cache, not evict unfinished work.
        current = {f"1{i:05d}": {"lastSeenOn": expired, "documents": {RECEIPT: complete}}
                   for i in range(progress.ISSUER_LIMIT + 5)}
        saved = progress.seal(old | current, expired)
        self.assertEqual(len(saved["issuers"]), progress.ISSUER_LIMIT)
        self.assertTrue(all(saved["issuers"][c] == old[c] for c in codes))
        report = progress.continuity(previous, {}, saved, set(), expired)
        self.assertEqual(report["states"], {"notSelectedThisRun": 2})
        self.assertEqual((report["remainingIssuers"], report["olderThanRetentionWindowDocuments"]), (2, 2))
        self.assertEqual(progress.reserve_issuers(previous, rows, set(), expired), codes)
        fetch = Mock(return_value=archive()[RECEIPT])
        resumed = progress.resume_reserved(previous, rows, {}, progress.load(previous), expired, fetch)
        self.assertEqual((resumed["state"], resumed["code"], resumed["indexedBefore"]), ("resumed", codes[0], PAGE))
        # The active backlog may exceed the completed-cache budget without losing a document.
        overflow = {c: row | {"documents": {RECEIPT: pending}} for c, row in current.items()}
        retained = progress.seal(old | overflow, expired)["issuers"]
        self.assertEqual(retained, old | overflow)
        self.assertEqual(progress.continuity(previous, {}, {"issuers": {}}, set(), expired)["states"],
                         {"checkpointNotRetained": 2})

    def test_reserved_rotation_and_identity_change_do_not_advance_or_reuse(self):
        a, previous, rows = self.reserved_fixture()
        updates, ledger = {}, progress.load(previous)
        source = Mock(return_value=archive(changed="<P>정정 내용</P>")[RECEIPT])
        result = progress.resume_reserved(previous, rows, updates, ledger, DAY_TWO, source)
        self.assertEqual((result["state"], result["indexedNow"], ledger[a[0]]["documents"][RECEIPT]["offset"]),
                         ("documentOrScopeChanged", 0, PAGE))
        checkpoint = progress.seal(ledger, DAY_TWO)
        previous = previous | {"filingNoteCheckpoint": checkpoint}
        source.side_effect = OSError("unavailable")
        updates = {}
        result = progress.resume_reserved(previous, rows, updates, ledger, "2026-12-17", source)
        self.assertEqual((result["state"], result["code"]), ("originalUnavailable", a[1]))
        self.assertEqual(ledger[a[1]]["documents"][RECEIPT]["offset"], PAGE)

    def test_reserved_skips_replaced_receipts_or_scope_and_does_not_redownload_a_capture(self):
        codes, previous, rows = self.reserved_fixture()
        source = Mock(side_effect=AssertionError("no extra request"))
        rows[codes[0]]["metrics"]["scope"] = "CFS"
        rows[codes[1]]["metrics"]["recentReceipt"] = "20261117000001"
        ledger, updates = progress.load(previous), {}
        report = progress.resume_reserved(previous, rows, updates, ledger, DAY_TWO, source)
        self.assertEqual(report, {"state": "noEligibleCurrentReceipt"})
        rows[codes[1]]["metrics"]["annualReceipt"] = RECEIPT
        report = progress.resume_reserved(previous, rows, updates, ledger, DAY_TWO, source,
                                          captures={codes[1]: {"originalDocuments": archive()}})
        self.assertEqual((report["state"], report["code"]), ("resumed", codes[1]))
        source.assert_not_called()

    def test_restart_reads_the_next_page_not_the_first_page(self):
        doc = indexed()
        first, a = progress.advance(doc, None, DAY_ONE)
        second, b = progress.advance(indexed(), first, DAY_TWO)
        self.assertEqual((a["indexedBefore"], a["indexedNow"], a["remainingUnindexed"]), (0, PAGE, PAGE + 21))
        self.assertEqual((b["indexedBefore"], b["indexedNow"], b["remainingUnindexed"]), (PAGE, PAGE, 21))
        self.assertTrue(b["priorCheckpointReused"])
        self.assertFalse({r["id"] for r in a["page"]} & {r["id"] for r in b["page"]})
        _, c = progress.advance(indexed(), second, "2026-12-17")
        self.assertEqual(c["status"], "awaitingSemanticReview")
        self.assertEqual(c["remainingUnindexed"], 0)
        self.assertTrue(c["requiresSemanticReview"])
        self.assertFalse(c["clearedForValuation"])
        self.assertEqual(len(inspect_item(archive(), RECEIPT, "OFS")["findings"]), 12)

    def test_legacy_24_item_checkpoint_completes_deterministic_index_without_approving_earnings(self):
        doc = inspect_item(archive(total=160), RECEIPT, "OFS", include_actionable_index=True)
        with patch.object(progress, "PAGE_SIZE", 24):
            prior, _ = progress.advance(doc, None, DAY_ONE)
        # Earlier published checkpoints did not yet include the reconstructed decision manifest.
        prior = {k: v for k, v in prior.items() if k not in {"reviewedFindings", "decisionSha256", "resolutionVersion"}}
        self.assertFalse(progress.review_index(doc, prior, DAY_TWO)["indexComplete"])
        saved, report = progress.advance(doc, prior, DAY_TWO)
        self.assertEqual((report["indexedBefore"], report["indexedNow"], report["remainingUnindexed"]), (24, 136, 0))
        self.assertEqual(len(report["page"]), 136)
        self.assertTrue(report["priorCheckpointReused"])
        self.assertTrue(report["requiresSemanticReview"])
        self.assertFalse(report["clearedForValuation"])
        index = progress.review_index(doc, saved, DAY_TWO)
        self.assertTrue(index["checkpointValidated"])
        self.assertTrue(index["indexComplete"])
        self.assertEqual(index["topics"]["earnings"]["unresolved"], 160)
        self.assertEqual(progress.review_work({RECEIPT: report}, {"checks": {"earnings": False}})["topics"]["earnings"]["state"],
                         "interpretationPending")

        new_doc, new_report = progress.advance(indexed(), None, DAY_TWO)
        previous = {"executionEnabled": False, "filingNoteCheckpoint": progress.seal({
            "000001": {"lastSeenOn": DAY_ONE, "documents": {RECEIPT: prior}}}, DAY_ONE)}
        current = progress.seal({"000001": {"lastSeenOn": DAY_TWO, "documents": {RECEIPT: saved}},
                                 "000002": {"lastSeenOn": DAY_TWO, "documents": {RECEIPT: new_doc}}}, DAY_TWO)
        flow = progress.continuity(previous, {"000001": {RECEIPT: report}, "000002": {RECEIPT: new_report}},
                                   current, {"000001", "000002"}, DAY_TWO)["queueFlow"]
        self.assertEqual(flow, {"previousRemainingItems": 136, "resumedItems": 136, "indexCompletedDocuments": 1,
                                "newOrChangedPendingDocuments": 1, "newOrChangedPendingItems": PAGE + 21})

    def test_complete_current_original_can_exceed_retained_preview_limit(self):
        doc = indexed()
        with patch.object(progress, "MAX_REVIEWED_FINDINGS", 5):
            first, _ = progress.advance(doc, None, DAY_ONE)
            second, _ = progress.advance(doc, first, DAY_TWO)
            complete, _ = progress.advance(doc, second, "2026-12-17")
            report = progress.review_index(doc, complete, "2026-12-17")
            self.assertTrue(report["indexComplete"])
            self.assertTrue(report["retainedPreviewLimited"])
            self.assertEqual(report["topics"]["earnings"]["unresolved"], TOTAL)
            self.assertEqual(len(complete["reviewedFindings"]), 5)
            self.assertIsNone(progress.retained_event(complete, RECEIPT, "OFS", "2026-12-17"))

    def test_zero_rule_never_treats_blanks_dashes_mixed_values_or_wrong_scope_as_proof(self):
        rule = progress.notes.automatic_resolution
        def check(cells, region="연결재무제표주석"):
            return rule(cells, "CFS", region, "earnings", "amountForNormalizationReview", "row")
        self.assertEqual(check(["유형자산처분이익", "0원", "0천원"]), "explicitZeroReportedLine")
        for value in ("-", "", "1원", "0", "(0원)"):
            self.assertIsNone(check(["유형자산처분이익", "0원", value]))
        self.assertIsNone(check(["유형자산처분이익", "0원"], "재무제표주석"))
        self.assertIsNone(check(["다른 평가이익", "0원"]))

    def test_work_keeps_source_indexing_and_interpretation_separate(self):
        doc = indexed()
        first, start = progress.advance(doc, None, DAY_ONE)
        second, next_page = progress.advance(doc, first, DAY_TWO)
        _, complete = progress.advance(doc, second, "2026-12-17")
        absent = "20260301001234"
        audit = {"checks": {"earnings": False, "dilution": False}, "receiptBasis": {
            "recent": {"receipt": RECEIPT}, "annual": {"receipt": absent, "issue": "originalMissingOrUnreadable"}}}
        for summary, position in ((start, PAGE + 1), (next_page, 2 * PAGE + 1)):
            work = progress.review_work({RECEIPT: summary}, audit)
            topic = work["topics"]["earnings"]
            self.assertEqual(topic["state"], "indexPending")
            self.assertEqual(topic["nextIndex"], {"receipt": RECEIPT, "position": position})
            self.assertEqual(topic["indexed"], position - 1)
            self.assertEqual(topic["documents"][0]["period"], "recent")
            self.assertEqual(work["topics"]["dilution"]["state"], "basisUnverified")
            self.assertEqual(work["sourceGaps"], [{"receipt": absent, "state": "originalMissingOrUnreadable"}])
        work = progress.review_work({RECEIPT: complete}, audit)
        topic = work["topics"]["earnings"]
        self.assertEqual((topic["state"], topic["indexed"], topic["remaining"]), ("interpretationPending", TOTAL, 0))
        self.assertEqual(topic["nextComparison"]["receipt"], RECEIPT)
        self.assertFalse(work["usedForValuation"])

    def test_parked_issuer_budget_rotates_after_identity_check(self):
        codes, previous, rows = self.reserved_fixture()
        previous["filingNoteCheckpoint"]["issuers"][codes[0]]["lastIdentityCheckedOn"] = DAY_TWO
        self.assertEqual(progress.reserve_issuers(previous, rows, set(), DAY_TWO), [codes[1]])
        self.assertEqual(progress.reserve_issuers(previous, rows, {codes[1]}, DAY_TWO), [])
        self.assertEqual(progress.reserve_issuers(previous, rows, set(), "2026-12-17"), codes[::-1])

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
        self.assertEqual(progress.seal({"000001": state}, "2027-02-01")["issuers"], {"000001": state})
        done = deepcopy(state)
        done["documents"][RECEIPT]["offset"] = done["documents"][RECEIPT]["total"]
        self.assertEqual(progress.seal({"000001": done}, "2027-02-01")["issuers"], {})

    def test_continuity_distinguishes_resumed_waiting_archive_failure_and_reset(self):
        first, _ = progress.advance(indexed(), None, DAY_ONE)
        second, resumed = progress.advance(indexed(), first, DAY_TWO)
        changed, reset = progress.advance(indexed(changed="<P>정정 내용 추가</P>"), first, DAY_TWO)
        _, damaged = progress.advance(indexed(), first | {"prefixSha256": "invalid"}, DAY_TWO)
        codes = [f"00000{i}" for i in range(1, 7)]
        old = {code: {"lastSeenOn": DAY_ONE, "documents": {RECEIPT: first}} for code in codes}
        previous = {"executionEnabled": False, "filingNoteCheckpoint": progress.seal(old, DAY_ONE)}
        next_ = old | {
            code: {"lastSeenOn": DAY_TWO, "documents": {RECEIPT: doc}}
            for code, doc in ((codes[0], second), (codes[3], changed))}
        updates = {codes[0]: {RECEIPT: resumed}, codes[2]: {RECEIPT: {"status": "sourceUnavailable", "indexedNow": 0}},
                   codes[3]: {RECEIPT: reset}, codes[4]: {RECEIPT: damaged}}
        report = progress.continuity(previous, updates, progress.seal(next_, DAY_TWO), set(codes) - {codes[1]}, DAY_TWO)
        self.assertEqual(report["states"], {"resumed": 1, "notSelectedThisRun": 1, "originalUnavailable": 1,
                                           "documentOrScopeChanged": 1, "continuityMismatch": 1,
                                           "receiptNotInCurrentCapture": 1})
        self.assertEqual(report["previouslyOpenDocuments"], 6)
        self.assertEqual(report["remainingDocuments"], 6)
        self.assertEqual(report["remainingItems"], 6 * (PAGE + 21) - PAGE)
        self.assertFalse(report["executionEnabled"])

    def test_same_session_does_not_count_as_resumed_and_index_version_change_is_not_an_error(self):
        first, _ = progress.advance(indexed(), None, DAY_ONE)
        saved, reported = progress.advance(indexed(), first, DAY_ONE)
        self.assertEqual(progress.continuation_state(first, reported, saved, attempted=True, day=DAY_ONE),
                         "alreadyIndexedThisSession")
        self.assertEqual(progress.continuation_state(first, reported, saved | {"indexVersion": "new"},
                                                     attempted=True, day=DAY_ONE), "indexChanged")
