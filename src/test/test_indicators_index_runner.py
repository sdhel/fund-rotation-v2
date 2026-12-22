from __future__ import annotations

import unittest
from datetime import date, timedelta

from src.DT3.DT3_1_indicators.dt3_1_1_core import OHLCBar, atr, kdj, volatility
from src.DT3.DT3_1_indicators.dt3_1_3_repository import IndicatorRun
from src.DT3.DT3_1_indicators.dt3_1_7_runner import (
    FormalTechnicalConfig, IndexTechnicalConfig, IndexTechnicalInput,
    MACDConfig, TechnicalInput, _calculate_etf_technical_batch_unchecked,
    _calculate_index_technical_batch_unchecked,
)
from src.DT3.DT3_1_indicators.dt3_1_8_specialized import (
    atr_exchange_sessions, bollinger_exchange_sessions,
    kdj_exchange_sessions, macd_exchange_sessions,
    rsi_exchange_sessions, volatility_exchange_sessions,
)


class IndexTechnicalRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bars = [
            OHLCBar(
                date(2026, 1, 1) + timedelta(days=i),
                100.0 + i, 101.0 + i, 99.0 + i, 100.0 + i,
                None, None,
            )
            for i in range(12)
        ]
        self.refs = {bar.session: f"index-quote:{bar.session.isoformat()}" for bar in self.bars}
        self.config = IndexTechnicalConfig(
            return_periods=(1,), ma_periods=(2,),
            macd=MACDConfig(2, 3, 2, 2.0, 4),
            volatility_period=2, annualization_factor=252.0,
            volatility_ddof=0, drawdown_period=3,
        )
        self.run = IndicatorRun(
            "index-run", "index-batch", "000922", "INDEX", "2026-01-12", {}, {},
        )

    def test_index_price_indicators_accept_missing_turnover(self) -> None:
        observations = _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
            self.run, self.bars, self.refs, "unadjusted-index-price", self.config,
        ))
        self.assertTrue(observations)
        self.assertTrue(any(x.indicator_name == "return_1d" for x in observations))
        self.assertFalse(any(x.indicator_name.startswith("average_amount") for x in observations))
        self.assertTrue(all(x.input_price_basis == "unadjusted-index-price" for x in observations))

    def test_index_indicators_restart_after_invalid_quote_row(self) -> None:
        bars = list(self.bars)
        invalid_day = bars[4].session
        bars[4] = OHLCBar(invalid_day, None, None, None, None, None, None, source_ok=False)
        observations = _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
            self.run, bars, self.refs, "unadjusted-index-price", self.config,
        ))
        first_after_gap = {
            row.indicator_name: row for row in observations
            if row.trade_date == bars[5].session.isoformat()
        }
        for name in ("return_1d", "ma2", "volatility_2d", "max_drawdown_3d"):
            self.assertIsNone(first_after_gap[name].result.value, name)
            self.assertEqual(first_after_gap[name].result.status, "INSUFFICIENT", name)
        for name in ("macd_ema_fast", "macd_ema_slow", "macd_dif", "macd_dea", "macd_hist"):
            self.assertIsNone(first_after_gap[name].result.value, name)

    def test_index_core_volatility_kdj_atr_do_not_require_turnover(self) -> None:
        self.assertEqual(volatility(self.bars, 2, 252.0, 0, "INDEX").status, "VALID")
        kdj_out = kdj(self.bars, 3, 3, 3, 50.0, 50.0, "INDEX")
        self.assertEqual(kdj_out["rsv"][-1].status, "VALID")
        atr_out = atr(self.bars, 3, "SMA", "ROLLING_WINDOW", "HIGH_LOW_RANGE", 3, "INDEX")
        self.assertEqual(atr_out[-1].status, "VALID")


    def test_index_exchange_session_adapters_accept_missing_turnover(self) -> None:
        self.assertEqual(
            volatility_exchange_sessions(self.bars, 2, 252.0, 0, "INDEX").status,
            "VALID",
        )
        self.assertEqual(
            kdj_exchange_sessions(self.bars, 3, 3, 3, 50.0, 50.0, "INDEX")["k"][-1].status,
            "VALID",
        )
        self.assertEqual(
            atr_exchange_sessions(
                self.bars, 3, "SMA", "ROLLING_WINDOW",
                "HIGH_LOW_RANGE", 3, "INDEX",
            )[-1].status,
            "VALID",
        )
        self.assertEqual(
            rsi_exchange_sessions(
                self.bars, 3, "WILDER", "FIRST_N_CHANGE_SMA", "INDEX",
            )[-1].status,
            "VALID",
        )
        self.assertEqual(
            bollinger_exchange_sessions(
                self.bars, 3, "SMA", 2.0, 0, "INDEX",
            )["mid"].status,
            "VALID",
        )
        self.assertEqual(
            macd_exchange_sessions(
                self.bars, 2, 3, 2, 2.0, 4, "INDEX",
            )["hist"][-1].status,
            "VALID",
        )

    def test_etf_and_index_shared_price_batch_results_match(self) -> None:
        etf_bars = [
            OHLCBar(
                bar.session, bar.open, bar.high, bar.low, bar.close, 1000.0, 50000.0,
            )
            for bar in self.bars
        ]
        etf_run = IndicatorRun(
            "etf-run", "etf-batch", "510720", "ETF", "2026-01-12", {}, {},
        )
        etf_config = FormalTechnicalConfig(
            self.config.return_periods, self.config.ma_periods, self.config.macd,
            self.config.volatility_period, self.config.annualization_factor,
            self.config.volatility_ddof, self.config.drawdown_period,
            3, "CNY",
        )
        etf_rows = _calculate_etf_technical_batch_unchecked(TechnicalInput(
            etf_run, etf_bars, self.refs, "cash-dividend-adjusted", etf_config,
        ))
        index_rows = _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
            self.run, self.bars, self.refs, "unadjusted-index-price", self.config,
        ))
        etf_values = {
            (row.trade_date, row.indicator_name): row.result.value
            for row in etf_rows if not row.indicator_name.startswith("average_amount")
        }
        index_values = {
            (row.trade_date, row.indicator_name): row.result.value
            for row in index_rows
        }
        self.assertEqual(etf_values, index_values)

    def test_index_runner_rejects_etf_run_and_wrong_price_basis(self) -> None:
        etf_run = IndicatorRun("r", "b", "510720", "ETF", "2026-01-12", {}, {})
        with self.assertRaises(ValueError):
            _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
                etf_run, self.bars, self.refs, "unadjusted-index-price", self.config,
            ))
        with self.assertRaises(ValueError):
            _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
                self.run, self.bars, self.refs, "cash-dividend-adjusted", self.config,
            ))

    def test_etf_default_quality_still_requires_positive_turnover(self) -> None:
        self.assertNotEqual(volatility(self.bars, 2, 252.0, 0).status, "VALID")


if __name__ == "__main__":
    unittest.main()
