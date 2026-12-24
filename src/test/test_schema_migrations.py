from __future__ import annotations

import sqlite3
import unittest

from src.DT0.schema_migrations import (
    initialize_schema_migrations,
    record_sse_hkex_schema_migration,
    record_index_quote_quality_schema_migration,
)


class SchemaMigrationLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self) -> None:
        self.conn.close()

    def test_records_migration_once_and_is_idempotent(self) -> None:
        record_sse_hkex_schema_migration(self.conn)
        record_sse_hkex_schema_migration(self.conn)
        rows = self.conn.execute(
            "SELECT migration_id,migration_name,checksum,verification_status "
            "FROM schema_migrations"
        ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "2026-12-20-sse-hkex-calendar-v1")
        self.assertEqual(rows[0][3], "APPLIED")

    def test_checksum_mismatch_fails_closed(self) -> None:
        initialize_schema_migrations(self.conn)
        self.conn.execute(
            """INSERT INTO schema_migrations
               VALUES ('2026-12-20-sse-hkex-calendar-v1','wrong-name','wrong-checksum',
                       '2026-12-20T00:00:00+00:00','APPLIED')"""
        )
        with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
            record_sse_hkex_schema_migration(self.conn)


class IndexQuoteQualityMigrationLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        from src.DT1.DT1_0.index_quote_audit import initialize_index_quote_schema
        initialize_index_quote_schema(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    def test_records_index_quality_migration_once(self) -> None:
        record_index_quote_quality_schema_migration(self.conn)
        record_index_quote_quality_schema_migration(self.conn)
        rows = self.conn.execute(
            "SELECT migration_id,migration_name,checksum,verification_status "
            "FROM schema_migrations WHERE migration_id LIKE '2026-12-24-index-quote-quality-%'"
        ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][3], "VERIFIED")
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM index_quote_batch_reviews").fetchone()[0],
            0,
        )

    def test_index_quality_migration_checksum_mismatch_fails_closed(self) -> None:
        record_index_quote_quality_schema_migration(self.conn)
        self.conn.execute(
            "UPDATE schema_migrations SET checksum='wrong' "
            "WHERE migration_id LIKE '2026-12-24-index-quote-quality-%'"
        )
        with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
            record_index_quote_quality_schema_migration(self.conn)


if __name__ == "__main__":
    unittest.main()
