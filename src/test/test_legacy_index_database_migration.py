from __future__ import annotations

import hashlib
import sqlite3
import unittest
from datetime import date, timedelta

from src.DT1.DT1_0.index_quote_audit import initialize_index_quote_schema


class LegacyIndexDatabaseMigrationTests(unittest.TestCase):
    def test_full_size_legacy_index_data_is_preserved(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            conn.executescript("""
                CREATE TABLE index_master (
                    index_code TEXT PRIMARY KEY,
                    index_name TEXT NOT NULL,
                    market TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_symbol TEXT NOT NULL,
                    configured_start_date TEXT NOT NULL,
                    first_available_date TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE index_quote_ingestion_batches (
                    batch_id TEXT PRIMARY KEY,
                    index_code TEXT NOT NULL REFERENCES index_master(index_code),
                    source_id TEXT NOT NULL,
                    source_endpoint TEXT NOT NULL,
                    source_symbol TEXT NOT NULL,
                    requested_start TEXT NOT NULL,
                    requested_end TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    raw_row_count INTEGER NOT NULL CHECK(raw_row_count >= 0),
                    persisted_record_count INTEGER NOT NULL CHECK(persisted_record_count >= 0),
                    rejected_record_count INTEGER NOT NULL CHECK(rejected_record_count >= 0),
                    ingestion_status TEXT NOT NULL CHECK(ingestion_status IN ('SUCCESS','EMPTY','PARTIAL','FAILED')),
                    quality_status TEXT NOT NULL DEFAULT 'PENDING_CALENDAR',
                    note TEXT NOT NULL,
                    error_type TEXT,
                    error_message TEXT
                );
                CREATE TABLE daily_index_quotes (
                    index_code TEXT NOT NULL REFERENCES index_master(index_code),
                    trade_date TEXT NOT NULL,
                    open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
                    source_batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
                    source_record_ref TEXT NOT NULL,
                    quality_status TEXT NOT NULL CHECK(quality_status IN ('PENDING_CALENDAR','INVALID')),
                    quality_reason TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(index_code,trade_date)
                );
                CREATE INDEX idx_legacy_batch_source_symbol
                    ON index_quote_ingestion_batches(source_symbol);
                CREATE TRIGGER trg_legacy_batch_insert_guard
                    AFTER INSERT ON index_quote_ingestion_batches
                    BEGIN SELECT 1; END;
                CREATE TABLE index_quote_ingestion_rejections (
                    batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
                    source_row_index INTEGER NOT NULL,
                    source_row_json TEXT NOT NULL,
                    rejection_reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(batch_id,source_row_index)
                );
                CREATE TABLE index_quote_ingestion_records (
                    batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
                    index_code TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    source_record_ref TEXT NOT NULL,
                    source_row_json TEXT NOT NULL,
                    ingestion_validation TEXT NOT NULL CHECK(ingestion_validation IN ('PASS','REJECTED')),
                    quality_status TEXT NOT NULL CHECK(quality_status IN ('PENDING_CALENDAR','INVALID')),
                    quality_reason TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(batch_id,index_code,trade_date)
                );
            """)

            indexes = [
                ("000300", "CN", "sh000300", 1686),
                ("000688", "CN", "sh000688", 1686),
                ("000922", "CN", "sh000922", 1686),
                ("399006", "CN", "sz399006", 1686),
                ("HSTECH", "HK", "hkHSTECH", 1575),
            ]
            conn.executemany(
                """INSERT INTO index_master
                   (index_code,index_name,market,source_id,source_symbol,configured_start_date,
                    first_available_date,enabled,created_at,updated_at)
                   VALUES (?,?,?,'akshare.index_zh_daily_tx',?,'20200101',?,1,'t0','t1')""",
                [(code, code, market, symbol, "2020-01-02") for code, market, symbol, _ in indexes],
            )

            batch_ids: dict[str, tuple[str, str]] = {}
            batch_rows = []
            for code, market, symbol, count in indexes:
                pair = (f"{code}-batch-a", f"{code}-batch-b")
                batch_ids[code] = pair
                for batch_id in pair:
                    batch_rows.append((
                        batch_id, code, "akshare.index_zh_daily_tx", "Tencent historical",
                        symbol, "20200101", "20261231", "2026-12-20T00:00:00Z",
                        count, count, 0, "SUCCESS", "PENDING_CALENDAR", "legacy fixture",
                        None, None,
                    ))
            conn.executemany(
                """INSERT INTO index_quote_ingestion_batches
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                batch_rows,
            )

            quote_rows = []
            audit_rows = []
            for code, market, symbol, count in indexes:
                first_batch, second_batch = batch_ids[code]
                start = date(2020, 1, 2)
                for offset in range(count):
                    trade_date = (start + timedelta(days=offset)).isoformat()
                    price = 100.0 + offset / 10000
                    ref = f"{code}:{trade_date}"
                    raw_json = (
                        '{"index_code":"' + code + '","trade_date":"' + trade_date +
                        '","open":100.0,"high":101.0,"low":99.0,"close":100.5}'
                    )
                    quote_rows.append((
                        code, trade_date, 100.0, 101.0, 99.0, price,
                        first_batch, ref, "PENDING_CALENDAR", None, "t2",
                    ))
                    for batch_id in (first_batch, second_batch):
                        audit_rows.append((
                            batch_id, code, trade_date, ref, raw_json, "PASS",
                            "PENDING_CALENDAR", None, "t2",
                        ))

            conn.executemany(
                "INSERT INTO daily_index_quotes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                quote_rows,
            )
            conn.executemany(
                "INSERT INTO index_quote_ingestion_records VALUES (?,?,?,?,?,?,?,?,?)",
                audit_rows,
            )
            conn.commit()

            def digest(query: str) -> str:
                h = hashlib.sha256()
                for row in conn.execute(query):
                    h.update(repr(tuple(row)).encode("utf-8"))
                    h.update(b"\\n")
                return h.hexdigest()

            before_batch_hash = digest(
                """SELECT batch_id,index_code,source_id,source_endpoint,source_symbol,
                   requested_start,requested_end,fetched_at,raw_row_count,
                   persisted_record_count,rejected_record_count,ingestion_status,
                   quality_status,note,error_type,error_message
            FROM index_quote_ingestion_batches ORDER BY batch_id"""
            )
            before_rejection_hash = digest(
                "SELECT * FROM index_quote_ingestion_rejections ORDER BY batch_id,source_row_index"
            )
            before_quote_hash = digest(
                "SELECT * FROM daily_index_quotes ORDER BY index_code,trade_date"
            )
            before_audit_hash = digest(
                "SELECT * FROM index_quote_ingestion_records "
                "ORDER BY batch_id,index_code,trade_date"
            )

            self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_index_quotes").fetchone()[0], 8319)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_records").fetchone()[0], 16638)

            initialize_index_quote_schema(conn)

            self.assertEqual(conn.execute("SELECT COUNT(*) FROM daily_index_quotes").fetchone()[0], 8319)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_records").fetchone()[0], 16638)
            self.assertEqual(
                digest("""SELECT batch_id,index_code,source_id,source_endpoint,source_symbol,
                       requested_start,requested_end,fetched_at,raw_row_count,
                       persisted_record_count,rejected_record_count,ingestion_status,
                       quality_status,note,error_type,error_message
                FROM index_quote_ingestion_batches ORDER BY batch_id"""),
                before_batch_hash,
            )
            self.assertEqual(
                digest("SELECT * FROM index_quote_ingestion_rejections ORDER BY batch_id,source_row_index"),
                before_rejection_hash,
            )
            self.assertEqual(
                digest("SELECT * FROM daily_index_quotes ORDER BY index_code,trade_date"),
                before_quote_hash,
            )
            self.assertEqual(
                digest("SELECT * FROM index_quote_ingestion_records "
                       "ORDER BY batch_id,index_code,trade_date"),
                before_audit_hash,
            )
            self.assertEqual(
                conn.execute("SELECT index_code,calendar_code FROM index_master ORDER BY index_code").fetchall(),
                [("000300", "SSE"), ("000688", "SSE"), ("000922", "SSE"),
                 ("399006", "SSE"), ("HSTECH", "HKEX")],
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_batches "
                             "WHERE calendar_version IS NULL").fetchone()[0],
                10,
            )
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM index_quote_batch_reviews").fetchone()[0], 0)
            preserved_objects = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE name IN "
                    "('idx_legacy_batch_source_symbol','trg_legacy_batch_insert_guard')"
                )
            }
            self.assertEqual(
                preserved_objects,
                {"idx_legacy_batch_source_symbol", "trg_legacy_batch_insert_guard"},
            )
            conn.execute(
                """INSERT INTO index_quote_ingestion_batches
                   (batch_id,index_code,source_id,source_endpoint,source_symbol,
                    requested_start,requested_end,fetched_at,raw_row_count,
                    persisted_record_count,rejected_record_count,ingestion_status,note)
                   VALUES ('new-default-batch','000300','akshare.index_zh_daily_tx',
                           'test','sh000300','20261223','20261223','t3',0,0,0,
                           'SUCCESS','default state test')"""
            )
            self.assertEqual(
                conn.execute(
                    "SELECT quality_status FROM index_quote_ingestion_batches "
                    "WHERE batch_id='new-default-batch'"
                ).fetchone()[0],
                "PENDING_REVIEW",
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_batches WHERE quality_status='PENDING_CALENDAR'").fetchone()[0],
                10,
            )
            batch_default = conn.execute(
                "SELECT dflt_value FROM pragma_table_info('index_quote_ingestion_batches') "
                "WHERE name='quality_status'"
            ).fetchone()[0]
            self.assertEqual(batch_default, "'PENDING_REVIEW'")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
