from __future__ import annotations

import hashlib
import sqlite3
import unittest

from src.DT1.DT1_3_quote_audit import QuoteIngestionRecord, save_quote_ingestion_batch
from src.DT3.DT3_1_indicators.dt3_1_3_repository import IndicatorRun
from src.DT3.DT3_1_indicators.dt3_1_7_runner import FormalTechnicalConfig, MACDConfig
from src.DT3.DT3_1_indicators.dt3_1_12_verified_runner import calculate_etf_technical_batch_from_db


class VerifiedRunnerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            """CREATE TABLE daily_quotes (
                code TEXT NOT NULL, trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                volume REAL, amount REAL, PRIMARY KEY(code,trade_date)
            )"""
        )
        self.config = FormalTechnicalConfig(
            return_periods=(), ma_periods=(),
            macd=MACDConfig(2, 5, 2, 2.0, 6),
            volatility_period=2, annualization_factor=252.0, volatility_ddof=0,
            drawdown_period=2, average_amount_period=2, amount_currency="CNY",
        )

    def tearDown(self) -> None:
        self.conn.close()

    def _save_quote(
        self, close: float = 1.004, volume: float = 1000.0, amount: float = 10000.0
    ) -> str:
        batch_id, _ = save_quote_ingestion_batch(
            self.conn,
            [QuoteIngestionRecord(
                "510720", "2026-12-14", close, close + .002, close - .001,
                close, volume, amount,
            )],
            "20261214", "20261214",
        )
        return batch_id

    def _run(self) -> IndicatorRun:
        return IndicatorRun(
            "run-db-gate", "batch-db-gate", "510720", "ETF", "2026-12-14",
            {"test": True}, {"source": "database-gate"},
        )

    def test_valid_quote_passes_provenance_but_blocks_until_adjusted(self) -> None:
        self._save_quote()
        with self.assertRaisesRegex(
            NotImplementedError, "verified cash-dividend and share-change adjustments"
        ):
            calculate_etf_technical_batch_from_db(
                self.conn, self._run(), self.config,
            )

    def test_invalid_zero_turnover_quote_is_blocked(self) -> None:
        self._save_quote(volume=0.0, amount=0.0)
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_conflicting_duplicate_audit_copy_blocks_date(self) -> None:
        self._save_quote(1.004)
        self._save_quote(1.014)
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_non_object_audit_payload_blocks_quote(self) -> None:
        batch_id = self._save_quote()
        row_json = "[]"
        ref = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        self.conn.execute(
            """UPDATE quote_ingestion_records
               SET source_row_json=?, source_record_ref=? WHERE batch_id=?""",
            (row_json, ref, batch_id),
        )
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_audit_outside_batch_date_range_blocks_quote(self) -> None:
        batch_id = self._save_quote()
        self.conn.execute(
            "UPDATE quote_ingestion_batches SET requested_start='20261215' WHERE batch_id=?",
            (batch_id,),
        )
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_batch_persisted_count_mismatch_blocks_quote(self) -> None:
        batch_id = self._save_quote()
        self.conn.execute(
            "UPDATE quote_ingestion_batches SET persisted_record_count=2 WHERE batch_id=?",
            (batch_id,),
        )
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_wrong_source_identity_blocks_quote(self) -> None:
        batch_id = self._save_quote()
        self.conn.execute(
            "UPDATE quote_ingestion_batches SET source_id='other.provider' WHERE batch_id=?",
            (batch_id,),
        )
        with self.assertRaisesRegex(ValueError, "no valid ETF trading sessions"):
            calculate_etf_technical_batch_from_db(self.conn, self._run(), self.config)

    def test_as_of_date_must_equal_latest_stored_quote_date(self) -> None:
        self._save_quote()
        run = IndicatorRun(
            "run-db-gate", "batch-db-gate", "510720", "ETF", "2026-12-15",
            {"test": True}, {"source": "database-gate"},
        )
        with self.assertRaisesRegex(ValueError, "latest loaded daily quote date"):
            calculate_etf_technical_batch_from_db(self.conn, run, self.config)


if __name__ == "__main__":
    unittest.main()
