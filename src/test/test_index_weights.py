"""Offline tests for official index-weight snapshot persistence."""
from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import Mock

from src.DT1.index_weights import (
    ParsedWeightFile,
    _save_attempt,
    initialize_index_weight_schema,
)


class IndexWeightPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        initialize_index_weight_schema(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    @staticmethod
    def parsed(
        file_hash: str,
        weights: tuple[tuple[str, str | None, float], ...],
    ) -> ParsedWeightFile:
        return ParsedWeightFile(
            index_code="000922",
            weight_date="2026-12-14",
            rows=weights,
            weight_sum_pct=sum(item[2] for item in weights),
            file_hash=file_hash,
        )

    def save(
        self,
        audit_id: str,
        parsed: ParsedWeightFile,
        minute: str,
    ) -> None:
        _save_attempt(
            self.conn,
            audit_id=audit_id,
            attempt_date="2026-12-16",
            retrieved_at=f"2026-12-16T08:{minute}:00+00:00",
            source_file_url="https://example.test/weight.xls",
            http_status=200,
            content_type="application/vnd.ms-excel",
            status="SUCCESS",
            error_message=None,
            parsed=parsed,
        )



    def test_blocked_download_is_audited_and_not_retried(self) -> None:
        detail = Mock()
        detail.status_code = 200
        detail.headers = {"Content-Type": "application/json"}
        detail.raise_for_status.return_value = None
        detail.json.return_value = {
            "data": {
                "样本权重": [
                    {"filePath": "https://oss-ch.csindex.com.cn/official/000922.xls"}
                ]
            }
        }
        blocked = Mock()
        blocked.status_code = 403
        blocked.headers = {"Content-Type": "text/html"}
        blocked.content = b"<!DOCTYPE html>"
        session = Mock()
        session.get.side_effect = [detail, blocked]

        from src.DT1.index_weights import collect_latest_weight_snapshot

        result = collect_latest_weight_snapshot(
            self.conn,
            attempt_date="2026-12-16",
            session=session,
        )
        self.assertEqual(result.status, "BLOCKED")
        self.assertEqual(session.get.call_count, 2)
        self.assertEqual(
            self.conn.execute(
                "SELECT audit_status,http_status,content_type "
                "FROM index_weight_file_audit"
            ).fetchone(),
            ("BLOCKED", 403, "text/html"),
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM index_constituent_weights"
            ).fetchone()[0],
            0,
        )

    def test_schema_initialization_is_idempotent(self) -> None:
        initialize_index_weight_schema(self.conn)
        initialize_index_weight_schema(self.conn)
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name IN ('index_weight_file_audit','index_constituent_weights')"
            ).fetchone()[0],
            2,
        )

    def test_first_verified_snapshot_is_saved_once(self) -> None:
        rows = (("000001", "平安银行", 40.0), ("000002", "万科A", 60.0))
        self.save("a1", self.parsed("hash-a", rows), "00")
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM index_constituent_weights"
            ).fetchone()[0],
            2,
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT audit_status FROM index_weight_file_audit WHERE audit_id='a1'"
            ).fetchone()[0],
            "SUCCESS",
        )

    def test_same_date_same_hash_is_unchanged(self) -> None:
        rows = (("000001", "平安银行", 40.0), ("000002", "万科A", 60.0))
        self.save("a1", self.parsed("same-hash", rows), "00")
        self.save("a2", self.parsed("same-hash", rows), "01")
        self.assertEqual(
            self.conn.execute(
                "SELECT audit_status FROM index_weight_file_audit WHERE audit_id='a2'"
            ).fetchone()[0],
            "UNCHANGED",
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT COUNT(*) FROM index_constituent_weights"
            ).fetchone()[0],
            2,
        )

    def test_same_date_different_hash_is_conflict_and_not_overwritten(self) -> None:
        rows_a = (("000001", "平安银行", 40.0), ("000002", "万科A", 60.0))
        rows_b = (("000001", "平安银行", 45.0), ("000002", "万科A", 55.0))
        self.save("a1", self.parsed("hash-a", rows_a), "00")
        self.save("a2", self.parsed("hash-b", rows_b), "01")
        self.assertEqual(
            self.conn.execute(
                "SELECT audit_status FROM index_weight_file_audit WHERE audit_id='a2'"
            ).fetchone()[0],
            "CONFLICT",
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT weight_pct FROM index_constituent_weights WHERE stock_code='000001'"
            ).fetchone()[0],
            40.0,
        )


if __name__ == "__main__":
    unittest.main()
