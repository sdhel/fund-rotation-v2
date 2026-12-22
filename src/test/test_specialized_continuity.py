from __future__ import annotations

import unittest
from datetime import date, timedelta

from src.DT3.DT3_1_indicators.core import OHLCBar, macd
from src.DT3.DT3_1_indicators.specialized import (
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


if __name__ == "__main__":
    unittest.main()
