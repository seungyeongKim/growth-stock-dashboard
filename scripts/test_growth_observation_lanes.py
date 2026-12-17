from datetime import date, datetime, timezone, timedelta
import unittest
from unittest.mock import Mock, patch

import growth_observation_lanes as watch
import scan_market_growth as scan


NOW = datetime(2026, 12, 17, 21, 0, tzinfo=timezone(timedelta(hours=9)))
PERIOD = (2026, "11014", "Q3")


def statements(code, sales, prior, op, net, *, interim=False, scope="CFS", receipt=None):
    year, month = (2026, "09.30") if interim else (2025, "12.31")
    no = receipt or ("2026111600" if interim else "2026032000") + code[2:]
    data = {}
    for k, current, previous in (("sales", sales, prior), ("operating", op, op), ("net", net, net)):
        data[k] = {"thstrm_dt": f"{year}.01.01 ~ {year}.{month}", "frmtrm_dt": f"{year-1}.01.01 ~ {year-1}.{month}",
                   "thstrm_amount": str(current), "frmtrm_amount": str(previous), "bfefrmtrm_amount": "90",
                   "thstrm_add_amount": str(current), "frmtrm_add_amount": str(previous)}
    return {(scope, no): data}


def roster(*codes):
    return {c: {"code": c, "name": "Issuer " + c, "market": "KOSDAQ", "industry": "Semiconductors"} for c in codes}


class GrowthObservationLanes(unittest.TestCase):
    def test_lanes_rank_same_cells_and_include_candidates_rejected_by_production(self):
        a, b, c = "000001", "000002", "000003"
        listings = roster(a, b, c)
        annual = {a: statements(a, 100, 100, 6, 2), b: statements(b, 130, 100, 21, 16),
                  c: statements(c, 1000, 600, 30, 20)}
        recent = {b: statements(b, 140, 120, 35, 12, interim=True)}
        extra = Mock(return_value={a: statements(a, 120, 60, 5, 2, interim=True)})
        result = watch.collect(listings, {x: "00" + x for x in listings}, annual, recent, 2025, PERIOD, NOW, {}, extra,
                               scan.financial_screen)
        self.assertEqual(result["slotsPerRoute"], 1)
        self.assertEqual(result["routes"], {"salesGrowthOnly": [{"slot": 1, "code": a}],
                                             "operatingMarginOnly": [{"slot": 1, "code": b}]})
        self.assertEqual(result["companies"][a]["compositeStatus"], "annualFail")
        self.assertEqual(result["companies"][a]["salesGrowthPct"], 100)
        self.assertEqual(result["companies"][b]["operatingMarginPct"], 25)
        self.assertEqual(result["coverage"]["sampled"], 2)
        self.assertEqual(result["coverage"]["extraInterimRequested"], 1)
        extra.assert_called_once_with(["00" + a], 2026, "11014")
        self.assertFalse(result["executionEnabled"])
        self.assertNotIn("buyPrice", result["companies"][a])
        self.assertEqual(watch.digest({k: v for k, v in result.items() if k != "observationSha256"}), result["observationSha256"])

    def test_old_scope_and_same_day_receipts_are_not_substituted(self):
        code = "000001"
        end = date(2026, 9, 30)
        wrong_date = statements(code, 100, 90, 6, 5, interim=True, receipt="20261217000001")
        wrong_scope = statements(code, 100, 90, 6, 5, interim=True, scope="OFS")
        for bad in (wrong_date, wrong_scope):
            self.assertIsNone(watch.comparable(bad, "CFS", end, NOW.date(), "11014", needs_prior=True))

    def test_rotation_is_bounded_and_unvisited_codes_have_priority(self):
        codes = [f"{x:06d}" for x in range(1, 9)]
        listings = roster(*codes)
        annual = {c: statements(c, 100, 95, 5, 1) for c in codes}
        with patch.object(watch, "SAMPLE_LIMIT", 4):
            first, _, _ = watch.plan(listings, annual, 2025, NOW.date(), {})
            old = {"schema": watch.SCHEMA, "executionEnabled": False,
                   "lastRequested": dict.fromkeys([r["code"] for r in first], "2026-12-16")}
            second, _, _ = watch.plan(listings, annual, 2025, NOW.date(), old)
        self.assertEqual(len(first), 4)
        self.assertEqual(len(second), 4)
        self.assertTrue({r["code"] for r in first}.isdisjoint({r["code"] for r in second}))

    def test_period_validation_uses_cumulative_amount_and_declines_a_different_quarter(self):
        code = "000001"
        rows = statements(code, 150, 80, 30, 10, interim=True)
        vals, = rows.values()
        vals["sales"]["thstrm_amount"] = "12"
        end = date(2026, 9, 30)
        self.assertEqual(watch.comparable(rows, "CFS", end, NOW.date(), "11014", needs_prior=True)["salesWon"], 150)
        vals["sales"]["frmtrm_dt"] = "2025.01.01 ~ 2025.06.30"
        self.assertIsNone(watch.comparable(rows, "CFS", end, NOW.date(), "11014", needs_prior=True))
