"""Reproduce two research-only findings from dated public DART report sections."""

import json

from audit_growth_capital_and_earnings import (
    cell_rows, corporation, currency_unit, current_tables, event_field, get_catalog,
    number, one_row, open_section, read_event, sourced_amount,
)
from growth_cb_rollforward import baselines
from growth_derivative_bridge import interim_bridge
from growth_evidence_ledger import classify_balance, issue_terms


def blocks(doc):
    return [("row", cells, n) for n, table in sorted(doc.tables) for cells in table if cells]


def main():
    bhi = "20261113000182"
    bhi_catalog = get_catalog(bhi)
    if corporation(bhi_catalog) != "00409788":
        raise ValueError("Unexpected derivative issuer")
    financial, financial_ref = open_section(bhi_catalog, bhi, "57", "금융수익및금융비용")
    hedging, hedging_ref = open_section(bhi_catalog, bhi, "37", "파생상품")
    bridge = interim_bridge([("heading", ["연결재무제표 주석"], None), *blocks(financial)], "CFS")
    current = current_tables(hedging)
    reported = cell_rows(hedging, lambda cells: len(cells) == 4 and cells[0] == "파생상품평가순이익(손실)",
                         ("선도계약", "스왑계약"))
    corroboration = sourced_amount(one_row([r for r in reported if r[0] in current]), 3, hedging_ref,
                                   currency_unit(hedging, "천원"))
    values = bridge["components"]
    if corroboration["value"] != values["valuationGainWon"]["won"] - values["valuationLossWon"]["won"]:
        raise ValueError("Derivative evaluation subtotal conflicts with the separate note")
    print(json.dumps({"code": "083650", "bridge": bridge, "financialNote": financial_ref,
                      "derivativesNote": corroboration, "valuationStatus": "held"}), flush=True)

    tse = "20261116001006"
    tse_catalog = get_catalog(tse)
    parent = "티에스이"
    if corporation(tse_catalog) != "00372226":
        raise ValueError("Unexpected CB issuer")
    financing, financing_ref = open_section(tse_catalog, tse, "106", "자금조달")
    group, group_ref = open_section(tse_catalog, tse, "45", "전환사채")
    balances, summary = classify_balance(blocks(financing), "2026-09-30", parent)
    parent_bond, = [r for r in balances if r["issuerRelation"] == "parent"]
    issues = issue_terms(blocks(group), parent)
    other, = [r for r in issues if r["issuerRelation"] == "otherIssuer"]
    completed, completed_ref = read_event("20260722900291", "00372226")
    funded_won = number(event_field(completed, "실제발행금액(원)"))
    if (summary["state"] != "parentBalanceReportedInScaledUnits" or baselines(balances) or
            funded_won != parent_bond["reportedOutstandingFaceWon"]):
        raise ValueError("Initial issuance and period-end display require separate treatment")
    print(json.dumps({"code": "131290", "periodEndBond": parent_bond, "financingNote": financing_ref,
                      "actualIssueFaceWon": funded_won, "actualIssueNote": completed_ref,
                      "otherIssuerTerms": other, "groupNote": group_ref, "currentParentBalanceVerified": False,
                      "usedForValuation": False, "valuationStatus": "held"}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
