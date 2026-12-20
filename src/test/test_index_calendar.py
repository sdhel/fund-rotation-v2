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
        host = "https://www.hkex.com.hk/Services/Trading/Securities/Overview/Trading-Hours" if exchange == "HKEX" else "https://www.sse.com.cn/"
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
