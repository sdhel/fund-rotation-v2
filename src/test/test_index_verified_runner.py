from __future__ import annotations

import json
import sqlite3
import unittest

from src.DT1.DT1_0.index_quote_audit import (
    IndexQuoteRecord,
    initialize_index_quote_schema,
    save_index_quote_batch,
    upsert_index_master,
)
from src.DT2.DT2_2_trading_calendar.calendar import (
    import_official_calendar,
    initialize_trading_calendar_schema,
    revoke_calendar_version,
    validate_and_update_quote_audit,
)
from src.DT3.DT3_1_indicators.repository import IndicatorRun
from src.DT3.DT3_1_indicators.runner import IndexTechnicalConfig, MACDConfig
from src.DT3.DT3_1_indicators.schema import initialize_v32_schema
from src.DT3.DT3_2_index_indicators import calculate_and_save_index_technical_batch_from_db


class IndexVerifiedRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("""
            CREATE TABLE etf_master (
                code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT, exchange TEXT
            )
        """)
        initialize_trading_calendar_schema(self.conn)
        initialize_index_quote_schema(self.conn)
        initialize_v32_schema(self.conn)
        upsert_index_master(
            self.conn,
            index_code="000300",
            index_name="沪深300",
            market="CN",
            source_symbol="sh000300",
            configured_start_date="20200101",
        )
        self.conn.commit()
        self.config = IndexTechnicalConfig(
            return_periods=(1,),
            ma_periods=(1,),
            macd=MACDConfig(1, 2, 1, 2.0, 2),
            volatility_period=1,
            annualization_factor=252.0,
            volatility_ddof=0,
            drawdown_period=2,
        )

    def tearDown(self) -> None:
        self.conn.close()

    def _record(self, trade_date: str, close: float, raw_marker: str = "same") -> IndexQuoteRecord:
        open_price = close - 1.0
        high = close + 1.0
        low = close - 2.0
        raw = json.dumps({
            "date": trade_date,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "marker": raw_marker,
        }, ensure_ascii=False, sort_keys=True)
        return IndexQuoteRecord(
            "000300", trade_date, open_price, high, low, close, raw,
        )

    def _import_calendar(self) -> None:
        import_official_calendar(
            self.conn,
            exchange="SSE",
            version_name="SSE-2026-v1",
            valid_from="2026-12-11",
            valid_to="2026-12-14",
            source_url="https://www.sse.com.cn/",
            source_document_name="SSE-calendar-2026.pdf",
            source_document_sha256="a" * 64,
            days=[
                ("2026-12-11", True),
                ("2026-12-12", False),
                ("2026-12-13", False),
                ("2026-12-14", True),
            ],
            verified_by="test-reviewer",
            verification_note="Test fixture; official source and full date coverage checked.",
        )

    def _save_valid_quotes(self) -> tuple[str, str]:
        records = [
            self._record("2026-12-11", 4000.0),
            self._record("2026-12-14", 4050.0),
        ]
        batch_id, _ = save_index_quote_batch(
            self.conn,
            index_code="000300",
            source_symbol="sh000300",
            requested_start="20261211",
            requested_end="20261214",
            records=records,
            raw_row_count=2,
        )
        self._import_calendar()
        for item in records:
            result = validate_and_update_quote_audit(
                self.conn, "000300", item.trade_date,
            )
            self.assertEqual(result.status, "VALID")
        return batch_id, "2026-12-14"

    def _run(self, as_of_date: str = "2026-12-14") -> IndicatorRun:
        return IndicatorRun(
            run_id="index-run-1",
            batch_id="index-batch-1",
            code="000300",
            instrument_type="INDEX",
            as_of_date=as_of_date,
            config={"parameter_source": "explicit-test-config"},
            sources={"source_id": "akshare.index_zh_daily_tx"},
        )

    def test_verified_database_quotes_are_calculated_and_saved_atomically(self) -> None:
        self._save_valid_quotes()
        saved = calculate_and_save_index_technical_batch_from_db(
            self.conn, self._run(), self.config,
        )
        self.assertGreater(saved, 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0],
            1,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM indicator_results_v32 WHERE code='000300' AND batch_id='index-batch-1'"
            ).fetchone()[0],
            saved,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT DISTINCT input_price_basis FROM indicator_results_v32 WHERE batch_id='index-batch-1'"
            ).fetchall(),
            [("unadjusted-index-price",)],
        )

    def test_pending_calendar_quote_is_blocked(self) -> None:
        records = [self._record("2026-12-14", 4050.0)]
        save_index_quote_batch(
            self.conn,
            index_code="000300",
            source_symbol="sh000300",
            requested_start="20261214",
            requested_end="20261214",
            records=records,
            raw_row_count=1,
        )
        with self.assertRaisesRegex(ValueError, "has not passed source and calendar verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0],
            0,
        )

    def test_main_quote_value_mismatch_blocks_calculation(self) -> None:
        self._save_valid_quotes()
        self.conn.execute(
            "UPDATE daily_index_quotes SET close=close+1 WHERE index_code='000300'"
        )
        with self.assertRaisesRegex(ValueError, "has not passed source and calendar verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_conflicting_duplicate_audit_copy_blocks_calculation(self) -> None:
        records = [self._record("2026-12-14", 4050.0, "first")]
        save_index_quote_batch(
            self.conn,
            index_code="000300",
            source_symbol="sh000300",
            requested_start="20261214",
            requested_end="20261214",
            records=records,
            raw_row_count=1,
        )
        duplicate = [self._record("2026-12-14", 4050.0, "different-source-row")]
        save_index_quote_batch(
            self.conn,
            index_code="000300",
            source_symbol="sh000300",
            requested_start="20261214",
            requested_end="20261214",
            records=duplicate,
            raw_row_count=1,
        )
        self._import_calendar()
        validate_and_update_quote_audit(self.conn, "000300", "2026-12-14")
        with self.assertRaisesRegex(ValueError, "has not passed source and calendar verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_revoked_calendar_returns_quotes_to_pending_and_blocks_calculation(self) -> None:
        self._save_valid_quotes()
        affected = revoke_calendar_version(
            self.conn,
            exchange="SSE",
            version_name="SSE-2026-v1",
            revoked_by="test-reviewer",
            revocation_note="Test revocation.",
        )
        self.assertGreater(affected, 0)
        with self.assertRaisesRegex(ValueError, "has not passed source and calendar verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_calendar_code_mismatch_blocks_index_calculation(self) -> None:
        self._save_valid_quotes()
        self.conn.execute(
            "UPDATE index_master SET calendar_code='HKEX' WHERE index_code='000300'"
        )
        with self.assertRaisesRegex(ValueError, "has not passed source and calendar verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_etf_run_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "INDEX runs only"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn,
                IndicatorRun("r", "b", "000300", "ETF", "2026-12-14", {}, {}),
                self.config,
            )


if __name__ == "__main__":
    unittest.main()
