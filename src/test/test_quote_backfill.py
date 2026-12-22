"""Tests for safe quote chunk deduplication without calendar dependencies."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest

from src.DT1.quote_backfill import completed_chunk_exists, iter_date_chunks


class QuoteBackfillTests(unittest.TestCase):
    def test_date_chunks_are_inclusive_contiguous_and_non_overlapping(self) -> None:
        self.assertEqual(list(iter_date_chunks("20260101", "20260205", 31)), [
            ("20260101", "20260131"), ("20260201", "20260205"),
        ])

    def test_date_chunk_rejects_non_positive_length(self) -> None:
        with self.assertRaises(ValueError):
            list(iter_date_chunks("20260101", "20260102", 0))

    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript("""
            CREATE TABLE exchange_calendar_versions (
                version_id TEXT, version_name TEXT, exchange TEXT, status TEXT,
                valid_from TEXT, valid_to TEXT
            );
            CREATE TABLE exchange_calendar_days (version_id TEXT, calendar_date TEXT, is_trading_day INTEGER);
            CREATE TABLE quote_ingestion_batches (
                batch_id TEXT, source_id TEXT, requested_start TEXT, requested_end TEXT,
                ingestion_status TEXT, raw_row_count INTEGER, persisted_record_count INTEGER,
                rejected_record_count INTEGER, fetched_at TEXT, calendar_version TEXT,
                quality_status TEXT
            );
            CREATE TABLE quote_ingestion_records (
                batch_id TEXT, code TEXT, trade_date TEXT, source_record_ref TEXT,
                source_row_json TEXT, ingestion_validation TEXT,
                indicator_quality_status TEXT, indicator_quality_reason TEXT
            );
            CREATE TABLE daily_quotes (
                code TEXT, trade_date TEXT, open REAL, high REAL, low REAL,
                close REAL, volume REAL, amount REAL, PRIMARY KEY(code,trade_date)
            );
        """)
        self.conn.execute(
            "INSERT INTO exchange_calendar_versions VALUES ('v1','CN-A-SHARE-2026-v1','SSE','VERIFIED','2026-01-01','2026-01-05')"
        )
        self.conn.executemany("INSERT INTO exchange_calendar_days VALUES ('v1',?,?)", [
            ("2026-01-01",1),("2026-01-02",1),("2026-01-03",0),("2026-01-04",0),("2026-01-05",1),
        ])

    def tearDown(self) -> None:
        self.conn.close()

    def _insert_complete_batch(self) -> None:
        self.conn.execute(
            """INSERT INTO quote_ingestion_batches VALUES
               ('b1','akshare.stock_zh_a_hist_tx','20260101','20260105','SUCCESS',
                3,3,0,'2026-12-16T00:00:00+00:00','CN-A-SHARE-2026-v1','CALENDAR_VERIFIED')"""
        )
        for day, close in (("2026-01-01",10.0),("2026-01-02",11.0),("2026-01-05",12.0)):
            payload = {"code":"510720","trade_date":day,"open":close,"high":close,
                       "low":close,"close":close,"volume":100.0,"amount":1000.0}
            row_json = json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":"))
            ref = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
            self.conn.execute("INSERT INTO daily_quotes VALUES (?,?,?,?,?,?,?,?)",
                ("510720",day,close,close,close,close,100.0,1000.0))
            self.conn.execute(
                """INSERT INTO quote_ingestion_records VALUES
                   ('b1','510720',?,?,?,'PASS','VALID',NULL)""", (day,ref,row_json),
            )

    def test_resume_skips_complete_clean_batch_without_calendar_verification(self) -> None:
        self._insert_complete_batch()
        self.assertTrue(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_resume_does_not_skip_incomplete_chunk(self) -> None:
        self._insert_complete_batch()
        self.conn.execute("DELETE FROM quote_ingestion_records WHERE trade_date='2026-01-05'")
        self.assertFalse(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_resume_does_not_skip_invalid_or_conflicting_audit_copy(self) -> None:
        self._insert_complete_batch()
        self.conn.execute(
            """UPDATE quote_ingestion_records SET indicator_quality_status='INVALID',
               indicator_quality_reason='SOURCE_DATA_CONFLICT_REQUIRES_REVIEW'
               WHERE trade_date='2026-01-05'"""
        )
        self.assertFalse(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_resume_does_not_skip_when_master_quote_differs_from_audit(self) -> None:
        self._insert_complete_batch()
        self.conn.execute("UPDATE daily_quotes SET close=99 WHERE trade_date='2026-01-05'")
        self.assertFalse(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_resume_does_not_require_calendar_tables_or_verified_version(self) -> None:
        self._insert_complete_batch()
        self.conn.execute("UPDATE exchange_calendar_versions SET status='PENDING_REVIEW'")
        self.assertTrue(completed_chunk_exists(self.conn,"510720","20260101","20260105"))


if __name__ == "__main__":
    unittest.main()
