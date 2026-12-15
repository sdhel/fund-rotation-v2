from __future__ import annotations

import unittest
from datetime import date

from src.indicators.core import (
    DividendEvent, OHLCBar, ShareChangeEvent, average_amount, atr, bias,
    bollinger, dividend_adjusted_prices, dividend_continuity, dividend_cv,
    dividend_yield_12m, ema_n, kdj, macd, ma_n, max_drawdown, return_n,
    rsi, stdev, volatility,
)


def bars(closes: list[float], *, start: int = 1) -> list[OHLCBar]:
    return [
        OHLCBar(date(2026, 1, start + i), c, c + 1, c - 1, c, 100, 1000)
        for i, c in enumerate(closes)
    ]


class CommonTests(unittest.TestCase):
    def test_ma_and_ema_are_parameterized(self) -> None:
        self.assertAlmostEqual(ma_n([1, 2, 3, 4], 2).value or 0, 3.5)
        self.assertAlmostEqual(ema_n([1, 2, 3, 4], 2).value or 0, 3.5)

    def test_return_requires_n_plus_one_prices(self) -> None:
        self.assertEqual(return_n([1, 2, 3], 3).status, "INSUFFICIENT")
        self.assertAlmostEqual(return_n([1, 2, 3, 4], 2).value or 0, 100.0)

    def test_stdev_ddof_is_explicit_and_integer(self) -> None:
        self.assertAlmostEqual(stdev([1, 2, 3], 3, 0).value or 0, (2 / 3) ** 0.5)
        with self.assertRaises(ValueError):
            stdev([1, 2], 2, 2)
        with self.assertRaises(ValueError):
            stdev([1, 2], 2, 1.0)  # type: ignore[arg-type]

    def test_invalid_parameters_raise(self) -> None:
        with self.assertRaises(ValueError):
            ma_n([1, 2], 0)
        with self.assertRaises(ValueError):
            return_n([1, 2], -1)


class MACDTests(unittest.TestCase):
    def test_macd_accepts_custom_periods(self) -> None:
        result = macd([float(x) for x in range(1, 40)], 2, 13, 2, 2.0, 14)
        self.assertEqual(result["hist"][-1].status, "VALID")
        self.assertEqual(len(result["dif"]), 39)

    def test_macd_rejects_bad_warmup_and_period_order(self) -> None:
        with self.assertRaises(ValueError):
            macd([1.0] * 30, 2, 13, 2, 2.0, 13)
        with self.assertRaises(ValueError):
            macd([1.0] * 30, 13, 2, 2, 2.0, 14)

    def test_macd_delta_does_not_skip_missing_histogram(self) -> None:
        result = macd([float(x) for x in range(1, 20)], 2, 5, 2, 2.0, 6)
        # First histogram is emitted only after signal initialization; its delta is absent.
        first_hist = next(i for i, x in enumerate(result["hist"]) if x.value is not None)
        self.assertIsNone(result["delta_hist"][first_hist].value)


class OscillatorTests(unittest.TestCase):
    def test_kdj_restarts_after_invalid_session(self) -> None:
        data = bars([10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20])
        data[9] = OHLCBar(date(2026, 1, 10), None, None, None, None, None, None)
        result = kdj(data, 3, 3, 3, 50.0, 50.0)
        self.assertIsNone(result["k"][9].value)
        # First fully valid 3-session RSV after the gap is restarted from supplied seeds.
        self.assertIsNotNone(result["k"][10].value)

    def test_kdj_initial_values_are_bounded(self) -> None:
        with self.assertRaises(ValueError):
            kdj(bars([1, 2, 3]), 3, 3, 3, 101, 50)

    def test_rsi_requires_matching_initialization(self) -> None:
        with self.assertRaises(ValueError):
            rsi([1, 2, 3], 2, "EMA", "ROLLING_WINDOW")  # type: ignore[arg-type]

    def test_rsi_zero_loss_and_flat_boundaries(self) -> None:
        up = rsi([1, 2, 3, 4], 2, "SMA", "ROLLING_WINDOW")
        self.assertEqual(up[-1].value, 100.0)
        flat = rsi([1, 1, 1, 1], 2, "WILDER", "FIRST_N_CHANGE_SMA")
        self.assertEqual(flat[-1].value, 50.0)

    def test_bias_and_bollinger(self) -> None:
        self.assertIsNotNone(bias([1, 2, 3], 2, "SMA").value)
        band = bollinger([1, 2, 3, 4], 3, "EMA", 2.0, 0)
        self.assertGreater(band["upper"].value or 0, band["mid"].value or 0)


