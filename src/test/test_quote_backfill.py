"""Tests for safe quote chunk deduplication without calendar dependencies."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest

from src.DT1.quote_backfill import _record_matches_master, completed_chunk_exists, iter_date_chunks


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

    def test_resume_does_not_skip_when_raw_rows_are_unaccounted_for(self) -> None:
        self._insert_complete_batch()
        self.conn.execute("UPDATE quote_ingestion_batches SET raw_row_count=4 WHERE batch_id='b1'")
        self.assertFalse(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_resume_does_not_skip_invalid_or_conflicting_audit_copy(self) -> None:
        self._insert_complete_batch()
        self.conn.execute(
            """UPDATE quote_ingestion_records SET indicator_quality_status='INVALID',
               indicator_quality_reason='SOURCE_DATA_CONFLICT_REQUIRES_REVIEW'
               WHERE trade_date='2026-01-05'"""
        )
        self.assertFalse(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_record_match_rejects_non_object_json_payload(self) -> None:
        row_json = "[]"
        ref = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        self.assertFalse(_record_matches_master(row_json, ref, (
            "510720", "2026-01-01", 10.0, 10.0, 10.0, 10.0, 100.0, 1000.0,
        )))

    def test_resume_does_not_skip_when_master_quote_differs_from_audit(self) -> None:
        self._insert_complete_batch()
        self.conn.execute("UPDATE daily_quotes SET close=99 WHERE trade_date='2026-01-05'")
        self.assertFalse(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_resume_does_not_skip_when_same_row_has_wrong_source_audit_copy(self) -> None:
        self._insert_complete_batch()
        payload = {"code":"510720","trade_date":"2026-01-01","open":10.0,"high":10.0,
                   "low":10.0,"close":10.0,"volume":100.0,"amount":1000.0}
        row_json = json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        ref = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        self.conn.execute(
            """INSERT INTO quote_ingestion_batches VALUES
               ('b2','other.provider','20260101','20260105','SUCCESS',
                1,1,0,'2026-12-17T00:00:00+00:00','OTHER','VALID')"""
        )
        self.conn.execute(
            """INSERT INTO quote_ingestion_records VALUES
               ('b2','510720','2026-01-01',?,?,'PASS','VALID',NULL)""",
            (ref,row_json),
        )
        self.assertFalse(completed_chunk_exists(self.conn,"510720","20260101","20260105"))

    def test_resume_does_not_require_calendar_tables(self) -> None:
        self._insert_complete_batch()
        self.assertTrue(completed_chunk_exists(self.conn,"510720","20260101","20260105"))


if __name__ == "__main__":
    unittest.main()
