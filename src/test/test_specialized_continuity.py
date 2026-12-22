from __future__ import annotations

import unittest
from datetime import date, timedelta

from src.DT3.DT3_1_indicators.dt3_1_1_core import OHLCBar, atr, kdj, macd, rsi
from src.DT3.DT3_1_indicators.dt3_1_8_specialized import (
    average_amount_exchange_sessions,
    macd_exchange_sessions,
    volatility_exchange_sessions,
)


def make_bars(count: int) -> list[OHLCBar]:
    start = date(2026, 1, 1)
    return [
        OHLCBar(start + timedelta(days=i), 10.0 + i, 11.0 + i, 9.0 + i,
                10.0 + i, 100.0, 1000.0)
        for i in range(count)
    ]


class SpecializedContinuityTests(unittest.TestCase):
    def test_macd_restarts_after_invalid_observed_session(self) -> None:
        bars = make_bars(24)
        bars[15] = OHLCBar(
            bars[15].session, None, None, None, None, None, None,
        )
        out = macd_exchange_sessions(bars, 2, 5, 2, 2.0, 6)

        self.assertIsNone(out["hist"][16].value)
        self.assertEqual(out["hist"][16].status, "WARMUP")
        tail = [float(bar.close) for bar in bars[16:] if bar.close is not None]
        expected = macd(tail, 2, 5, 2, 2.0, 6)
        self.assertAlmostEqual(out["hist"][-1].value or 0.0, expected["hist"][-1].value or 0.0)
        self.assertAlmostEqual(out["dif"][-1].value or 0.0, expected["dif"][-1].value or 0.0)

    def test_volatility_uses_only_latest_contiguous_segment(self) -> None:
        bars = make_bars(8)
        bars[5] = OHLCBar(bars[5].session, None, None, None, None, None, None)
        result = volatility_exchange_sessions(bars, 3, 252.0, 0)
        self.assertEqual(result.status, "INSUFFICIENT")

    def test_average_amount_uses_only_latest_contiguous_segment(self) -> None:
        bars = make_bars(8)
        bars[5] = OHLCBar(bars[5].session, None, None, None, None, None, None)
        result = average_amount_exchange_sessions(bars, 3)
        self.assertEqual(result.status, "INSUFFICIENT")

    def test_core_kdj_rejects_boolean_ohlc_and_resets_state(self) -> None:
        bars = make_bars(5)
        bars[2] = OHLCBar(bars[2].session, True, 13.0, 11.0, 12.0, 100.0, 1000.0)
        out = kdj(bars, 1, 3, 3, 50.0, 50.0, "ETF")
        self.assertEqual(out["rsv"][2].status, "INSUFFICIENT")
        self.assertEqual(out["rsv"][3].status, "VALID")

    def test_core_atr_rejects_boolean_turnover_and_resets_sequence(self) -> None:
        bars = make_bars(6)
        bars[2] = OHLCBar(
            bars[2].session, 12.0, 13.0, 11.0, 12.0, True, 1000.0,
        )
        out = atr(bars, 1, "SMA", "ROLLING_WINDOW", "INVALID", 1, "ETF")
        self.assertEqual(out[2].status, "INSUFFICIENT")
        self.assertEqual(out[3].status, "INSUFFICIENT")
        self.assertEqual(out[4].status, "VALID")

    def test_rsi_treats_boolean_and_nonnumeric_closes_as_breaks(self) -> None:
        boolean_out = rsi(
            [10.0, 11.0, True, 13.0, 14.0, 15.0],
            1, "SMA", "ROLLING_WINDOW",
        )
        self.assertEqual(boolean_out[2].status, "INSUFFICIENT")
        self.assertEqual(boolean_out[3].status, "INSUFFICIENT")
        self.assertEqual(boolean_out[4].status, "VALID")

        malformed_out = rsi(
            [10.0, 11.0, "bad", 13.0, 14.0, 15.0],
            1, "SMA", "ROLLING_WINDOW",
        )
        self.assertEqual(malformed_out[2].status, "INSUFFICIENT")
        self.assertEqual(malformed_out[3].status, "INSUFFICIENT")
        self.assertEqual(malformed_out[4].status, "VALID")


if __name__ == "__main__":
    unittest.main()
