from __future__ import annotations

import sqlite3
import unittest
from datetime import date

from src.DT3.DT3_1_indicators.dt3_1_1_core import DividendEvent, OHLCBar, Result, ShareChangeEvent
from src.DT3.DT3_1_indicators.dt3_1_2_quality import validate_ohlcv_sessions
from src.DT3.DT3_1_indicators.dt3_1_3_repository import (
    IndicatorObservation, IndicatorRun, initialize_indicator_schema, save_indicator_batch,
)
from src.DT3.DT3_1_indicators.dt3_1_8_specialized import (
    bollinger_exchange_sessions, dividend_adjusted_prices_verified,
    dividend_yield_12m_current_share_basis, rsi_exchange_sessions,
)


def etf_bars() -> list[OHLCBar]:
    return [
        OHLCBar(date(2026, 12, 14), 1.0, 1.01, .99, 1.004, 100, 1000),
        OHLCBar(date(2026, 12, 15), 1.0, 1.01, .99, 1.001, 100, 1000),
    ]


class QualityTests(unittest.TestCase):
    def test_zero_volume_is_invalid_for_etf_but_index_needs_no_volume(self) -> None:
        row = OHLCBar(date(2026, 1, 1), 10, 11, 9, 10, 0, 0)
        self.assertFalse(validate_ohlcv_sessions([row], "ETF")[0].valid)
        self.assertTrue(validate_ohlcv_sessions([row], "INDEX")[0].valid)

    def test_quality_reason_is_explicit(self) -> None:
        row = OHLCBar(date(2026, 1, 1), 10, 11, 9, 10, None, 100)
        self.assertEqual(validate_ohlcv_sessions([row])[0].reason, "MISSING_VOLUME")


class SpecializedTests(unittest.TestCase):
    def test_rsi_and_bollinger_use_exchange_session_validation(self) -> None:
        rows = [
            OHLCBar(date(2026, 1, i + 1), 10 + i, 11 + i, 9 + i, 10 + i, 100, 1000)
            for i in range(5)
        ]
        rows[2] = OHLCBar(date(2026, 1, 3), None, None, None, None, None, None)
        rsi_out = rsi_exchange_sessions(rows, 2, "SMA", "ROLLING_WINDOW")
        self.assertIsNone(rsi_out[3].value)
        boll_out = bollinger_exchange_sessions(rows, 3, "SMA", 2.0, 0)
        self.assertIsNone(boll_out["upper"].value)

    def test_adjustment_requires_complete_history_and_same_basis(self) -> None:
        event = DividendEvent(date(2026, 12, 15), .003, date(2026, 12, 1), True, "old")
        with self.assertRaises(ValueError):
            dividend_adjusted_prices_verified(
                etf_bars(), [event], [], date(2026, 12, 15),
                dividend_history_complete=False, share_change_history_complete=True,
                cash_share_basis_by_ex_date={date(2026, 12, 15): "old"},
            )
        with self.assertRaises(ValueError):
            dividend_adjusted_prices_verified(
                etf_bars(), [event], [], date(2026, 12, 15),
                dividend_history_complete=True, share_change_history_complete=True,
                cash_share_basis_by_ex_date={date(2026, 12, 15): "new"},
            )

    def test_dividend_yield_adjusts_for_later_share_change(self) -> None:
        event = DividendEvent(date(2026, 1, 1), .02, date(2025, 12, 1), True, "old")
        change = ShareChangeEvent(date(2026, 6, 1), 2.0, date(2026, 5, 1), True)
        result = dividend_yield_12m_current_share_basis(
            [event], [change], 1.0, date(2026, 12, 1),
            dividend_history_complete=True, share_change_history_complete=True,
        )
        self.assertAlmostEqual(result.value or 0, 1.0)


class RepositoryTests(unittest.TestCase):
    def test_batch_is_append_only_and_auditable(self) -> None:
        conn = sqlite3.connect(":memory:")
        initialize_indicator_schema(conn)
        run = IndicatorRun("run-1", "batch-1", "510720", "ETF", "2026-12-15",
                           {"ma_period": 20}, {"quotes": "exchange-source"})
        observation = IndicatorObservation(
            "2026-12-15", "ma20", Result(1.002, "VALID", sample_count=20),
            {"period": 20}, "cash-dividend-adjusted", "quote-row-identifier",
            "2026-11-18", "2026-12-15", "CNY",
        )
        self.assertEqual(save_indicator_batch(conn, run, [observation]), 1)
        row = conn.execute(
            "SELECT value,status,unit,formula_version FROM indicator_results_v32"
        ).fetchone()
        self.assertEqual(row[0], 1.002)
        self.assertEqual(row[1], "VALID")
        self.assertEqual(row[2], "CNY")
        self.assertEqual(row[3], "FR-V2-INDICATORS-001-V3.2")
        with self.assertRaises(sqlite3.IntegrityError):
            save_indicator_batch(conn, run, [observation])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM indicator_results_v32").fetchone()[0], 1)
        conn.close()


if __name__ == "__main__":
    unittest.main()
