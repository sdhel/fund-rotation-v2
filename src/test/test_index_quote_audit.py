from __future__ import annotations

import json
import sqlite3
import unittest

from src.DT1.DT1_0.index_quote_audit import (
    IndexQuoteRecord, initialize_index_quote_schema, save_index_quote_batch,
    upsert_index_master,
)


class IndexQuoteAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("""CREATE TABLE daily_quotes (
            code TEXT NOT NULL, trade_date TEXT NOT NULL, open REAL, high REAL,
            low REAL, close REAL, volume REAL, amount REAL,
            PRIMARY KEY(code, trade_date)
        )""")
        initialize_index_quote_schema(self.conn)
        upsert_index_master(
            self.conn, index_code="000300", index_name="沪深300", market="CN",
            source_symbol="sh000300", configured_start_date="20200101",
        )
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def record(self, close: float = 101.0) -> IndexQuoteRecord:
        return IndexQuoteRecord(
            "000300", "2026-12-16", 100.0, 102.0, 99.0, close,
            json.dumps({"date": "2026-12-16", "open": 100, "high": 102, "low": 99, "close": close}),
        )

    def save(self, records: list[IndexQuoteRecord]):
        return save_index_quote_batch(
            self.conn, index_code="000300", source_symbol="sh000300",
            requested_start="20261216", requested_end="20261216", records=records,
        )

    def test_saves_quality_valid_index_quote_separately_without_calendar(self) -> None:
        batch, count = self.save([self.record()])
        self.assertEqual(count, 1)
        self.assertEqual(self.conn.execute(
            "SELECT open,high,low,close,quality_status FROM daily_index_quotes"
        ).fetchone(), (100.0, 102.0, 99.0, 101.0, "VALID"))
        audit = self.conn.execute(
            "SELECT source_id,ingestion_status,quality_status FROM index_quote_ingestion_batches WHERE batch_id=?",
            (batch,),
        ).fetchone()
        self.assertEqual(audit, ("akshare.index_zh_daily_tx", "SUCCESS", "PENDING_CALENDAR"))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM daily_quotes").fetchone()[0], 0)

    def test_identical_repeat_is_idempotent_for_daily_quote(self) -> None:
        self.save([self.record()])
        _, count = self.save([self.record()])
        self.assertEqual(count, 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM daily_index_quotes").fetchone()[0], 1)

    def test_conflicting_repeat_is_audited_and_does_not_overwrite(self) -> None:
        self.save([self.record(101.0)])
        batch, _ = self.save([self.record(101.5)])
        self.assertEqual(self.conn.execute(
            "SELECT close FROM daily_index_quotes WHERE index_code='000300'"
        ).fetchone()[0], 101.0)
        self.assertEqual(self.conn.execute(
            "SELECT quality_status,quality_reason FROM index_quote_ingestion_records WHERE batch_id=?",
            (batch,),
        ).fetchone(), ("INVALID", "SOURCE_DATA_CONFLICT_REQUIRES_REVIEW"))

    def test_nonnumeric_conflicting_repeat_is_audited_without_crashing(self) -> None:
        self.save([self.record(101.0)])
        bad = IndexQuoteRecord(
            "000300", "2026-12-16", 100.0, 102.0, 99.0, "bad", "{}",
        )
        batch, count = self.save([bad])
        self.assertEqual(count, 1)
        self.assertEqual(self.conn.execute(
            "SELECT close,quality_status FROM daily_index_quotes WHERE index_code='000300'"
        ).fetchone(), (101.0, "VALID"))
        self.assertEqual(self.conn.execute(
            "SELECT quality_status,quality_reason FROM index_quote_ingestion_records WHERE batch_id=?",
            (batch,),
        ).fetchone(), ("INVALID", "SOURCE_DATA_CONFLICT_REQUIRES_REVIEW"))

    def test_invalid_ohlc_is_saved_to_daily_table_and_marked_invalid(self) -> None:
        bad = IndexQuoteRecord("000300", "2026-12-16", 100.0, 98.0, 99.0, 101.0, "{}")
        batch, count = self.save([bad])
        self.assertEqual(count, 1)
        self.assertEqual(self.conn.execute(
            "SELECT open,high,low,close,quality_status,quality_reason FROM daily_index_quotes"
        ).fetchone(), (100.0, 98.0, 99.0, 101.0, "INVALID", "INVALID_OHLC_HIGH"))
        self.assertEqual(self.conn.execute(
            "SELECT quality_status,quality_reason FROM index_quote_ingestion_records WHERE batch_id=?",
            (batch,),
        ).fetchone(), ("INVALID", "INVALID_OHLC_HIGH"))

    def test_missing_ohlc_is_saved_as_invalid_dated_quote(self) -> None:
        bad = IndexQuoteRecord("000300", "2026-12-16", 100.0, None, 99.0, 101.0, "{}")
        self.save([bad])
        self.assertEqual(self.conn.execute(
            "SELECT trade_date,high,quality_status,quality_reason FROM daily_index_quotes"
        ).fetchone(), ("2026-12-16", None, "INVALID", "MISSING_HIGH"))

    def test_boolean_index_price_is_saved_as_invalid_observation(self) -> None:
        bad = IndexQuoteRecord(
            "000300", "2026-12-16", True, 102.0, 99.0, 101.0, "{}",
        )
        batch, count = self.save([bad])
        self.assertEqual(count, 1)
        self.assertEqual(self.conn.execute(
            "SELECT open,quality_status,quality_reason FROM daily_index_quotes"
        ).fetchone(), (1.0, "INVALID", "INVALID_TYPE_OPEN"))
        self.assertEqual(self.conn.execute(
            "SELECT quality_status,quality_reason FROM index_quote_ingestion_records WHERE batch_id=?",
            (batch,),
        ).fetchone(), ("INVALID", "INVALID_TYPE_OPEN"))

    def test_duplicate_date_in_batch_fails_before_any_write(self) -> None:
        with self.assertRaises(ValueError):
            self.save([self.record(), self.record()])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_batches").fetchone()[0], 0)

    def test_master_first_available_date_is_actual_first_returned_date(self) -> None:
        self.save([IndexQuoteRecord("000300", "2020-01-02", 10, 11, 9, 10.5, "{}")])
        self.assertEqual(self.conn.execute(
            "SELECT first_available_date FROM index_master WHERE index_code='000300'"
        ).fetchone()[0], "2020-01-02")

    def test_legacy_index_master_gets_calendar_code_backfilled(self) -> None:
        legacy = sqlite3.connect(":memory:")
        legacy.execute("""
            CREATE TABLE index_master (
                index_code TEXT PRIMARY KEY,
                index_name TEXT NOT NULL,
                market TEXT NOT NULL,
                source_id TEXT NOT NULL,
                source_symbol TEXT NOT NULL,
                configured_start_date TEXT NOT NULL,
                first_available_date TEXT,
                enabled INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        legacy.executemany(
            """INSERT INTO index_master
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            [
                ("000300", "沪深300", "CN", "akshare.index_zh_daily_tx",
                 "sh000300", "20200101", None, 1, "t0", "t0"),
                ("HSTECH", "恒生科技", "HK", "akshare.index_zh_daily_tx",
                 "hkHSTECH", "20200101", None, 1, "t0", "t0"),
            ],
        )
        initialize_index_quote_schema(legacy)
        mappings = legacy.execute(
            "SELECT index_code,calendar_code FROM index_master ORDER BY index_code"
        ).fetchall()
        self.assertEqual(mappings, [("000300", "SSE"), ("HSTECH", "HKEX")])
        legacy.close()


if __name__ == "__main__":
    unittest.main()
