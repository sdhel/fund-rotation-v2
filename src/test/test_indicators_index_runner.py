from __future__ import annotations

import unittest
from datetime import date, timedelta

from src.DT3.DT3_1_indicators.core import OHLCBar, atr, kdj, volatility
from src.DT3.DT3_1_indicators.repository import IndicatorRun
from src.DT3.DT3_1_indicators.runner import (
    IndexTechnicalConfig, IndexTechnicalInput, MACDConfig,
    _calculate_index_technical_batch_unchecked,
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
            self.run, self.bars, self.refs, "official-index-price", self.config,
        ))
        self.assertTrue(observations)
        self.assertTrue(any(x.indicator_name == "return_1d" for x in observations))
        self.assertFalse(any(x.indicator_name.startswith("average_amount") for x in observations))
        self.assertTrue(all(x.input_price_basis == "official-index-price" for x in observations))

    def test_index_core_volatility_kdj_atr_do_not_require_turnover(self) -> None:
        self.assertEqual(volatility(self.bars, 2, 252.0, 0, "INDEX").status, "VALID")
        kdj_out = kdj(self.bars, 3, 3, 3, 50.0, 50.0, "INDEX")
        self.assertEqual(kdj_out["rsv"][-1].status, "VALID")
        atr_out = atr(self.bars, 3, "SMA", "ROLLING_WINDOW", "HIGH_LOW_RANGE", 3, "INDEX")
        self.assertEqual(atr_out[-1].status, "VALID")

    def test_index_runner_rejects_etf_run_and_wrong_price_basis(self) -> None:
        etf_run = IndicatorRun("r", "b", "510720", "ETF", "2026-01-12", {}, {})
        with self.assertRaises(ValueError):
            _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
                etf_run, self.bars, self.refs, "official-index-price", self.config,
            ))
        with self.assertRaises(ValueError):
            _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
                self.run, self.bars, self.refs, "cash-dividend-adjusted", self.config,
            ))

    def test_etf_default_quality_still_requires_positive_turnover(self) -> None:
        self.assertNotEqual(volatility(self.bars, 2, 252.0, 0).status, "VALID")


if __name__ == "__main__":
    unittest.main()
