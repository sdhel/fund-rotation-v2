from __future__ import annotations

import sqlite3
import unittest

from src.DT3.DT3_1_indicators.adjustment_repository import (
    AdjustmentAuditRecord, save_adjustment_event_batch,
)
from src.DT3.DT3_1_indicators.repository import initialize_indicator_schema


class AdjustmentAuditTests(unittest.TestCase):
    def test_boolean_adjustment_values_are_rejected(self) -> None:
        conn = sqlite3.connect(":memory:")
        initialize_indicator_schema(conn)
        row = AdjustmentAuditRecord(
            "SHARE_CHANGE", "2026-11-01", "share-bool", True, .5,
            "2026-10-15", "fund-notice:bool",
        )
        with self.assertRaisesRegex(ValueError, "finite numeric values"):
            save_adjustment_event_batch(conn, "510720", "batch-bool", [row])
        count = conn.execute("SELECT COUNT(*) FROM indicator_adjustment_events").fetchone()[0]
        self.assertEqual(count, 0)
        conn.close()

    def test_cash_and_share_factors_are_stored_as_separate_event_types(self) -> None:
        conn = sqlite3.connect(":memory:")
        initialize_indicator_schema(conn)
        rows = [
            AdjustmentAuditRecord("CASH_DIVIDEND", "2026-12-15", "cash-1", .003,
                                 1.001 / 1.004, "2026-12-01", "fund-notice:1"),
            AdjustmentAuditRecord("SHARE_CHANGE", "2026-11-01", "share-1", 2.0,
                                 .5, "2026-10-15", "fund-notice:2"),
        ]
        self.assertEqual(save_adjustment_event_batch(conn, "510720", "batch-1", rows), 2)
        stored = conn.execute(
            "SELECT event_type, adjustment_factor FROM indicator_adjustment_events ORDER BY event_type"
        ).fetchall()
        self.assertEqual(stored[0][0], "CASH_DIVIDEND")
        self.assertEqual(stored[1][0], "SHARE_CHANGE")
        conn.close()


if __name__ == "__main__":
    unittest.main()
