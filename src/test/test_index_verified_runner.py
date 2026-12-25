from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest

from src.DT1.DT1_0.index_quote_audit import (
    IndexQuoteRecord, initialize_index_quote_schema, save_index_quote_batch,
    upsert_index_master,
)
from src.DT3.DT3_1_indicators.dt3_1_3_repository import IndicatorRun
from src.DT3.DT3_1_indicators.dt3_1_7_runner import IndexTechnicalConfig, MACDConfig
from src.DT3.DT3_1_indicators.dt3_1_11_schema import initialize_v32_schema
from src.DT3.DT3_2_index_indicators import calculate_and_save_index_technical_batch_from_db


class IndexVerifiedRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("""CREATE TABLE etf_master (
            code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT, exchange TEXT
        )""")
        initialize_index_quote_schema(self.conn)
        initialize_v32_schema(self.conn)
        upsert_index_master(
            self.conn, index_code="000300", index_name="沪深300", market="CN",
            source_symbol="sh000300", configured_start_date="20200101",
        )
        self.conn.commit()
        self.config = IndexTechnicalConfig(
            return_periods=(1,), ma_periods=(1,),
            macd=MACDConfig(1, 2, 1, 2.0, 2),
            volatility_period=1, annualization_factor=252.0,
            volatility_ddof=0, drawdown_period=2,
        )

    def tearDown(self) -> None:
        self.conn.close()

    def _record(self, trade_date: str, close: float, raw_marker: str = "same") -> IndexQuoteRecord:
        open_price = close - 1.0
        high = close + 1.0
        low = close - 2.0
        raw = json.dumps({
            "index_code": "000300", "trade_date": trade_date,
            "open": open_price, "high": high, "low": low, "close": close,
            "marker": raw_marker,
        }, ensure_ascii=False, sort_keys=True)
        return IndexQuoteRecord("000300", trade_date, open_price, high, low, close, raw)

    def _save_quotes(self, *, mark_batch_valid: bool = True) -> str:
        records = [
            self._record("2026-12-11", 4000.0),
            self._record("2026-12-14", 4050.0),
        ]
        batch_id, _ = save_index_quote_batch(
            self.conn, index_code="000300", source_symbol="sh000300",
            requested_start="20261211", requested_end="20261214",
            records=records, raw_row_count=2,
        )
        if mark_batch_valid:
            self.conn.execute(
                "UPDATE index_quote_ingestion_batches SET quality_status='VALID' WHERE batch_id=?",
                (batch_id,),
            )
        self.conn.commit()
        return batch_id

    def _run(self, as_of_date: str = "2026-12-14") -> IndicatorRun:
        return IndicatorRun(
            "index-run-1", "index-batch-1", "000300", "INDEX", as_of_date,
            {"parameter_source": "explicit-test-config"},
            {"source_id": "akshare.index_zh_daily_tx"},
        )

    def test_valid_quotes_calculate_without_calendar_tables_or_gap_bars(self) -> None:
        self._save_quotes()
        saved = calculate_and_save_index_technical_batch_from_db(
            self.conn, self._run(), self.config,
        )
        self.assertGreater(saved, 0)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0], 1,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM indicator_results_v32 WHERE code='000300' AND batch_id='index-batch-1'"
            ).fetchone()[0], saved,
        )

    def test_main_quote_value_mismatch_blocks_calculation(self) -> None:
        self._save_quotes()
        self.conn.execute(
            "UPDATE daily_index_quotes SET close=close+1 WHERE index_code='000300'"
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_conflicting_duplicate_audit_copy_blocks_calculation(self) -> None:
        self._save_quotes()
        duplicate = [self._record("2026-12-14", 4050.0, "different-source-row")]
        save_index_quote_batch(
            self.conn, index_code="000300", source_symbol="sh000300",
            requested_start="20261214", requested_end="20261214",
            records=duplicate, raw_row_count=1,
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_non_object_audit_payload_blocks_calculation(self) -> None:
        self._save_quotes()
        row_json = "[]"
        ref = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        self.conn.execute(
            """UPDATE index_quote_ingestion_records
               SET source_row_json=?, source_record_ref=?
               WHERE index_code='000300' AND trade_date='2026-12-14'""",
            (row_json, ref),
        )
        self.conn.execute(
            """UPDATE daily_index_quotes SET source_record_ref=?
               WHERE index_code='000300' AND trade_date='2026-12-14'""",
            (ref,),
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_audit_outside_batch_date_range_blocks_calculation(self) -> None:
        self._save_quotes()
        self.conn.execute(
            """UPDATE index_quote_ingestion_batches
               SET requested_start='20261215'
               WHERE index_code='000300'"""
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_batch_persisted_count_mismatch_blocks_calculation(self) -> None:
        self._save_quotes()
        self.conn.execute(
            """UPDATE index_quote_ingestion_batches
               SET persisted_record_count=persisted_record_count+1
               WHERE index_code='000300'"""
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_latest_date_must_have_a_quote(self) -> None:
        self._save_quotes()
        with self.assertRaisesRegex(ValueError, "latest loaded daily index quote date"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run("2026-12-15"), self.config,
            )

    def test_etf_run_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "INDEX runs only"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn,
                IndicatorRun("r", "b", "000300", "ETF", "2026-12-14", {}, {}),
                self.config,
            )

    def test_pending_review_batch_blocks_even_when_latest_quote_is_valid(self) -> None:
        self._save_quotes(mark_batch_valid=False)
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_results_v32").fetchone()[0], 0)

    def test_earlier_pending_batch_blocks_entire_history(self) -> None:
        first = self._record("2026-12-11", 4000.0)
        first_batch, _ = save_index_quote_batch(
            self.conn, index_code="000300", source_symbol="sh000300",
            requested_start="20261211", requested_end="20261211",
            records=[first], raw_row_count=1,
        )
        second = self._record("2026-12-14", 4050.0)
        second_batch, _ = save_index_quote_batch(
            self.conn, index_code="000300", source_symbol="sh000300",
            requested_start="20261214", requested_end="20261214",
            records=[second], raw_row_count=1,
        )
        self.conn.execute(
            "UPDATE index_quote_ingestion_batches SET quality_status='VALID' WHERE batch_id=?",
            (second_batch,),
        )
        self.conn.commit()
        self.assertEqual(
            self.conn.execute(
                "SELECT quality_status FROM index_quote_ingestion_batches WHERE batch_id=?",
                (first_batch,),
            ).fetchone()[0],
            "PENDING_REVIEW",
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0], 0)

    def test_rejected_rows_block_batch_even_when_counts_reconcile(self) -> None:
        batch_id = self._save_quotes()
        self.conn.execute(
            """INSERT INTO index_quote_ingestion_rejections
               (batch_id,source_row_index,source_row_json,rejection_reason,created_at)
               VALUES (?,?,?,?,?)""",
            (batch_id, 99, '{"date":"2026-12-12"}', "TEST_REJECT", "t0"),
        )
        self.conn.execute(
            """UPDATE index_quote_ingestion_batches
               SET raw_row_count=3,rejected_record_count=1 WHERE batch_id=?""",
            (batch_id,),
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0], 0)


    def test_pending_calendar_batch_blocks_calculation(self) -> None:
        batch_id = self._save_quotes()
        self.conn.execute(
            "UPDATE index_quote_ingestion_batches SET quality_status='PENDING_CALENDAR' WHERE batch_id=?",
            (batch_id,),
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_results_v32").fetchone()[0], 0)

    def test_invalid_batch_blocks_calculation(self) -> None:
        batch_id = self._save_quotes()
        self.conn.execute(
            "UPDATE index_quote_ingestion_batches SET quality_status='INVALID' WHERE batch_id=?",
            (batch_id,),
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_results_v32").fetchone()[0], 0)

    def test_identical_duplicate_audit_copy_with_pending_batch_blocks_calculation(self) -> None:
        self._save_quotes()
        # The second pull stores an identical source row for the same date,
        # but its batch remains PENDING_REVIEW. Every copy must be verified.
        duplicate = [self._record("2026-12-14", 4050.0)]
        duplicate_batch_id, _ = save_index_quote_batch(
            self.conn, index_code="000300", source_symbol="sh000300",
            requested_start="20261214", requested_end="20261214",
            records=duplicate, raw_row_count=1,
        )
        self.conn.commit()
        self.assertEqual(
            self.conn.execute(
                "SELECT quality_status FROM index_quote_ingestion_batches WHERE batch_id=?",
                (duplicate_batch_id,),
            ).fetchone()[0],
            "PENDING_REVIEW",
        )
        with self.assertRaisesRegex(ValueError, "source and quality verification"):
            calculate_and_save_index_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_runs").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM indicator_results_v32").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
