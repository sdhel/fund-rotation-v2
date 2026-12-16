"""Tests for chunked quote-history backfill and conservative resume decisions."""
from __future__ import annotations

import sqlite3
import unittest

from src.quote_backfill import completed_chunk_exists, iter_date_chunks


class QuoteBackfillTests(unittest.TestCase):
    def test_date_chunks_are_inclusive_contiguous_and_non_overlapping(self) -> None:
        chunks = list(iter_date_chunks("20260101", "20260205", 31))
        self.assertEqual(chunks, [
            ("20260101", "20260131"),
            ("20260201", "20260205"),
        ])

    def test_date_chunk_rejects_non_positive_length(self) -> None:
        with self.assertRaises(ValueError):
            list(iter_date_chunks("20260101", "20260102", 0))

    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript("""
            CREATE TABLE exchange_calendar_versions (
                version_id TEXT, exchange TEXT, status TEXT,
                valid_from TEXT, valid_to TEXT
            );
            CREATE TABLE exchange_calendar_days (
                version_id TEXT, calendar_date TEXT, is_trading_day INTEGER
            );
            CREATE TABLE quote_ingestion_batches (
                batch_id TEXT, source_id TEXT, requested_start TEXT,
                requested_end TEXT, ingestion_status TEXT,
                raw_row_count INTEGER, persisted_record_count INTEGER,
                rejected_record_count INTEGER, fetched_at TEXT
            );
            CREATE TABLE quote_ingestion_records (
                batch_id TEXT, code TEXT, trade_date TEXT,
                ingestion_validation TEXT, indicator_quality_status TEXT
            );
        """)
        self.conn.execute(
            """INSERT INTO exchange_calendar_versions
               VALUES ('v1','SSE','VERIFIED','2026-01-01','2026-01-05')"""
        )
        self.conn.executemany(
            "INSERT INTO exchange_calendar_days VALUES ('v1',?,?)",
            [
                ("2026-01-01", 1),
                ("2026-01-02", 1),
                ("2026-01-03", 0),
                ("2026-01-04", 0),
                ("2026-01-05", 1),
            ],
        )

    def tearDown(self) -> None:
        self.conn.close()

    def _insert_complete_batch(self) -> None:
        self.conn.execute(
            """INSERT INTO quote_ingestion_batches
               VALUES ('b1','akshare.stock_zh_a_hist_tx','20260101','20260105',
                       'SUCCESS',3,3,0,'2026-12-16T00:00:00+00:00')"""
        )
        self.conn.executemany(
            "INSERT INTO quote_ingestion_records VALUES ('b1','510720',?,'PASS','PENDING_CALENDAR')",
            [
                ("2026-01-01",),
                ("2026-01-02",),
                ("2026-01-05",),
            ],
        )

    def test_resume_skips_only_complete_successful_calendar_coverage(self) -> None:
        self._insert_complete_batch()
        self.assertTrue(completed_chunk_exists(
            self.conn, "510720", "20260101", "20260105"
        ))

    def test_resume_does_not_skip_incomplete_chunk(self) -> None:
        self._insert_complete_batch()
        self.conn.execute(
            "DELETE FROM quote_ingestion_records WHERE trade_date='2026-01-05'"
        )
        self.assertFalse(completed_chunk_exists(
            self.conn, "510720", "20260101", "20260105"
        ))

    def test_resume_does_not_skip_chunk_with_invalid_quality_record(self) -> None:
        self._insert_complete_batch()
        self.conn.execute(
            """UPDATE quote_ingestion_records
               SET indicator_quality_status='INVALID'
               WHERE trade_date='2026-01-05'"""
        )
        self.assertFalse(completed_chunk_exists(
            self.conn, "510720", "20260101", "20260105"
        ))

    def test_resume_does_not_skip_without_one_verified_calendar(self) -> None:
        self._insert_complete_batch()
        self.conn.execute(
            "UPDATE exchange_calendar_versions SET status='PENDING_REVIEW'"
        )
        self.assertFalse(completed_chunk_exists(
            self.conn, "510720", "20260101", "20260105"
        ))


if __name__ == "__main__":
    unittest.main()
