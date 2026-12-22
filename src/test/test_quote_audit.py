"""Tests for quote provenance and ingestion outcome auditing."""
from __future__ import annotations

import json
import sqlite3
import unittest

from src.DT1.DT1_3_quote_audit import (
    QuoteIngestionRecord,
    QuoteIngestionRejection,
    initialize_quote_audit_schema,
    save_quote_ingestion_batch,
)


class QuoteAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            """CREATE TABLE daily_quotes (
                code TEXT NOT NULL, trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                volume REAL, amount REAL,
                PRIMARY KEY (code, trade_date)
            )"""
        )
        initialize_quote_audit_schema(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def test_saves_quote_and_append_only_source_fingerprint(self) -> None:
        record = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.004, 12345.0, 123456.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [record], "20261214", "20261214"
        )
        self.assertTrue(batch_id)
        self.assertEqual(count, 1)
        quote = self.conn.execute(
            "SELECT close FROM daily_quotes WHERE code=? AND trade_date=?",
            ("510720", "2026-12-14"),
        ).fetchone()
        self.assertEqual(quote, (1.004,))
        audit = self.conn.execute(
            """SELECT source_record_ref, source_row_json, indicator_quality_status,
                      indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertTrue(str(audit[0]).startswith("sha256:"))
        self.assertEqual(json.loads(audit[1])["code"], "510720")
        self.assertEqual(audit[2], "VALID")
        self.assertIsNone(audit[3])
        batch = self.conn.execute(
            """SELECT source_id, calendar_version, quality_status,
                      ingestion_status, raw_row_count, rejected_record_count
               FROM quote_ingestion_batches WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(batch, (
            "akshare.stock_zh_a_hist_tx", "UNVERIFIED", "PENDING_CALENDAR",
            "SUCCESS", 1, 0,
        ))

    def test_duplicate_key_in_one_batch_is_rejected_without_partial_write(self) -> None:
        record = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.004, 12345.0, 123456.0
        )
        with self.assertRaises(ValueError):
            save_quote_ingestion_batch(
                self.conn, [record, record], "20261214", "20261214"
            )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM daily_quotes").fetchone()[0], 0
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM quote_ingestion_batches").fetchone()[0], 0
        )

    def test_changed_source_quote_does_not_overwrite_master_and_is_flagged(self) -> None:
        original = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.004, 12345.0, 123456.0
        )
        save_quote_ingestion_batch(self.conn, [original], "20261214", "20261214")
        changed = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.005, 12345.0, 123456.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [changed], "20261214", "20261214"
        )
        self.assertEqual(count, 1)
        master_close = self.conn.execute(
            "SELECT close FROM daily_quotes WHERE code='510720' AND trade_date='2026-12-14'"
        ).fetchone()[0]
        self.assertEqual(master_close, 1.004)
        audit = self.conn.execute(
            """SELECT indicator_quality_status,indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""", (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("INVALID", "SOURCE_DATA_CONFLICT_REQUIRES_REVIEW"))

    def test_boolean_quote_values_are_invalid(self) -> None:
        record = QuoteIngestionRecord(
            "510720", "2026-12-17", True, 1.003, 1.000, 1.002, 1000.0, 1002.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [record], "20261217", "20261217"
        )
        self.assertEqual(count, 1)
        audit = self.conn.execute(
            """SELECT indicator_quality_status, indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("INVALID", "INVALID_TYPE_OPEN"))

    def test_boolean_volume_is_invalid(self) -> None:
        record = QuoteIngestionRecord(
            "510720", "2026-12-18", 1.001, 1.003, 1.000, 1.002, True, 1002.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [record], "20261218", "20261218"
        )
        audit = self.conn.execute(
            """SELECT indicator_quality_status, indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("INVALID", "INVALID_TYPE_VOLUME"))

    def test_nonnumeric_quote_value_is_invalid_without_crashing_batch(self) -> None:
        record = QuoteIngestionRecord(
            "510720", "2026-12-19", "not-a-price", 1.003, 1.000, 1.002, 1000.0, 1002.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [record], "20261219", "20261219"
        )
        self.assertEqual(count, 1)
        audit = self.conn.execute(
            """SELECT indicator_quality_status, indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("INVALID", "NON_NUMERIC_OPEN"))

    def test_nonnumeric_repeat_is_audited_invalid_without_crashing(self) -> None:
        original = QuoteIngestionRecord(
            "510720", "2026-12-20", 1.001, 1.003, 1.000, 1.002, 1000.0, 1002.0
        )
        save_quote_ingestion_batch(self.conn, [original], "20261220", "20261220")
        changed = QuoteIngestionRecord(
            "510720", "2026-12-20", 1.001, 1.003, 1.000, "bad", 1000.0, 1002.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [changed], "20261220", "20261220"
        )
        self.assertEqual(count, 1)
        self.assertEqual(self.conn.execute(
            "SELECT close FROM daily_quotes WHERE code='510720' AND trade_date='2026-12-20'"
        ).fetchone(), (1.002,))
        self.assertEqual(self.conn.execute(
            "SELECT indicator_quality_status,indicator_quality_reason FROM quote_ingestion_records WHERE batch_id=?",
            (batch_id,),
        ).fetchone(), ("INVALID", "SOURCE_DATA_CONFLICT_REQUIRES_REVIEW"))

    def test_missing_ohlc_is_persisted_as_invalid_observation(self) -> None:
        record = QuoteIngestionRecord(
            "510720", "2026-12-16", 1.001, None, 1.000, 1.002, 1000.0, 1002.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [record], "20261216", "20261216"
        )
        self.assertEqual(count, 1)
        master = self.conn.execute(
            "SELECT high FROM daily_quotes WHERE code='510720' AND trade_date='2026-12-16'"
        ).fetchone()
        self.assertEqual(master, (None,))
        audit = self.conn.execute(
            """SELECT indicator_quality_status, indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("INVALID", "MISSING_HIGH"))

    def test_zero_volume_is_retained_as_invalid_with_reason(self) -> None:
        record = QuoteIngestionRecord(
            "510720", "2026-12-15", 1.001, 1.003, 1.000, 1.002, 0.0, 0.0
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [record], "20261215", "20261215"
        )
        self.assertEqual(count, 1)
        audit = self.conn.execute(
            """SELECT indicator_quality_status, indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("INVALID", "ZERO_TRADE_VOLUME"))

    def test_empty_request_creates_auditable_batch(self) -> None:
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [], "20261214", "20261214",
            raw_row_count=0, ingestion_status="EMPTY",
            note="Source returned an empty DataFrame.",
        )
        self.assertTrue(batch_id)
        self.assertEqual(count, 0)
        batch = self.conn.execute(
            """SELECT ingestion_status, persisted_record_count, raw_row_count, note
               FROM quote_ingestion_batches WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(batch, (
            "EMPTY", 0, 0, "Source returned an empty DataFrame."
        ))

    def test_failed_request_is_audited_with_error_details(self) -> None:
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [], "20261214", "20261214",
            ingestion_status="FAILED",
            error_type="TimeoutError",
            error_message="request timed out",
        )
        self.assertEqual(count, 0)
        batch = self.conn.execute(
            """SELECT ingestion_status, error_type, error_message
               FROM quote_ingestion_batches WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(batch, ("FAILED", "TimeoutError", "request timed out"))

    def test_rejected_source_rows_are_preserved_with_reason(self) -> None:
        rejection = QuoteIngestionRejection(
            3,
            '{"日期":null,"开盘":1.0}',
            "MISSING_TRADE_DATE",
        )
        batch_id, count = save_quote_ingestion_batch(
            self.conn, [], "20261214", "20261214",
            rejections=[rejection], raw_row_count=1,
        )
        self.assertEqual(count, 0)
        row = self.conn.execute(
            """SELECT source_row_index, source_row_json, rejection_reason
               FROM quote_ingestion_rejections WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(row, (3, '{"日期":null,"开盘":1.0}', "MISSING_TRADE_DATE"))
        status = self.conn.execute(
            "SELECT ingestion_status FROM quote_ingestion_batches WHERE batch_id=?",
            (batch_id,),
        ).fetchone()
        self.assertEqual(status, ("PARTIAL",))

    def test_legacy_batch_schema_gets_additive_migration(self) -> None:
        legacy = sqlite3.connect(":memory:")
        legacy.execute(
            """CREATE TABLE quote_ingestion_batches (
                batch_id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
                source_endpoint TEXT NOT NULL, requested_start TEXT NOT NULL,
                requested_end TEXT NOT NULL, fetched_at TEXT NOT NULL,
                persisted_record_count INTEGER NOT NULL,
                calendar_version TEXT NOT NULL, quality_status TEXT NOT NULL,
                note TEXT NOT NULL
            )"""
        )
        legacy.execute(
            """CREATE TABLE daily_quotes (
                code TEXT NOT NULL, trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL, volume REAL, amount REAL,
                PRIMARY KEY (code, trade_date)
            )"""
        )
        initialize_quote_audit_schema(legacy)
        columns = {
            row[1] for row in legacy.execute(
                "PRAGMA table_info(quote_ingestion_batches)"
            ).fetchall()
        }
        self.assertTrue({
            "ingestion_status", "raw_row_count", "rejected_record_count",
            "error_type", "error_message",
        }.issubset(columns))
        legacy.close()


if __name__ == "__main__":
    unittest.main()
