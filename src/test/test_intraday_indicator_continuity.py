"""Tests for quality breaks in display-only intraday calculations."""
from __future__ import annotations

import unittest
import pandas as pd

from src.DT3.calculate_indicators import calculate_one
from src.DT3.intraday_indicator_adapter import calculate_simulated_one


class IntradayIndicatorContinuityTests(unittest.TestCase):
    def setUp(self) -> None:
        dates = pd.date_range(end="2026-12-10", periods=40, freq="B")
        closes = [1.0 + index * 0.01 for index in range(40)]
        self.history = pd.DataFrame({
            "trade_date": dates.strftime("%Y-%m-%d"),
            "open": [value * 0.999 for value in closes],
            "high": [value * 1.01 for value in closes],
            "low": [value * 0.99 for value in closes],
            "close": closes,
            "volume": [10000.0] * 40,
            "amount": [value * 10000.0 for value in closes],
        })
        self.trade_date = "2026-12-11"
        self.simulated = pd.DataFrame([{
            "trade_date": self.trade_date, "open": 1.40, "high": 1.42,
            "low": 1.39, "close": 1.41, "volume": 12000.0, "amount": 16920.0,
        }])

    def test_invalid_observed_row_resets_simulated_indicator_history(self) -> None:
        history = self.history.copy()
        history.loc[35, "close"] = float("nan")
        quotes = pd.concat([history, self.simulated], ignore_index=True)
        records = calculate_simulated_one("159742", quotes, self.trade_date)
        latest = {name: value for _, date, name, value in records if date == self.trade_date}

        self.assertIn("ma5", latest)
        self.assertNotIn("ma20", latest)
        self.assertNotIn("macd_dif", latest)
        self.assertNotIn("rsi14", latest)
        self.assertNotIn("kdj_k", latest)

        expected_tail = pd.concat([history.iloc[36:], self.simulated], ignore_index=True)
        expected_records = calculate_one("159742", expected_tail)
        expected = {name: value for _, date, name, value in expected_records if date == self.trade_date}
        self.assertEqual(latest, expected)

    def test_invalid_volume_row_also_resets_simulated_indicator_history(self) -> None:
        history = self.history.copy()
        history.loc[38, "volume"] = 0.0
        quotes = pd.concat([history, self.simulated], ignore_index=True)
        records = calculate_simulated_one("159742", quotes, self.trade_date)
        latest = {name for _, date, name, _ in records if date == self.trade_date}
        self.assertNotIn("ma20", latest)
        self.assertNotIn("macd_dif", latest)

    def test_invalid_simulated_bar_is_rejected(self) -> None:
        simulated = self.simulated.copy()
        simulated.loc[0, "amount"] = 0.0
        quotes = pd.concat([self.history, simulated], ignore_index=True)
        with self.assertRaises(ValueError):
            calculate_simulated_one("159742", quotes, self.trade_date)


if __name__ == "__main__":
    unittest.main()
