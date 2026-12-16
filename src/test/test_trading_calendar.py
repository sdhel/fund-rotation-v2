"""Tests for versioned official SSE/SZSE trading-calendar validation."""
from __future__ import annotations

import sqlite3
import unittest

from src.DT1.DT1_3_quote_audit import QuoteIngestionRecord, save_quote_ingestion_batch
from src.DT2.DT2_2_trading_calendar.calendar import (
    import_official_calendar,
    initialize_trading_calendar_schema,
    validate_and_update_quote_audit,
    validate_quote_calendar,
    verify_calendar_version,
)


class TradingCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            """CREATE TABLE etf_master (
                code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT,
                exchange TEXT
            )"""
        )
        self.conn.execute(
            """CREATE TABLE daily_quotes (
                code TEXT NOT NULL, trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                volume REAL, amount REAL,
                PRIMARY KEY (code, trade_date)
            )"""
        )
        self.conn.execute(
            "INSERT INTO etf_master(code,category,status,exchange) VALUES(?,?,?,?)",
            ("510720", "fixed_income", "watch", "SSE"),
        )
        initialize_trading_calendar_schema(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def _days(self) -> list[tuple[str, bool]]:
        return [
            ("2026-12-11", True),
            ("2026-12-12", False),
            ("2026-12-13", False),
            ("2026-12-14", True),
        ]

    def _import(self, version: str = "SSE-2026-v1", digest: str = "a" * 64) -> str:
        return import_official_calendar(
            self.conn,
            exchange="SSE",
            version_name=version,
            valid_from="2026-12-11",
            valid_to="2026-12-14",
            source_url="https://www.sse.com.cn/services/tradingservice/tradingcalendar/",
            source_document_name="SSE_2026_notice.pdf",
            source_document_sha256=digest,
            days=self._days(),
            verified_by="test-reviewer",
            verification_note="Compared each date with the official exchange notice.",
        )

    def test_unknown_calendar_keeps_quote_pending(self) -> None:
        result = validate_quote_calendar(self.conn, "510720", "2026-12-14")
        self.assertEqual(result.status, "PENDING_CALENDAR")
        self.assertEqual(result.reason, "OFFICIAL_CALENDAR_NOT_AVAILABLE")

    def test_rejects_non_official_source_domain(self) -> None:
        with self.assertRaises(ValueError):
            import_official_calendar(
                self.conn,
                exchange="SSE",
                version_name="bad-source",
                valid_from="2026-12-11",
                valid_to="2026-12-14",
                source_url="https://example.com/calendar",
                source_document_name="notice.pdf",
                source_document_sha256="b" * 64,
                days=self._days(),
                verified_by="reviewer",
                verification_note="reviewed",
            )

    def test_requires_every_calendar_date_in_coverage(self) -> None:
        with self.assertRaisesRegex(ValueError, "expected 4, got 2"):
            import_official_calendar(
                self.conn,
                exchange="SSE",
                version_name="incomplete",
                valid_from="2026-12-11",
                valid_to="2026-12-14",
                source_url="https://www.sse.com.cn/",
                source_document_name="notice.pdf",
                source_document_sha256="c" * 64,
                days=[("2026-12-11", True), ("2026-12-14", True)],
                verified_by="reviewer",
                verification_note="reviewed",
            )

    def test_trading_day_updates_all_audit_rows_and_batch(self) -> None:
        quote = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.004, 1000.0, 10000.0
        )
        batch_id, _ = save_quote_ingestion_batch(
            self.conn, [quote], "20261214", "20261214"
        )
        self._import()
        result = validate_and_update_quote_audit(self.conn, "510720", "2026-12-14")
        self.assertEqual(result.status, "VALID")
        audit = self.conn.execute(
            """SELECT indicator_quality_status,indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("VALID", None))
        batch = self.conn.execute(
            """SELECT calendar_version,quality_status
               FROM quote_ingestion_batches WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(batch, ("SSE-2026-v1", "CALENDAR_VERIFIED"))

    def test_calendar_validation_does_not_overwrite_invalid_ohlcv_quality(self) -> None:
        quote = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.004, 0.0, 0.0
        )
        batch_id, _ = save_quote_ingestion_batch(
            self.conn, [quote], "20261214", "20261214"
        )
        self._import()
        result = validate_and_update_quote_audit(self.conn, "510720", "2026-12-14")
        self.assertEqual(result.status, "VALID")
        audit = self.conn.execute(
            """SELECT indicator_quality_status,indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(audit, ("INVALID", "ZERO_TRADE_VOLUME"))
        batch = self.conn.execute(
            """SELECT quality_status FROM quote_ingestion_batches
               WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(batch, ("PENDING_CALENDAR",))

    def test_non_trading_date_is_invalid(self) -> None:
        self._import()
        result = validate_quote_calendar(self.conn, "510720", "2026-12-13")
        self.assertEqual(result.status, "INVALID")
        self.assertEqual(result.reason, "DATE_NOT_EXCHANGE_TRADING_DAY")

    def test_new_verified_overlapping_version_supersedes_old(self) -> None:
        self._import()
        self._import("SSE-2026-v2", "d" * 64)
        statuses = self.conn.execute(
            "SELECT version_name,status FROM exchange_calendar_versions ORDER BY version_name"
        ).fetchall()
        self.assertEqual(statuses, [
            ("SSE-2026-v1", "SUPERSEDED"),
            ("SSE-2026-v2", "VERIFIED"),
        ])
        result = validate_quote_calendar(self.conn, "510720", "2026-12-14")
        self.assertEqual(result.version_name, "SSE-2026-v2")


    def test_partial_verified_replacement_is_rejected_without_superseding_old(self) -> None:
        self._import()
        with self.assertRaisesRegex(ValueError, "must fully cover"):
            import_official_calendar(
                self.conn,
                exchange="SSE",
                version_name="SSE-2026-partial",
                valid_from="2026-12-12",
                valid_to="2026-12-14",
                source_url="https://www.sse.com.cn/",
                source_document_name="SSE_partial.pdf",
                source_document_sha256="e" * 64,
                days=[
                    ("2026-12-12", False),
                    ("2026-12-13", False),
                    ("2026-12-14", True),
                ],
                verified_by="reviewer",
                verification_note="Reviewed merged notice.",
            )
        old = self.conn.execute(
            "SELECT status FROM exchange_calendar_versions WHERE version_name='SSE-2026-v1'"
        ).fetchone()
        self.assertEqual(old, ("VERIFIED",))
        result = validate_quote_calendar(self.conn, "510720", "2026-12-11")
        self.assertEqual(result.status, "VALID")

    def test_superseding_version_invalidates_prior_quote_decisions(self) -> None:
        quote = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.004, 1000.0, 10000.0
        )
        batch_id, _ = save_quote_ingestion_batch(
            self.conn, [quote], "20261214", "20261214"
        )
        self._import()
        validate_and_update_quote_audit(self.conn, "510720", "2026-12-14")
        self._import("SSE-2026-v2", "d" * 64)
        current = self.conn.execute(
            """SELECT indicator_quality_status,indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchone()
        self.assertEqual(current, ("PENDING_CALENDAR", "CALENDAR_VERSION_SUPERSEDED"))
        history = self.conn.execute(
            """SELECT action,previous_quality_status,previous_batch_calendar_version
               FROM exchange_calendar_audit_history"""
        ).fetchone()
        self.assertEqual(history, ("SUPERSEDED", "VALID", "SSE-2026-v1"))
        batch = self.conn.execute(
            "SELECT quality_status FROM quote_ingestion_batches WHERE batch_id=?",
            (batch_id,),
        ).fetchone()
        self.assertEqual(batch, ("PENDING_CALENDAR",))


    def test_szse_etf_uses_the_single_sse_project_calendar(self) -> None:
        self.conn.execute(
            "INSERT INTO etf_master(code,category,status,exchange) VALUES(?,?,?,?)",
            ("159742", "technology", "confirmed_holding", "SZSE"),
        )
        # End the setup write transaction before the calendar importer starts
        # its own explicit transaction.
        self.conn.commit()
        self._import()
        result = validate_quote_calendar(self.conn, "159742", "2026-12-14")
        self.assertEqual(result.status, "VALID")
        self.assertEqual(result.exchange, "SSE")
        self.assertEqual(result.version_name, "SSE-2026-v1")


    def test_verify_pending_calendar_checks_coverage_and_does_not_update_quotes(self) -> None:
        quote = QuoteIngestionRecord(
            "510720", "2026-12-14", 1.002, 1.006, 1.001, 1.004, 1000.0, 10000.0
        )
        batch_id, _ = save_quote_ingestion_batch(
            self.conn, [quote], "20261214", "20261214"
        )
        self.conn.commit()
        version_id = import_official_calendar(
            self.conn,
            exchange="SSE",
            version_name="SSE-2026-pending",
            valid_from="2026-12-11",
            valid_to="2026-12-14",
            source_url="https://www.sse.com.cn/services/tradingservice/tradingcalendar/",
            source_document_name="SSE_2026_notice.pdf",
            source_document_sha256="a" * 64,
            days=self._days(),
        )
        verified_id = verify_calendar_version(
            self.conn,
            exchange="SSE",
            version_name="SSE-2026-pending",
            verified_by="test-reviewer",
            verification_note="Checked official notice and all 4 calendar dates.",
        )
        self.assertEqual(verified_id, version_id)
        status = self.conn.execute(
            "SELECT status,verified_by,verification_note FROM exchange_calendar_versions WHERE version_id=?",
            (version_id,),
        ).fetchone()
        self.assertEqual(status, (
            "VERIFIED", "test-reviewer", "Checked official notice and all 4 calendar dates."
        ))
        quote_status = self.conn.execute(
            "SELECT indicator_quality_status,indicator_quality_reason FROM quote_ingestion_records WHERE batch_id=?",
            (batch_id,),
        ).fetchone()
        self.assertEqual(quote_status, ("PENDING_CALENDAR", "EXCHANGE_CALENDAR_NOT_VERIFIED"))

    def test_verify_rejects_non_pending_calendar(self) -> None:
        self._import()
        with self.assertRaisesRegex(ValueError, "must be PENDING_REVIEW"):
            verify_calendar_version(
                self.conn, exchange="SSE", version_name="SSE-2026-v1",
                verified_by="reviewer", verification_note="reviewed",
            )

    def test_calendar_day_requires_boolean_value(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be bool"):
            import_official_calendar(
                self.conn,
                exchange="SSE",
                version_name="bad-bool",
                valid_from="2026-12-11",
                valid_to="2026-12-14",
                source_url="https://www.sse.com.cn/",
                source_document_name="notice.pdf",
                source_document_sha256="f" * 64,
                days=[
                    ("2026-12-11", 1),
                    ("2026-12-12", False),
                    ("2026-12-13", False),
                    ("2026-12-14", True),
                ],
            )


if __name__ == "__main__":
    unittest.main()
