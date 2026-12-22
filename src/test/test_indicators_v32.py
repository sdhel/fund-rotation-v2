from __future__ import annotations
import unittest
from datetime import date
from src.DT3.DT3_1_indicators.dt3_1_1_core import (
    DividendEvent, OHLCBar, ShareChangeEvent, average_amount, atr, bias,
    bollinger, dividend_adjusted_prices, dividend_continuity, dividend_cv,
    dividend_yield_12m, ema_n, kdj, macd, ma_n, max_drawdown, return_n,
    rsi, stdev, volatility,
)
def bars(closes: list[float]) -> list[OHLCBar]:
    return [OHLCBar(date(2026, 1, i + 1), c, c + 1, c - 1, c, 100, 1000)
            for i, c in enumerate(closes)]
class CommonTests(unittest.TestCase):
    def test_ma_ema_and_return(self) -> None:
        self.assertAlmostEqual(ma_n([1, 2, 3, 4], 2).value or 0, 3.5)
        self.assertAlmostEqual(ema_n([1, 2, 3, 4], 2).value or 0, 3.5)
        self.assertEqual(return_n([1, 2, 3], 3).status, "INSUFFICIENT")
        self.assertAlmostEqual(return_n([1, 2, 3, 4], 2).value or 0, 100.0)
    def test_stdev_and_parameter_validation(self) -> None:
        self.assertAlmostEqual(stdev([1, 2, 3], 3, 0).value or 0, (2 / 3) ** 0.5)
        with self.assertRaises(ValueError): stdev([1, 2], 2, 2)
        with self.assertRaises(ValueError): ma_n([1, 2], 0)
    def test_macd_parameterization_and_delta(self) -> None:
        out = macd([float(x) for x in range(1, 40)], 2, 13, 2, 2.0, 14)
        self.assertEqual(out["hist"][-1].status, "VALID")
        first = next(i for i, x in enumerate(out["hist"]) if x.value is not None)
        self.assertIsNone(out["delta_hist"][first].value)
        with self.assertRaises(ValueError): macd([1.0] * 30, 2, 13, 2, 2.0, 13)
        with self.assertRaises(ValueError): macd([1.0] * 30, 13, 2, 2, 2.0, 14)
class OscillatorTests(unittest.TestCase):
    def test_kdj_restarts_after_invalid_session(self) -> None:
        data = bars([10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22])
        data[9] = OHLCBar(date(2026, 1, 10), None, None, None, None, None, None)
        out = kdj(data, 3, 3, 3, 50.0, 50.0)
        self.assertIsNone(out["k"][9].value)
        self.assertIsNone(out["k"][10].value)
        self.assertIsNotNone(out["k"][12].value)
    def test_kdj_initial_bounds(self) -> None:
        with self.assertRaises(ValueError): kdj(bars([1, 2, 3]), 3, 3, 3, 101, 50)
    def test_rsi_initialization_and_zero_boundaries(self) -> None:
        with self.assertRaises(ValueError): rsi([1, 2, 3], 2, "EMA", "ROLLING_WINDOW")  # type: ignore[arg-type]
        self.assertEqual(rsi([1, 2, 3, 4], 2, "SMA", "ROLLING_WINDOW")[-1].value, 100.0)
        self.assertEqual(rsi([1, 1, 1, 1], 2, "WILDER", "FIRST_N_CHANGE_SMA")[-1].value, 50.0)
    def test_bias_and_bollinger(self) -> None:
        self.assertIsNotNone(bias([1, 2, 3], 2, "SMA").value)
        band = bollinger([1, 2, 3, 4], 3, "EMA", 2.0, 0)
        self.assertGreater(band["upper"].value or 0, band["mid"].value or 0)
class RiskAndATRTests(unittest.TestCase):
    def test_volatility_excludes_cross_gap_returns(self) -> None:
        data = bars([10, 11, 12, 13])
        data[2] = OHLCBar(date(2026, 1, 3), None, None, None, None, None, None)
        self.assertEqual(volatility(data, 2, 252, 0).status, "INSUFFICIENT")
    def test_mdd_and_average_amount(self) -> None:
        self.assertAlmostEqual(max_drawdown([100, 80, 90], 2).value or 0, 0.0)
        self.assertAlmostEqual(max_drawdown([100, 80, 90], 3).value or 0, 20.0)
        self.assertEqual(average_amount([10, 0], 2).status, "INVALID_INPUT")
    def test_atr_first_tr_invalid_not_counted(self) -> None:
        out = atr(bars([10, 11, 12, 13]), 2, "SMA", "ROLLING_WINDOW", "INVALID", 2)
        self.assertIsNone(out[0].value)
        self.assertIsNotNone(out[2].value)
    def test_atr_warmup_status(self) -> None:
        out = atr(bars([10, 11, 12, 13, 14]), 2, "WILDER", "FIRST_N_TR_SMA", "HIGH_LOW_RANGE", 4)
        self.assertEqual(out[2].status, "WARMUP")
        self.assertEqual(out[4].status, "VALID")
class DividendTests(unittest.TestCase):
    def test_12m_window_is_left_open_right_closed(self) -> None:
        events = [
            DividendEvent(date(2025, 3, 15), .01, date(2025, 3, 1), True, "current"),
            DividendEvent(date(2025, 3, 16), .02, date(2025, 3, 1), True, "current"),
        ]
        out = dividend_yield_12m(events, 1.0, date(2026, 3, 15), True)
        self.assertAlmostEqual(out.value or 0, 2.0)
    def test_incomplete_dividend_history_blocks(self) -> None:
        self.assertEqual(dividend_yield_12m([], 1.0, date(2026, 12, 15), False).status, "BLOCKED")
        self.assertEqual(dividend_continuity([], {2024, 2025}, date(2026, 12, 15)).status, "BLOCKED")
    def test_cv_requires_three_complete_years(self) -> None:
        self.assertEqual(dividend_cv([1, 2], True).status, "BLOCKED")
        self.assertGreater(dividend_cv([1, 2, 3], True).value or 0, 0)
    def test_cash_dividend_factor(self) -> None:
        data = [
            OHLCBar(date(2026, 12, 14), 1.0, 1.01, .99, 1.004, 100, 1000),
            OHLCBar(date(2026, 12, 15), 1.0, 1.01, .99, 1.001, 100, 1000),
        ]
        event = DividendEvent(date(2026, 12, 15), .003, date(2026, 12, 1), True, "one-unit")
        adjusted = dividend_adjusted_prices(data, [event], [], date(2026, 12, 15))
        self.assertAlmostEqual(adjusted[0].close or 0, 1.004 * (1.001 / 1.004))
        self.assertEqual(adjusted[1].close, data[1].close)
    def test_unverified_share_change_blocks(self) -> None:
        data = bars([10, 11])
        change = ShareChangeEvent(date(2026, 1, 2), 2.0, date(2026, 1, 1), False)
        with self.assertRaises(ValueError): dividend_adjusted_prices(data, [], [change], date(2026, 1, 3))
if __name__ == "__main__":
    unittest.main()
