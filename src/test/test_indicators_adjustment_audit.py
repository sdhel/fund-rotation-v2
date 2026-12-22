from __future__ import annotations

import sqlite3
import unittest

import src.DT3.DT3_1_indicators as indicators_api

from src.DT3.DT3_1_indicators.dt3_1_5_adjustment_repository import (
    AdjustmentAuditRecord, save_adjustment_event_batch,
)
from src.DT3.DT3_1_indicators.dt3_1_3_repository import initialize_indicator_schema


class AdjustmentAuditTests(unittest.TestCase):
    def test_legacy_writer_is_disabled_and_does_not_persist(self) -> None:
        conn = sqlite3.connect(":memory:")
        initialize_indicator_schema(conn)
        row = AdjustmentAuditRecord(
            "SHARE_CHANGE", "2026-11-01", "share-legacy", 2.0, .5,
            "2026-10-15", "fund-notice:legacy",
        )
        with self.assertRaisesRegex(RuntimeError, "legacy adjustment-event writes are disabled"):
            save_adjustment_event_batch(conn, "510720", "batch-legacy", [row])
        count = conn.execute("SELECT COUNT(*) FROM indicator_adjustment_events").fetchone()[0]
        self.assertEqual(count, 0)
        conn.close()

    def test_legacy_writer_is_not_exported_from_indicators_package(self) -> None:
        self.assertFalse(hasattr(indicators_api, "save_adjustment_event_batch"))
        self.assertFalse(hasattr(indicators_api, "AdjustmentAuditRecord"))

    def test_empty_legacy_batch_is_also_disabled(self) -> None:
        conn = sqlite3.connect(":memory:")
        initialize_indicator_schema(conn)
        with self.assertRaisesRegex(RuntimeError, "legacy adjustment-event writes are disabled"):
            save_adjustment_event_batch(conn, "510720", "batch-empty", [])
        conn.close()


if __name__ == "__main__":
    unittest.main()
