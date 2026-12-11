import base64
import io
import unittest
from zipfile import ZipFile

import growth_filing_notes as notes


RECEIPT = "20261113000528"


def archive(body, name=RECEIPT+".xml"):
    raw = io.BytesIO()
    with ZipFile(raw, "w") as f:
        f.writestr(name, body)
    return raw.getvalue()


class NotesTest(unittest.TestCase):
    def test_three_signal_types_and_contingent_receipts_differ(self):
        body = """<DOCUMENT><TITLE>2. 주요 제품 및 서비스</TITLE><TABLE>
        <TR><TD>기타매출</TD><TD>기술이전</TD><TD>마일스톤 등</TD><TD>51,065</TD><TD>81.23%</TD></TR>
        <TR><TD>계약조건</TD><TD>마일스톤 이벤트 달성 시 최대 100억원</TD></TR></TABLE>
        <TITLE>3. 연결재무제표 주석</TITLE>
        <P>2025.05 연결대상 종속회사 편입 (예시기업)</P>
        <TITLE>증권의 발행을 통한 자금조달에 관한 사항</TITLE>
        <TABLE><TR><TH>전환가액</TH><TH>전환가능주식수</TH></TR>
        <TR><TD>10,000</TD><TD>20,000</TD></TR></TABLE>
        <P>전환사채 발행 내역은 없습니다.</P></DOCUMENT>"""
        item = notes.archive_item(archive(body), RECEIPT)
        out = notes.read_notes({RECEIPT: item}, [RECEIPT], "CFS")
        self.assertEqual(out["status"], "notesForReview")
        required = [x for x in out["findings"] if x["requiresResolution"]]
        self.assertEqual({x["category"] for x in required}, {"scope", "earnings", "dilution"})
        row = next(x for x in required if x["category"] == "earnings")
        self.assertEqual(row["printedPercentTokens"], ["81.23%"])
        self.assertTrue(out["absenceIsNotClearance"])
        tentative = [x for x in out["findings"] if x["kind"] == "contingentTermsNotEarned"]
        self.assertTrue(tentative)
        self.assertFalse(tentative[0]["requiresResolution"])
        terms = next(x for x in required if x["kind"] == "alignedConversionTerms")
        self.assertEqual(terms["printedTermsCurrentUnverified"]["전환가능주식수"], "20,000")
        self.assertEqual(terms["source"], notes.PUBLIC+RECEIPT)

    def test_separate_note_does_not_silently_satisfy_consolidated_scope(self):
        html = "<P>5. 재무제표 주석</P><P>2026.06 전환사채를 100억원 발행하였습니다.</P>"
        report = notes.inspect(html, RECEIPT, notes.PUBLIC+RECEIPT, "CFS")
        self.assertFalse(report["statementNotesLocated"])
        self.assertFalse(report["findings"])

    def test_wrong_archive_and_entity_payload_are_refused(self):
        raw = archive("<DOCUMENT/>", "unrelated.xml")
        with self.assertRaisesRegex(ValueError, "UnavailableOrAmbiguous"):
            notes.archive_item(raw, RECEIPT)
        raw = archive('<!DOCTYPE x [<!ENTITY x "test">]><DOCUMENT/>')
        item = notes.archive_item(raw, RECEIPT)
        result = notes.read_notes({RECEIPT: item}, [RECEIPT], "CFS")
        self.assertEqual(result["gaps"][RECEIPT], "documentTextUnsupported")
        result = notes.read_notes({RECEIPT: item | {"zipBase64": base64.b64encode(b"new").decode()}}, [RECEIPT], "CFS")
        self.assertEqual(result["gaps"][RECEIPT], "documentArchiveHashMismatch")

    def test_match_limit_is_a_gap_not_a_clearance(self):
        body = "<P>3. 연결재무제표 주석</P>" + "".join(
            f"<P>20{i:02d}.01 전환사채를 100억원 발행하였습니다.</P>" for i in range(notes.LIMIT+1))
        item = notes.archive_item(archive(body), RECEIPT)
        result = notes.read_notes({RECEIPT: item}, [RECEIPT], "CFS")
        self.assertEqual(result["status"], "sourceNotesIncomplete")
        self.assertEqual(result["documents"][0]["truncatedActionable"], ["dilution"])

    def test_standard_issuance_summary_is_only_a_draft(self):
        notice = """<TITLE>전환사채권 발행결정</TITLE><TABLE>
        <TR><TD>신규 발행 사채권</TD><TD>1,000,000</TD><TD>10,000</TD><TD>(B)</TD><TD>100</TD></TR>
        <TR><TD>기발행주식 총수(주) (C)</TD><TD>1,200</TD></TR>
        </TABLE>"""
        doc = notes.inspect(notice, RECEIPT, notes.PUBLIC+RECEIPT, "OFS")
        self.assertEqual(doc["conversionOfferDraft"], {
            "proposedFaceWon": 1_000_000, "initialConversionPriceWon": 10_000, "proposedConversionShares": 100,
            "ordinarySharesAtNotice": 1200, "status": "issuanceNoticeNotOutstandingOrResetFloor"})
        self.assertIsNone(notes.inspect(notice.replace(">100<", ">101<"), RECEIPT, notes.PUBLIC+RECEIPT, "OFS")["conversionOfferDraft"])
