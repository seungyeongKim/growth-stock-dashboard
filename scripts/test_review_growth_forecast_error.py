import unittest

from review_growth_forecast_error import error_for, scenario, warning


class ForecastError(unittest.TestCase):
    def test_decomposition_and_return_gate_are_distinct(self):
        row = {"year": 2019, "code": "123456", "entryEps9m": 75, "exitEps9m": 150,
               "entryOpenWon": 800, "exitCloseWon": 1800}
        r = error_for(row, 0, 12)
        self.assertEqual(r["forecastTerminalPriceProxyWon"], 1200)
        self.assertEqual(r["actualToForecastRatio"], 1.5)
        self.assertEqual(r["realizedToAssumedEarningsRatio"], 2)
        self.assertEqual(r["observedToAssumedMultipleRatio"], .75)
        loss = error_for(row | {"exitEps9m": -10}, 0, 12)
        self.assertIsNone(loss["observedToAssumedMultipleRatio"])
        self.assertTrue(loss["actualAtOrAboveForecast"])
        stats = scenario([row, row | {"exitEps9m": -10}], 0, 12)
        self.assertEqual(stats["nonPositiveExitEps"], 1)

    def test_first_year_losses_and_unknown_never_become_growth(self):
        row = {"cohort": 2019, "base": {"sales": 100, "op": 10},
               "y1": {"receipt": "20201110000001", "sales": 120, "op": 9}}
        self.assertEqual(warning(row), "operatingProfitDeclined")
        self.assertEqual(warning(row | {"y1": None}), "firstYearUnverified")
        self.assertEqual(warning(row | {"y1": row["y1"] | {"op": -1}}), "nonPositiveOperatingProfit")
