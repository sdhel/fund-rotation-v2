"""标准OHLC KDJ算法单元测试。"""

from __future__ import annotations

import unittest

import pandas as pd

from src.DT3.calculate_indicators import calculate_kdj


class CalculateKDJTests(unittest.TestCase):
    """验证RSV使用OHLC，以及K/D初始值和递推公式。"""

    def test_kdj_uses_nine_day_ohlc_and_neutral_seed(self) -> None:
        high = pd.Series([10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0])
        low = pd.Series([8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0])
        close = pd.Series([9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0])

        k_value, d_value, j_value = calculate_kdj(high, low, close)

        expected_rsv = 90.0
        expected_k = (2.0 * 50.0 + expected_rsv) / 3.0
        expected_d = (2.0 * 50.0 + expected_k) / 3.0
        self.assertAlmostEqual(float(k_value.iloc[-1]), expected_k, places=8)
        self.assertAlmostEqual(float(d_value.iloc[-1]), expected_d, places=8)
        self.assertAlmostEqual(
            float(j_value.iloc[-1]), 3.0 * expected_k - 2.0 * expected_d, places=8
        )
        self.assertTrue(k_value.iloc[:8].isna().all())

    def test_zero_nine_day_price_range_does_not_create_false_signal(self) -> None:
        high = pd.Series([1.0] * 9)
        low = pd.Series([1.0] * 9)
        close = pd.Series([1.0] * 9)

        k_value, d_value, j_value = calculate_kdj(high, low, close)

        self.assertTrue(k_value.isna().all())
        self.assertTrue(d_value.isna().all())
        self.assertTrue(j_value.isna().all())


if __name__ == "__main__":
    unittest.main()
