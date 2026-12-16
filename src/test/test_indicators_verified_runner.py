from __future__ import annotations

import sqlite3
import unittest

from src.DT3.DT3_1_indicators.repository import IndicatorRun
from src.DT3.DT3_1_indicators.runner import FormalTechnicalConfig, MACDConfig
from src.DT3.DT3_1_indicators.verified_runner import calculate_etf_technical_batch_from_db
from src.DT1.DT1_3_quote_audit import QuoteIngestionRecord, save_quote_ingestion_batch
from src.DT2.DT2_2_trading_calendar.calendar import (
    import_official_calendar, initialize_trading_calendar_schema,
    revoke_calendar_version, validate_and_update_quote_audit,
)


class VerifiedRunnerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            """CREATE TABLE etf_master (
                code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT, exchange TEXT
            )"""
        )
        self.conn.execute(
            """CREATE TABLE daily_quotes (
                code TEXT NOT NULL, trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                volume REAL, amount REAL, PRIMARY KEY(code,trade_date)
            )"""
        )
        self.conn.execute(
            "INSERT INTO etf_master VALUES('510720','test','fixed_income','watch','SSE')"
        )
        initialize_trading_calendar_schema(self.conn)
        self.config = FormalTechnicalConfig(
            return_periods=(), ma_periods=(),
            macd=MACDConfig(2, 5, 2, 2.0, 6),
            volatility_period=2, annualization_factor=252.0, volatility_ddof=0,
            drawdown_period=2, average_amount_period=2, amount_currency="CNY",
        )

    def tearDown(self) -> None:
        self.conn.close()

    def _import_calendar(self) -> str:
        return import_official_calendar(
            self.conn, exchange="SSE", version_name="SSE-test-v1",
            valid_from="2026-12-14", valid_to="2026-12-14",
            source_url="https://www.sse.com.cn/services/tradingservice/tradingcalendar/",
            source_document_name="official-test.pdf",
            source_document_sha256="a" * 64,
            days=[("2026-12-14", True)],
            verified_by="test-reviewer", verification_note="Test fixture review",
        )

    def _save_quote(self, close: float = 1.004) -> str:
        batch_id, _ = save_quote_ingestion_batch(
            self.conn,
            [QuoteIngestionRecord(
                "510720", "2026-12-14", close, close + .002, close - .001,
                close, 1000.0, 10000.0,
            )],
            "20261214", "20261214",
        )
        return batch_id

    def _run(self) -> IndicatorRun:
        return IndicatorRun(
            "run-db-gate", "batch-db-gate", "510720", "ETF", "2026-12-14",
            {"test": True}, {"source": "database-gate"},
        )

    def test_non_trading_calendar_date_is_not_an_exchange_session(self) -> None:
        from src.DT2.DT2_2_trading_calendar.calendar import CalendarValidation
        from src.DT3.DT3_1_indicators.verified_runner import _is_exchange_session

        self.assertFalse(_is_exchange_session(CalendarValidation(
            "INVALID", "DATE_NOT_EXCHANGE_TRADING_DAY", "SSE", "SSE-test-v1"
        )))

    def test_pending_calendar_date_is_not_an_exchange_session(self) -> None:
        from src.DT2.DT2_2_trading_calendar.calendar import CalendarValidation
        from src.DT3.DT3_1_indicators.verified_runner import _is_exchange_session

        for reason in ("OFFICIAL_CALENDAR_NOT_AVAILABLE", "CALENDAR_DATE_MISSING"):
            with self.subTest(reason=reason):
                self.assertFalse(_is_exchange_session(CalendarValidation(
                    "PENDING_CALENDAR", reason, "SSE", None
                )))

    def test_verified_calendar_date_is_an_exchange_session(self) -> None:
        from src.DT2.DT2_2_trading_calendar.calendar import CalendarValidation
        from src.DT3.DT3_1_indicators.verified_runner import _is_exchange_session

        self.assertTrue(_is_exchange_session(CalendarValidation(
            "VALID", None, "SSE", "SSE-test-v1"
        )))

    def test_pending_database_quality_cannot_be_bypassed_by_caller_flags(self) -> None:
        self._save_quote()
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_valid_database_quote_is_accepted(self) -> None:
        batch_id = self._save_quote()
        self._import_calendar()
        result = validate_and_update_quote_audit(self.conn, "510720", "2026-12-14")
        self.assertEqual(result.status, "VALID")
        observations = calculate_etf_technical_batch_from_db(
            self.conn, self._run(), self.config,
        )
        self.assertTrue(observations)
        self.assertTrue(all(x.source_ref.startswith("sha256:") for x in observations))
        self.assertEqual(
            self.conn.execute(
                "SELECT quality_status FROM quote_ingestion_batches WHERE batch_id=?",
                (batch_id,),
            ).fetchone()[0],
            "CALENDAR_VERIFIED",
        )

    def test_conflicting_duplicate_audit_copy_blocks_date(self) -> None:
        self._save_quote(1.004)
        self._save_quote(1.014)  # second pull conflicts with first audit copy
        self._import_calendar()
        validate_and_update_quote_audit(self.conn, "510720", "2026-12-14")
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_revocation_returns_quotes_to_pending_and_blocks_runner(self) -> None:
        self._save_quote()
        self._import_calendar()
        validate_and_update_quote_audit(self.conn, "510720", "2026-12-14")
        affected = revoke_calendar_version(
            self.conn, exchange="SSE", version_name="SSE-test-v1",
            revoked_by="test-admin", revocation_note="Test revocation",
        )
        self.assertEqual(affected, 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT indicator_quality_status,indicator_quality_reason FROM quote_ingestion_records"
            ).fetchone(),
            ("PENDING_CALENDAR", "CALENDAR_VERSION_REVOKED"),
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT status,revoked_by,revocation_note FROM exchange_calendar_versions"
            ).fetchone(),
            ("REVOKED", "test-admin", "Test revocation"),
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM exchange_calendar_audit_history WHERE action='REVOKED'"
            ).fetchone()[0],
            1,
        )
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)



if __name__ == "__main__":
    unittest.main()
