from __future__ import annotations

import sqlite3
import unittest
from datetime import date

from src.DT3.DT3_1_indicators.dt3_1_2_quality import BarQuality
from src.DT3.DT3_1_indicators.dt3_1_4_quality_repository import (
    InputQualityRecord, initialize_quality_schema, save_input_quality_batch,
)


class QualityRepositoryTests(unittest.TestCase):
    def test_quality_decisions_are_append_only_and_auditable(self) -> None:
        conn = sqlite3.connect(":memory:")
        initialize_quality_schema(conn)
        rows = [
            InputQualityRecord("510720", date(2026, 12, 14), "ETF",
                               BarQuality(date(2026, 12, 14), True, None),
                               "quote:20261214", "SSE-calendar-v1"),
            InputQualityRecord("510720", date(2026, 12, 15), "ETF",
                               BarQuality(date(2026, 12, 15), False, "ZERO_TRADE_AMOUNT"),
                               "quote:20261215", "SSE-calendar-v1"),
        ]
        self.assertEqual(save_input_quality_batch(conn, "batch-1", rows), 2)
        stored = conn.execute(
            "SELECT is_valid,invalid_reason FROM indicator_input_quality ORDER BY trade_date"
        ).fetchall()
        self.assertEqual(stored, [(1, None), (0, "ZERO_TRADE_AMOUNT")])
        with self.assertRaises(sqlite3.IntegrityError):
            save_input_quality_batch(conn, "batch-1", rows)
        conn.close()


if __name__ == "__main__":
    unittest.main()
