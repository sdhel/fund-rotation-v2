"""Tests for multi-document official calendar provenance."""
from __future__ import annotations

import sqlite3
import unittest

from src.DT2.DT2_2_trading_calendar.calendar import (
    import_official_calendar,
    initialize_trading_calendar_schema,
    verify_calendar_version,
)


class CalendarSourceDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("""
            CREATE TABLE etf_master (
                code TEXT PRIMARY KEY, name TEXT, category TEXT, status TEXT, exchange TEXT
            )
        """)
        initialize_trading_calendar_schema(self.conn)
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def _import(self, source_documents=None) -> str:
        return import_official_calendar(
            self.conn,
            exchange="HKEX",
            version_name="HKEX-HSTECH-2026-v1",
            valid_from="2026-12-11",
            valid_to="2026-12-14",
            source_url="https://www.hkex.com.hk/calendar.pdf",
            source_document_name="HKEX-2026-calendar.pdf",
            source_document_sha256="a" * 64,
            days=[
                ("2026-12-11", True),
                ("2026-12-12", False),
                ("2026-12-13", False),
                ("2026-12-14", True),
            ],
            source_documents=source_documents,
        )

    def test_primary_and_supporting_sources_are_recorded_with_individual_hashes(self) -> None:
        version_id = self._import([{
            "document_type": "INDEX_FEED_ARRANGEMENT",
            "document_year": 2026,
            "source_url": "https://www.hkex.com.hk/index-feed-2026.pdf",
            "source_document_name": "Index-Feed-2026.pdf",
            "source_document_sha256": "b" * 64,
            "notes": "Check the HSI Indices & sub-indices channel specifically.",
        }, {
            "document_type": "SUPPLEMENTAL_NOTICE",
            "document_year": 2026,
            "source_url": "https://www.hkex.com.hk/supplement-2026.pdf",
            "source_document_name": "Supplement-2026.pdf",
            "source_document_sha256": "c" * 64,
        }])
        rows = self.conn.execute("""
            SELECT document_type,document_year,source_document_name,
                   source_document_sha256,notes
            FROM exchange_calendar_source_documents
            WHERE version_id=? ORDER BY document_type
        """, (version_id,)).fetchall()
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            {row[0] for row in rows},
            {"PRIMARY_CALENDAR_SOURCE", "INDEX_FEED_ARRANGEMENT", "SUPPLEMENTAL_NOTICE"},
        )
        feed = next(row for row in rows if row[0] == "INDEX_FEED_ARRANGEMENT")
        self.assertEqual(feed[1:4], (2026, "Index-Feed-2026.pdf", "b" * 64))
        self.assertIn("HSI Indices", feed[4])
        self.assertEqual(
            self.conn.execute("PRAGMA foreign_key_check").fetchall(), []
        )

    def test_verify_requires_and_checks_all_registered_source_documents(self) -> None:
        self._import([{
            "document_type": "INDEX_FEED_ARRANGEMENT",
            "document_year": 2026,
            "source_url": "https://www.hkex.com.hk/index-feed.pdf",
            "source_document_name": "Index-Feed.pdf",
            "source_document_sha256": "b" * 64,
        }])
        version_id = self.conn.execute(
            "SELECT version_id FROM exchange_calendar_versions WHERE version_name=?",
            ("HKEX-HSTECH-2026-v1",),
        ).fetchone()[0]
        verify_calendar_version(
            self.conn, exchange="HKEX", version_name="HKEX-HSTECH-2026-v1",
            verified_by="reviewer", verification_note="Checked each official source file.",
        )
        status = self.conn.execute(
            "SELECT status FROM exchange_calendar_versions WHERE version_id=?",
            (version_id,),
        ).fetchone()[0]
        self.assertEqual(status, "VERIFIED")

    def test_supporting_source_rejects_non_official_domain(self) -> None:
        with self.assertRaisesRegex(ValueError, "official HKEX domain"):
            self._import([{
                "document_type": "ANNUAL_CALENDAR",
                "document_year": 2026,
                "source_url": "https://example.com/calendar.pdf",
                "source_document_name": "calendar.pdf",
                "source_document_sha256": "b" * 64,
            }])
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM exchange_calendar_versions").fetchone()[0],
            0,
        )

    def test_supporting_source_rejects_unknown_document_type(self) -> None:
        with self.assertRaisesRegex(ValueError, "unsupported source document type"):
            self._import([{
                "document_type": "UNREVIEWED_GUESS",
                "document_year": 2026,
                "source_url": "https://www.hkex.com.hk/calendar.pdf",
                "source_document_name": "calendar.pdf",
                "source_document_sha256": "b" * 64,
            }])

    def test_duplicate_source_hash_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate source document SHA-256"):
            self._import([{
                "document_type": "SUPPLEMENTAL_NOTICE",
                "document_year": 2026,
                "source_url": "https://www.hkex.com.hk/another.pdf",
                "source_document_name": "duplicate.pdf",
                "source_document_sha256": "a" * 64,
            }])

    def test_legacy_calendar_primary_source_is_backfilled(self) -> None:
        self.conn.execute("""
            INSERT INTO exchange_calendar_versions
            (version_id,exchange,version_name,valid_from,valid_to,source_url,
             source_document_name,source_document_sha256,imported_at,status)
            VALUES ('legacy','SSE','SSE-legacy','2020-01-01','2020-01-01',
                    'https://www.sse.com.cn/legacy.pdf','legacy.pdf',?,
                    '2026-01-01T00:00:00Z','PENDING_REVIEW')
        """, ("d" * 64,))
        self.conn.commit()
        initialize_trading_calendar_schema(self.conn)
        self.conn.commit()
        row = self.conn.execute("""
            SELECT document_type,source_document_name,source_document_sha256
            FROM exchange_calendar_source_documents WHERE version_id='legacy'
        """).fetchone()
        self.assertEqual(row, ("PRIMARY_CALENDAR_SOURCE", "legacy.pdf", "d" * 64))


if __name__ == "__main__":
    unittest.main()
