"""Offline tests for official index weight snapshot persistence."""
from __future__ import annotations

import sqlite3

from src.index_weights import (
    ParsedWeightFile,
    _save_attempt,
    initialize_index_weight_schema,
)


def _parsed(file_hash: str, weights: tuple[tuple[str, str | None, float], ...]) -> ParsedWeightFile:
    return ParsedWeightFile(
        index_code="000922",
        weight_date="2026-12-14",
        rows=weights,
        weight_sum_pct=sum(item[2] for item in weights),
        file_hash=file_hash,
    )


def test_first_verified_snapshot_is_saved_once() -> None:
    conn = sqlite3.connect(":memory:")
    initialize_index_weight_schema(conn)
    rows = (("000001", "平安银行", 40.0), ("000002", "万科A", 60.0))
    _save_attempt(
        conn, audit_id="a1", attempt_date="2026-12-16",
        retrieved_at="2026-12-16T08:00:00+00:00",
        source_file_url="https://example.test/weight.xls",
        http_status=200, content_type="application/vnd.ms-excel",
        status="SUCCESS", error_message=None, parsed=_parsed("hash-a", rows),
    )
    assert conn.execute("SELECT COUNT(*) FROM index_constituent_weights").fetchone()[0] == 2
    assert conn.execute(
        "SELECT audit_status FROM index_weight_file_audit WHERE audit_id='a1'"
    ).fetchone()[0] == "SUCCESS"


def test_same_date_same_hash_is_unchanged() -> None:
    conn = sqlite3.connect(":memory:")
    rows = (("000001", "平安银行", 40.0), ("000002", "万科A", 60.0))
    for audit_id, time in (("a1", "08:00:00"), ("a2", "09:00:00")):
        _save_attempt(
            conn, audit_id=audit_id, attempt_date="2026-12-16",
            retrieved_at=f"2026-12-16T{time}+00:00",
            source_file_url="https://example.test/weight.xls",
            http_status=200, content_type="application/vnd.ms-excel",
            status="SUCCESS", error_message=None, parsed=_parsed("same-hash", rows),
        )
    assert conn.execute(
        "SELECT audit_status FROM index_weight_file_audit WHERE audit_id='a2'"
    ).fetchone()[0] == "UNCHANGED"
    assert conn.execute("SELECT COUNT(*) FROM index_constituent_weights").fetchone()[0] == 2


def test_same_date_different_hash_is_conflict_and_not_overwritten() -> None:
    conn = sqlite3.connect(":memory:")
    rows_a = (("000001", "平安银行", 40.0), ("000002", "万科A", 60.0))
    rows_b = (("000001", "平安银行", 45.0), ("000002", "万科A", 55.0))
    for audit_id, file_hash, rows, time in (
        ("a1", "hash-a", rows_a, "08:00:00"),
        ("a2", "hash-b", rows_b, "09:00:00"),
    ):
        _save_attempt(
            conn, audit_id=audit_id, attempt_date="2026-12-16",
            retrieved_at=f"2026-12-16T{time}+00:00",
            source_file_url="https://example.test/weight.xls",
            http_status=200, content_type="application/vnd.ms-excel",
            status="SUCCESS", error_message=None, parsed=_parsed(file_hash, rows),
        )
    status = conn.execute(
        "SELECT audit_status FROM index_weight_file_audit WHERE audit_id='a2'"
    ).fetchone()[0]
    assert status == "CONFLICT"
    saved = conn.execute(
        "SELECT weight_pct FROM index_constituent_weights WHERE stock_code='000001'"
    ).fetchone()[0]
    assert saved == 40.0
