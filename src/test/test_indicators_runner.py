from __future__ import annotations

import unittest
from datetime import date, timedelta

from src.DT3.DT3_1_indicators.dt3_1_10_config_loader import load_formal_technical_config
from src.DT3.DT3_1_indicators.dt3_1_1_core import OHLCBar
from src.DT3.DT3_1_indicators.dt3_1_3_repository import IndicatorRun
from src.DT3.DT3_1_indicators.dt3_1_7_runner import (
    FormalTechnicalConfig, MACDConfig, TechnicalInput, _calculate_etf_technical_batch_unchecked,
)


class RunnerTests(unittest.TestCase):
    def test_formal_config_matches_v32_current_call_parameters(self) -> None:
        config = load_formal_technical_config()
        self.assertEqual(config.return_periods, (20, 60))
        self.assertEqual(config.ma_periods, (20, 60, 120))
        self.assertEqual((config.macd.fast_period, config.macd.slow_period, config.macd.signal_period), (12, 26, 9))
        self.assertEqual(config.macd.warmup_period, 130)
        self.assertEqual((config.volatility_period, config.annualization_factor, config.volatility_ddof), (20, 252.0, 0))
        self.assertEqual(config.drawdown_period, 60)
        self.assertEqual(config.average_amount_period, 20)

    def test_batch_runner_preserves_gap_and_parameter_audit(self) -> None:
        bars: list[OHLCBar] = []
        refs: dict[date, str] = {}
        for i in range(16):
            day = date(2026, 1, 1) + timedelta(days=i)
            if i == 6:
                row = OHLCBar(day, None, None, None, None, None, None)
            else:
                close = 1.0 + i / 100
                row = OHLCBar(day, close, close + .01, close - .01, close, 100, 1000)
            bars.append(row)
            refs[day] = f"quote:{day.isoformat()}"
        config = FormalTechnicalConfig(
            return_periods=(2,), ma_periods=(3,),
            macd=MACDConfig(2, 5, 2, 2.0, 6),
            volatility_period=2, annualization_factor=252, volatility_ddof=0,
            drawdown_period=3, average_amount_period=3, amount_currency="CNY",
        )
        run = IndicatorRun(
            "run-20260116", "batch-20260116", "510720", "ETF", "2026-01-16",
            {"ma_periods": [3], "macd": {"fast": 2, "slow": 5, "signal": 2}},
            {"source": "test-fixture"},
        )
        observations = _calculate_etf_technical_batch_unchecked(TechnicalInput(
            run, bars, refs, "cash-dividend-adjusted", config,
        ))
        first_after_gap = next(x for x in observations if x.trade_date == "2026-01-08" and x.indicator_name == "macd_delta_hist")
        self.assertIsNone(first_after_gap.result.value)
        self.assertEqual(first_after_gap.result.status, "INSUFFICIENT")

        # Every indicator must restart after the observed invalid quote row.
        first_after_gap_rows = {
            row.indicator_name: row for row in observations
            if row.trade_date == "2026-01-08"
        }
        for name in (
            "return_2d", "ma3", "volatility_2d",
            "max_drawdown_3d", "average_amount_3d",
        ):
            self.assertIsNone(first_after_gap_rows[name].result.value, name)
            self.assertEqual(first_after_gap_rows[name].result.status, "INSUFFICIENT", name)
        for name in ("macd_ema_fast", "macd_ema_slow", "macd_dif", "macd_dea", "macd_hist"):
            self.assertIsNone(first_after_gap_rows[name].result.value, name)

        ma_rows = [x for x in observations if x.indicator_name == "ma3"]
        self.assertEqual(ma_rows[-1].params["period"], 3)
        self.assertEqual(ma_rows[-1].input_price_basis, "cash-dividend-adjusted")

    def test_runner_rejects_missing_source_reference(self) -> None:
        day = date(2026, 1, 1)
        row = OHLCBar(day, 1, 1.1, .9, 1, 100, 1000)
        config = FormalTechnicalConfig(
            (), (), MACDConfig(2, 5, 2, 2.0, 6),
            2, 252, 0, 3, 2, "CNY",
        )
        run = IndicatorRun("r", "b", "510720", "ETF", "2026-01-01", {}, {})
        with self.assertRaises(ValueError):
            _calculate_etf_technical_batch_unchecked(TechnicalInput(
                run, [row], {}, "cash-dividend-adjusted", config,
            ))


if __name__ == "__main__":
    unittest.main()
