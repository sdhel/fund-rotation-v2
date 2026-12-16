"""测试A：价格敏感性场景构造与指标重算测试。"""
from __future__ import annotations

import unittest

import pandas as pd

from src.DT3.calculate_intraday_indicators import IntradaySnapshot
from src.test.intraday_scenarios_support import (
    adjust_snapshot_price,
    calculate_scenario,
)


class IntradayScenarioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot: IntradaySnapshot = {
            "code": "159742",
            "quote_time": "20261211144500",
            "latest_price": 2.0,
            "open_price": 2.0,
            "high_price": 2.005,
            "low_price": 1.995,
            "volume_hands": 100000.0,
            "amount_yuan": 20000000.0,
            "fetched_at": "2026-12-11T14:45:00+08:00",
        }
        dates = pd.date_range(end="2026-12-10", periods=100, freq="B")
        closes = [1.0 + index * 0.008 + (index % 5) * 0.001 for index in range(100)]
        self.history = pd.DataFrame(
            {
                "trade_date": dates.strftime("%Y-%m-%d"),
                "open": [value * 0.999 for value in closes],
                "high": [value * 1.01 for value in closes],
                "low": [value * 0.99 for value in closes],
                "close": closes,
                "volume": [10000.0 + index * 10 for index in range(100)],
                "amount": [value * (10000.0 + index * 10) for index, value in enumerate(closes)],
            }
        )

    def test_price_adjustment_preserves_ohlc_and_does_not_mutate_baseline(self) -> None:
        down = adjust_snapshot_price(self.snapshot, -0.01)
        up = adjust_snapshot_price(self.snapshot, 0.01)

        self.assertAlmostEqual(down["latest_price"], 1.98)
        self.assertAlmostEqual(down["low_price"] or 0.0, 1.98)
        self.assertAlmostEqual(up["latest_price"], 2.02)
        self.assertAlmostEqual(up["high_price"] or 0.0, 2.02)
        self.assertEqual(self.snapshot["latest_price"], 2.0)
        self.assertEqual(self.snapshot["high_price"], 2.005)
        self.assertEqual(self.snapshot["low_price"], 1.995)

    def test_price_scenarios_recalculate_indicators_and_keep_volume_ratios(self) -> None:
        base = calculate_scenario(
            "159742", self.history, adjust_snapshot_price(self.snapshot, 0.0), "2026-12-11"
        )
        down = calculate_scenario(
            "159742", self.history, adjust_snapshot_price(self.snapshot, -0.01), "2026-12-11"
        )
        up = calculate_scenario(
            "159742", self.history, adjust_snapshot_price(self.snapshot, 0.01), "2026-12-11"
        )

        self.assertTrue(base)
        self.assertTrue(down)
        self.assertTrue(up)
        self.assertNotEqual(base["ma5"], down["ma5"])
        self.assertNotEqual(base["ma5"], up["ma5"])
        for name in ("volume_ratio_5_20", "amount_ratio_5_20"):
            self.assertAlmostEqual(base[name], down[name], places=12)
            self.assertAlmostEqual(base[name], up[name], places=12)


if __name__ == "__main__":
    unittest.main()
