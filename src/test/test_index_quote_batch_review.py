from __future__ import annotations

import json
import sqlite3
import unittest

from src.DT1.DT1_0.index_quote_audit import (
    IndexQuoteRecord,
    IndexQuoteRejection,
    initialize_index_quote_schema,
    save_index_quote_batch,
    upsert_index_master,
)
from src.DT1.DT1_0.index_quote_batch_review import (
    apply_batch_report,
    build_batch_report,
    list_batches,
)


class IndexQuoteBatchReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        initialize_index_quote_schema(self.conn)
        upsert_index_master(
            self.conn,
            index_code="000300",
            index_name="沪深300",
            market="CN",
            source_symbol="sh000300",
            configured_start_date="20200101",
        )
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def record(self, trade_date: str = "2026-12-16", close: float = 101.0) -> IndexQuoteRecord:
        raw = json.dumps({
            "date": trade_date,
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": close,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return IndexQuoteRecord(
            "000300", trade_date, 100.0, 102.0, 99.0, close, raw,
        )

    def save(self, *, close: float = 101.0, rejected: bool = False) -> str:
        rejections = (
            [IndexQuoteRejection(1, '{"date":"2026-12-17"}', "TEST_REJECT")]
            if rejected else []
        )
        batch_id, _ = save_index_quote_batch(
            self.conn,
            index_code="000300",
            source_symbol="sh000300",
            requested_start="20261216",
            requested_end="20261217" if rejected else "20261216",
            records=[self.record(close=close)],
            rejections=rejections,
            raw_row_count=2 if rejected else 1,
        )
        return batch_id

    def test_list_batches_reports_actual_audit_and_rejection_counts(self) -> None:
        batch_id = self.save(rejected=True)
        result = list_batches(self.conn)
        self.assertEqual(result["batch_count"], 1)
        self.assertEqual(result["batches"][0]["batch_id"], batch_id)
        self.assertEqual(result["batches"][0]["actual_audit_count"], 1)
        self.assertEqual(result["batches"][0]["actual_rejection_count"], 1)

    def test_report_is_read_only_and_deterministic(self) -> None:
        batch_id = self.save()
        before = (
            self.conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_batches").fetchone()[0],
            self.conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_records").fetchone()[0],
            self.conn.execute("SELECT COUNT(*) FROM daily_index_quotes").fetchone()[0],
        )
        first = build_batch_report(self.conn, batch_id)
        second = build_batch_report(self.conn, batch_id)
        after = (
            self.conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_batches").fetchone()[0],
            self.conn.execute("SELECT COUNT(*) FROM index_quote_ingestion_records").fetchone()[0],
            self.conn.execute("SELECT COUNT(*) FROM daily_index_quotes").fetchone()[0],
        )
        self.assertEqual(first["report_sha256"], second["report_sha256"])
        self.assertEqual(before, after)
        self.assertEqual(first["proposed_batch_quality_status"], "VALID")
        self.assertEqual(first["source_audit_status"], "PASS")

    def test_apply_updates_batch_rows_and_appends_review_log_atomically(self) -> None:
        batch_id = self.save()
        report = build_batch_report(self.conn, batch_id)
        result = apply_batch_report(
            self.conn,
            batch_id=batch_id,
            expected_report_sha256=report["report_sha256"],
        )
        self.assertEqual(result["resulting_quality_status"], "VALID")
        self.assertEqual(result["updated_audit_records"], 1)
        self.assertEqual(result["updated_main_quote_rows"], 1)
        self.assertEqual(result["review_log_rows_added"], 1)
        self.assertEqual(
            self.conn.execute(
                "SELECT quality_status FROM index_quote_ingestion_batches WHERE batch_id=?",
                (batch_id,),
            ).fetchone()[0],
            "VALID",
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT quality_status FROM daily_index_quotes WHERE index_code='000300'"
            ).fetchone()[0],
            "VALID",
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM index_quote_batch_reviews").fetchone()[0],
            1,
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE index_quote_batch_reviews SET operator_confirmation='tampered' "
                "WHERE review_id=?",
                (result["review_id"],),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "DELETE FROM index_quote_batch_reviews WHERE review_id=?",
                (result["review_id"],),
            )

    def test_any_rejection_keeps_batch_pending_review(self) -> None:
        batch_id = self.save(rejected=True)
        report = build_batch_report(self.conn, batch_id)
        self.assertEqual(report["proposed_batch_quality_status"], "PENDING_REVIEW")
        self.assertEqual(report["source_audit_status"], "PENDING_REVIEW")
        self.assertIn("BATCH_HAS_REJECTED_SOURCE_ROWS", report["count_issues"])

    def test_unexplained_raw_row_remainder_keeps_batch_pending(self) -> None:
        batch_id = self.save()
        self.conn.execute(
            "UPDATE index_quote_ingestion_batches SET raw_row_count=2 WHERE batch_id=?",
            (batch_id,),
        )
        report = build_batch_report(self.conn, batch_id)
        self.assertEqual(report["proposed_batch_quality_status"], "PENDING_REVIEW")
        self.assertIn("RAW_ROW_COUNT_HAS_UNEXPLAINED_REMAINDER", report["count_issues"])

    def test_raw_count_smaller_than_audit_rows_is_invalid(self) -> None:
        batch_id = self.save()
        self.conn.execute(
            "UPDATE index_quote_ingestion_batches SET raw_row_count=0 WHERE batch_id=?",
            (batch_id,),
        )
        report = build_batch_report(self.conn, batch_id)
        self.assertEqual(report["proposed_batch_quality_status"], "INVALID")
        self.assertIn(
            "RAW_ROW_COUNT_SMALLER_THAN_AUDIT_PLUS_REJECTIONS",
            report["count_issues"],
        )

    def test_stale_report_sha_blocks_apply_without_writing(self) -> None:
        batch_id = self.save()
        report = build_batch_report(self.conn, batch_id)
        self.conn.execute(
            "UPDATE index_quote_ingestion_records SET source_row_json='{}' WHERE batch_id=?",
            (batch_id,),
        )
        self.conn.commit()
        with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
            apply_batch_report(
                self.conn,
                batch_id=batch_id,
                expected_report_sha256=report["report_sha256"],
            )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM index_quote_batch_reviews").fetchone()[0],
            0,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT quality_status FROM index_quote_ingestion_batches WHERE batch_id=?",
                (batch_id,),
            ).fetchone()[0],
            "PENDING_REVIEW",
        )

    def test_conflicting_cross_batch_copy_is_invalid(self) -> None:
        self.save()
        second_batch = self.save(close=101.5)
        report = build_batch_report(self.conn, second_batch)
        self.assertEqual(report["proposed_batch_quality_status"], "INVALID")
        self.assertIn(
            "CROSS_BATCH_AUDIT_COPY_CONFLICT",
            report["records"][0]["reasons"],
        )


if __name__ == "__main__":
    unittest.main()
