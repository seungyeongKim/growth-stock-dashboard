from datetime import datetime
import unittest

from growth_selection_audit import digest
import growth_market_peer_snapshot as peers


NOW = datetime.fromisoformat("2026-12-17T21:00:00+09:00")
RECEIPT = "20260323000001"


def statement(code, corp, sales, net, scope="CFS"):
    def field(value):
        return {"stock_code": code, "corp_code": corp, "fs_div": scope, "rcept_no": RECEIPT,
                "currency": "KRW", "bsns_year": "2025", "reprt_code": "11011", "thstrm_amount": str(value)}
    return {(scope, RECEIPT): {"sales": field(sales), "net": field(net)}}


class MarketPeerEvidence(unittest.TestCase):
    def test_all_eligible_not_only_screen_selected_and_same_date_scope_size(self):
        codes = ["000001", "000002", "000003", "000004", "000005", "000006", "000007"]
        mapping = {c: "00"+c for c in codes}
        eligible = {c: {"industry": "same", "market": "KOSPI"} for c in codes}
        financial = {c: statement(c, mapping[c], 100, 10) for c in codes}
        financial[codes[2]] = statement(codes[2], mapping[codes[2]], 100, -10)
        financial[codes[3]] = statement(codes[3], mapping[codes[3]], 300, 10)
        financial[codes[4]] = statement(codes[4], mapping[codes[4]], 100, 10, "OFS")
        financial[codes[6]] = financial[codes[6]] | {("CFS", "20260401000001"): {}}
        quotes = {c: {"tradableStatus": "tradable", "marketValueRaw": "200", "closePriceRaw": "10", "accumulatedTradingVolumeRaw": "100",
                      "localTradedAt": "2026-12-17T15:30:00+09:00"} for c in codes}
        quotes[codes[5]]["localTradedAt"] = "2026-12-16T15:30:00+09:00"
        pack, rows = peers.collect(eligible,mapping,financial,quotes,2025,NOW)
        self.assertEqual((pack["eligible"],pack["matched"]), (7,5))
        self.assertEqual(pack["byCode"][codes[0]]["peerCount"], 2)
        self.assertEqual(pack["byCode"][codes[0]]["nonPositiveNetCount"], 1)
        self.assertEqual(pack["byCode"][codes[0]]["observedPerProxy"]["median"], 20)
        scan = {"industryMultipleReference": {k: v for k, v in pack.items() if k != "byCode"}, "updatedAt": NOW.isoformat()}
        audit = {"executionEnabled": False, "scanAt": scan["updatedAt"], "scanSha256": digest(scan),
                 "rows": {c: {"annualPeerBasis": r, "annualPeerReference": pack["byCode"][c]} for c,r in rows.items()}}
        audit["auditSha256"] = digest(audit)
        snapshot = peers.validated_snapshot(scan, audit, "2026-12-18")
        actual = peers.reference_for(snapshot,codes[0],mapping[codes[0]],"KOSPI","same","CFS",RECEIPT)
        self.assertFalse(actual["terminalMultipleVerified"])
        self.assertIsNone(peers.reference_for(snapshot,codes[0],mapping[codes[0]],"KOSPI","same","CFS","20260324000001"))
        self.assertIsNone(peers.validated_snapshot(scan,audit,"2026-12-25"))
        self.assertIsNone(peers.validated_snapshot(scan,audit | {"auditSha256": "bad"},"2026-12-18"))

    def test_never_fall_back_to_separate_or_wrong_issuer_financials(self):
        accounts = statement("000001","00000001",100,10,"OFS") | {("CFS", RECEIPT): {}}
        self.assertIsNone(peers.annual_basis("000001","00000001",accounts,2025,NOW))
        self.assertIsNone(peers.annual_basis("000001","00000002",statement("000001","00000001",100,10),2025,NOW))
        documented = statement("000001","00000001",100,10)
        for row in documented[("CFS", RECEIPT)].values():
            row.pop("corp_code")
        self.assertEqual(peers.annual_basis("000001","00000001",documented,2025,NOW)["issuerBasis"], "requestedDartMappingAndReturnedStockCode")