class RiskTests(unittest.TestCase):
    def test_volatility_uses_adjacent_exchange_sessions_only(self) -> None:
        data = bars([10, 11, 12, 13])
        data[2] = OHLCBar(date(2026, 1, 3), None, None, None, None, None, None)
        result = volatility(data, 2, 252, 0)
        self.assertEqual(result.status, "INSUFFICIENT")

    def test_max_drawdown_uses_only_requested_window(self) -> None:
        self.assertAlmostEqual(max_drawdown([100, 80, 90], 2).value or 0, 0.0)
        self.assertAlmostEqual(max_drawdown([100, 80, 90], 3).value or 0, 20.0)

    def test_average_amount_rejects_zero_sample(self) -> None:
        self.assertEqual(average_amount([10, 0], 2).status, "INVALID_INPUT")


class ATRTests(unittest.TestCase):
    def test_first_tr_invalid_is_not_counted_as_seed(self) -> None:
        result = atr(bars([10, 11, 12, 13]), 2, "SMA", "ROLLING_WINDOW", "INVALID", 2)
        self.assertIsNone(result[0].value)
        self.assertIsNotNone(result[2].value)

    def test_atr_warmup_is_explicit(self) -> None:
        result = atr(bars([10, 11, 12, 13, 14]), 2, "WILDER", "FIRST_N_TR_SMA", "HIGH_LOW_RANGE", 4)
        self.assertEqual(result[2].status, "WARMUP")
        self.assertEqual(result[4].status, "VALID")


class DividendTests(unittest.TestCase):
    def test_dividend_yield_uses_left_open_right_closed_window(self) -> None:
        events = [
            DividendEvent(date(2025, 3, 15), 0.01, date(2025, 3, 1), True, "current"),
            DividendEvent(date(2025, 3, 16), 0.02, date(2025, 3, 1), True, "current"),
        ]
        result = dividend_yield_12m(events, 1.0, date(2026, 3, 15), True)
        self.assertAlmostEqual(result.value or 0, 1.0)

    def test_dividend_yield_blocks_incomplete_history(self) -> None:
        self.assertEqual(dividend_yield_12m([], 1.0, date(2026, 12, 15), False).status, "BLOCKED")

    def test_continuity_does_not_treat_unknown_year_as_zero(self) -> None:
        result = dividend_continuity([], {2024, 2025}, date(2026, 12, 15))
        self.assertEqual(result.status, "BLOCKED")

    def test_dividend_cv_requires_three_complete_years(self) -> None:
        self.assertEqual(dividend_cv([1, 2], True).status, "BLOCKED")
        self.assertGreater(dividend_cv([1, 2, 3], True).value or 0, 0)

    def test_cash_dividend_adjustment_factor_and_share_factor(self) -> None:
        data = [
            OHLCBar(date(2026, 12, 14), 1.0, 1.01, 0.99, 1.004, 100, 1000),
            OHLCBar(date(2026, 12, 15), 1.0, 1.01, 0.99, 1.001, 100, 1000),
        ]
        event = DividendEvent(date(2026, 12, 15), 0.003, date(2026, 12, 1), True, "one-unit")
        adjusted = dividend_adjusted_prices(data, [event], [], date(2026, 12, 15))
        self.assertAlmostEqual(adjusted[0].close or 0, 1.004 * (1.001 / 1.004))
        self.assertEqual(adjusted[1].close, data[1].close)

    def test_unverified_share_change_blocks_adjustment(self) -> None:
        data = bars([10, 11])
        change = ShareChangeEvent(date(2026, 1, 2), 2.0, date(2026, 1, 1), False)
        with self.assertRaises(ValueError):
            dividend_adjusted_prices(data, [], [change], date(2026, 1, 3))


if __name__ == "__main__":
    unittest.main()
