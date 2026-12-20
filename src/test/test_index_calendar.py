"""Tests for CN/HK index quote calendar validation and audit synchronization."""
from __future__ import annotations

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
    validate_and_update_quote_audit,
    validate_quote_calendar,
)


class IndexCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("""
            CREATE TABLE etf_master (
                code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT, exchange TEXT
            )
        """)
        initialize_trading_calendar_schema(self.conn)
        initialize_index_quote_schema(self.conn)
        upsert_index_master(
            self.conn, index_code="HSTECH", index_name="恒生科技",
            market="HK", source_symbol="hkHSTECH", configured_start_date="20200101",
        )
        upsert_index_master(
            self.conn, index_code="000300", index_name="沪深300",
            market="CN", source_symbol="sh000300", configured_start_date="20200101",
        )
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def _days(self) -> list[tuple[str, bool]]:
        return [
            ("2026-12-11", True),
            ("2026-12-12", False),
            ("2026-12-13", False),
            ("2026-12-14", True),
        ]

    def _import(self, exchange: str, version: str) -> str:
        host = "https://www.hkex.com.hk/" if exchange == "HKEX" else "https://www.sse.com.cn/"
        return import_official_calendar(
            self.conn,
            exchange=exchange,
            version_name=version,
            valid_from="2026-12-11",
            valid_to="2026-12-14",
            source_url=host,
            source_document_name=f"{exchange}_index_calendar_2026.pdf",
            source_document_sha256=("a" if exchange == "HKEX" else "b") * 64,
            days=self._days(),
            verified_by="test-reviewer",
            verification_note="Test fixture; date coverage and official domain checked.",
        )

    def test_hk_index_maps_to_hkex_calendar(self) -> None:
        self._import("HKEX", "HKEX-2026-v1")
        result = validate_quote_calendar(self.conn, "HSTECH", "2026-12-14")
        self.assertEqual((result.status, result.exchange, result.version_name),
                         ("VALID", "HKEX", "HKEX-2026-v1"))

    def test_cn_index_maps_to_project_sse_calendar(self) -> None:
        self._import("SSE", "SSE-2026-v1")
        result = validate_quote_calendar(self.conn, "000300", "2026-12-14")
        self.assertEqual((result.status, result.exchange, result.version_name),
                         ("VALID", "SSE", "SSE-2026-v1"))

    def test_a_share_etf_uses_sse_even_when_listing_exchange_is_szse(self) -> None:
        self.conn.execute(
            "INSERT INTO etf_master(code,name,category,status,exchange) "
            "VALUES ('159999','测试ETF','technology','watch','SZSE')"
        )
        self.conn.commit()
        self._import("SSE", "SSE-2026-v1")
        result = validate_quote_calendar(self.conn, "159999", "2026-12-14")
        self.assertEqual((result.status, result.exchange, result.version_name),
                         ("VALID", "SSE", "SSE-2026-v1"))

    def test_hk_index_does_not_fall_back_to_sse(self) -> None:
        self._import("SSE", "SSE-2026-v1")
        result = validate_quote_calendar(self.conn, "HSTECH", "2026-12-14")
        self.assertEqual(result.status, "PENDING_CALENDAR")
        self.assertEqual(result.reason, "OFFICIAL_CALENDAR_NOT_AVAILABLE")
        self.assertEqual(result.exchange, "HKEX")

    def test_hk_calendar_validation_updates_all_duplicate_audits_and_main_quote(self) -> None:
        record = IndexQuoteRecord(
            "HSTECH", "2026-12-14", 5000.0, 5100.0, 4900.0, 5050.0, "{}"
        )
        first_batch, _ = save_index_quote_batch(
            self.conn, index_code="HSTECH", source_symbol="hkHSTECH",
            requested_start="20261214", requested_end="20261214",
            records=[record], raw_row_count=1,
        )
        second_batch, _ = save_index_quote_batch(
            self.conn, index_code="HSTECH", source_symbol="hkHSTECH",
            requested_start="20261214", requested_end="20261214",
            records=[record], raw_row_count=1,
        )
        self._import("HKEX", "HKEX-2026-v1")
        result = validate_and_update_quote_audit(self.conn, "HSTECH", "2026-12-14")
        self.assertEqual(result.status, "VALID")
        statuses = self.conn.execute(
            """SELECT quality_status FROM index_quote_ingestion_records
               WHERE index_code='HSTECH' AND trade_date='2026-12-14'
               ORDER BY batch_id"""
        ).fetchall()
        self.assertEqual(statuses, [("VALID",), ("VALID",)])
        main = self.conn.execute(
            """SELECT quality_status,quality_reason FROM daily_index_quotes
               WHERE index_code='HSTECH' AND trade_date='2026-12-14'"""
        ).fetchone()
        self.assertEqual(main, ("VALID", None))
        batches = self.conn.execute(
            """SELECT calendar_version,quality_status FROM index_quote_ingestion_batches
               WHERE batch_id IN (?,?) ORDER BY batch_id""", (first_batch, second_batch)
        ).fetchall()
        self.assertEqual(batches, [("HKEX-2026-v1", "CALENDAR_VERIFIED")] * 2)


    def test_legacy_calendar_schema_migrates_and_preserves_existing_sse_rows(self) -> None:
        legacy = sqlite3.connect(":memory:")
        legacy.execute("""
            CREATE TABLE etf_master (
                code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT
            )
        """)
        legacy.execute("""
            CREATE TABLE exchange_calendar_versions (
                version_id TEXT PRIMARY KEY,
                exchange TEXT NOT NULL CHECK(exchange IN ('SSE','SZSE')),
                version_name TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT NOT NULL,
                source_url TEXT NOT NULL, source_document_name TEXT NOT NULL,
                source_document_sha256 TEXT NOT NULL, imported_at TEXT NOT NULL,
                verified_by TEXT, verification_note TEXT,
                status TEXT NOT NULL CHECK(status IN ('PENDING_REVIEW','VERIFIED','SUPERSEDED','REVOKED')),
                UNIQUE(exchange,version_name), CHECK(valid_from<=valid_to)
            )
        """)
        legacy.execute("""
            CREATE TABLE exchange_calendar_days (
                version_id TEXT NOT NULL REFERENCES exchange_calendar_versions(version_id),
                exchange TEXT NOT NULL CHECK(exchange IN ('SSE','SZSE')),
                calendar_date TEXT NOT NULL,
                is_trading_day INTEGER NOT NULL CHECK(is_trading_day IN (0,1)),
                PRIMARY KEY(version_id,calendar_date)
            )
        """)
        legacy.execute("""
            INSERT INTO exchange_calendar_versions
            (version_id,exchange,version_name,valid_from,valid_to,source_url,
             source_document_name,source_document_sha256,imported_at,status)
            VALUES ('old-sse','SSE','SSE-old','2026-12-14','2026-12-14',
                    'https://www.sse.com.cn/','old.pdf',?, '2026-12-01T00:00:00Z','VERIFIED')
        """, ("d" * 64,))
        legacy.execute("""
            INSERT INTO exchange_calendar_days
            VALUES ('old-sse','SSE','2026-12-14',1)
        """)
        legacy.commit()

        initialize_trading_calendar_schema(legacy)
        preserved = legacy.execute("""
            SELECT v.version_name,d.calendar_date,d.is_trading_day
            FROM exchange_calendar_versions v
            JOIN exchange_calendar_days d ON d.version_id=v.version_id
        """).fetchall()
        self.assertEqual(preserved, [("SSE-old", "2026-12-14", 1)])
        legacy.execute("""
            INSERT INTO exchange_calendar_versions
            (version_id,exchange,version_name,valid_from,valid_to,source_url,
             source_document_name,source_document_sha256,imported_at,status)
            VALUES ('new-hk','HKEX','HKEX-test','2026-12-14','2026-12-14',
                    'https://www.hkex.com.hk/','hk.pdf',?, '2026-12-01T00:00:00Z','PENDING_REVIEW')
        """, ("e" * 64,))
        legacy.execute("INSERT INTO exchange_calendar_days VALUES ('new-hk','HKEX','2026-12-14',1)")
        self.assertEqual(legacy.execute(
            "SELECT COUNT(*) FROM exchange_calendar_days WHERE exchange='HKEX'"
        ).fetchone()[0], 1)
        legacy.close()

    def test_superseding_hkex_calendar_rechecks_prior_non_data_day(self) -> None:
        record = IndexQuoteRecord(
            "HSTECH", "2026-12-14", 5000.0, 5100.0, 4900.0, 5050.0, "{}"
        )
        batch_id, _ = save_index_quote_batch(
            self.conn, index_code="HSTECH", source_symbol="hkHSTECH",
            requested_start="20261214", requested_end="20261214",
            records=[record], raw_row_count=1,
        )
        first_days = self._days()
        first_days[-1] = ("2026-12-14", False)
        import_official_calendar(
            self.conn, exchange="HKEX", version_name="HKEX-2026-v1",
            valid_from="2026-12-11", valid_to="2026-12-14",
            source_url="https://www.hkex.com.hk/",
            source_document_name="HKEX-v1.pdf", source_document_sha256="f" * 64,
            days=first_days, verified_by="reviewer", verification_note="v1 reviewed",
        )
        first = validate_and_update_quote_audit(self.conn, "HSTECH", "2026-12-14")
        self.assertEqual(first.status, "INVALID")

        self._import("HKEX", "HKEX-2026-v2")
        reset = self.conn.execute(
            """SELECT quality_status,quality_reason FROM index_quote_ingestion_records
               WHERE batch_id=?""", (batch_id,)
        ).fetchone()
        self.assertEqual(reset, ("PENDING_CALENDAR", "CALENDAR_VERSION_SUPERSEDED"))
        main_reset = self.conn.execute(
            """SELECT quality_status FROM daily_index_quotes
               WHERE index_code='HSTECH' AND trade_date='2026-12-14'"""
        ).fetchone()
        self.assertEqual(main_reset, ("PENDING_CALENDAR",))

        second = validate_and_update_quote_audit(self.conn, "HSTECH", "2026-12-14")
        self.assertEqual(second.status, "VALID")
        final = self.conn.execute(
            """SELECT quality_status,quality_reason FROM index_quote_ingestion_records
               WHERE batch_id=?""", (batch_id,)
        ).fetchone()
        self.assertEqual(final, ("VALID", None))

    def test_legacy_szse_calendar_data_stops_migration_without_deletion(self) -> None:
        legacy = sqlite3.connect(":memory:")
        legacy.execute("""
            CREATE TABLE etf_master (
                code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT
            )
        """)
        legacy.execute("""
            CREATE TABLE exchange_calendar_versions (
                version_id TEXT PRIMARY KEY,
                exchange TEXT NOT NULL CHECK(exchange IN ('SSE','SZSE')),
                version_name TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT NOT NULL,
                source_url TEXT NOT NULL, source_document_name TEXT NOT NULL,
                source_document_sha256 TEXT NOT NULL, imported_at TEXT NOT NULL,
                verified_by TEXT, verification_note TEXT,
                status TEXT NOT NULL CHECK(status IN ('PENDING_REVIEW','VERIFIED','SUPERSEDED','REVOKED')),
                UNIQUE(exchange,version_name), CHECK(valid_from<=valid_to)
            )
        """)
        legacy.execute("""
            CREATE TABLE exchange_calendar_days (
                version_id TEXT NOT NULL REFERENCES exchange_calendar_versions(version_id),
                exchange TEXT NOT NULL CHECK(exchange IN ('SSE','SZSE')),
                calendar_date TEXT NOT NULL,
                is_trading_day INTEGER NOT NULL CHECK(is_trading_day IN (0,1)),
                PRIMARY KEY(version_id,calendar_date)
            )
        """)
        legacy.execute("""
            INSERT INTO exchange_calendar_versions
            (version_id,exchange,version_name,valid_from,valid_to,source_url,
             source_document_name,source_document_sha256,imported_at,status)
            VALUES ('old-szse','SZSE','SZSE-old','2026-12-14','2026-12-14',
                    'https://www.szse.cn/','old.pdf',?, '2026-12-01T00:00:00Z','VERIFIED')
        """, ("d" * 64,))
        legacy.execute("""
            INSERT INTO exchange_calendar_days
            VALUES ('old-szse','SZSE','2026-12-14',1)
        """)
        legacy.commit()

        with self.assertRaisesRegex(RuntimeError, "SZSE calendar data exists"):
            initialize_trading_calendar_schema(legacy)

        self.assertEqual(
            legacy.execute("SELECT COUNT(*) FROM exchange_calendar_versions").fetchone()[0], 1
        )
        self.assertEqual(
            legacy.execute("SELECT COUNT(*) FROM exchange_calendar_days").fetchone()[0], 1
        )
        self.assertEqual(
            legacy.execute("SELECT exchange FROM exchange_calendar_versions").fetchone()[0],
            "SZSE",
        )
        legacy.close()

    def test_hkex_import_rejects_non_hkex_domain(self) -> None:
        with self.assertRaises(ValueError):
            import_official_calendar(
                self.conn, exchange="HKEX", version_name="bad-hkex",
                valid_from="2026-12-11", valid_to="2026-12-14",
                source_url="https://example.com/calendar",
                source_document_name="notice.pdf", source_document_sha256="c" * 64,
                days=self._days(), verified_by="reviewer", verification_note="checked",
            )


if __name__ == "__main__":
    unittest.main()
