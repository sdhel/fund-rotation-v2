"""Tests for quote provenance and pending-calendar audit behavior."""
from __future__ import annotations

import json
import sqlite3
import unittest

from src.quote_audit import (
    QuoteIngestionRecord,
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
        self.assertEqual(audit[2], "PENDING_CALENDAR")
        self.assertEqual(audit[3], "EXCHANGE_CALENDAR_NOT_VERIFIED")
        batch = self.conn.execute(
            "SELECT source_id, calendar_version, quality_status FROM quote_ingestion_batches WHERE batch_id=?",
            (batch_id,),
        ).fetchone()
        self.assertEqual(batch, (
            "akshare.stock_zh_a_hist_tx", "UNVERIFIED", "PENDING_CALENDAR"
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

    def test_empty_batch_is_noop(self) -> None:
        self.assertEqual(
            save_quote_ingestion_batch(self.conn, [], "20261214", "20261214"),
            ("", 0),
        )


if __name__ == "__main__":
    unittest.main()
