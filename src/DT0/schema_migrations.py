"""Durable, idempotent schema-migration ledger for the project database."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone

# This fingerprint describes the intended schema contract, not the database file.
SSE_HKEX_MIGRATION_ID = "2026-12-20-sse-hkex-calendar-v1"
SSE_HKEX_MIGRATION_NAME = "统一A股SSE日历并保留HKEX指数日历"
SSE_HKEX_MIGRATION_SPEC = (
    "index_master.calendar_code:CN=SSE,HK=HKEX;"
    "calendar exchanges:SSE,HKEX;"
    "all A-share ETFs:SSE;"
    "no SZSE calendar;"
    "calendar migration preserves rows and validates foreign keys"
)
SSE_HKEX_MIGRATION_CHECKSUM = hashlib.sha256(
    SSE_HKEX_MIGRATION_SPEC.encode("utf-8")
).hexdigest()


def initialize_schema_migrations(conn: sqlite3.Connection) -> None:
    """Create the migration ledger without changing application data."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            migration_id TEXT PRIMARY KEY,
            migration_name TEXT NOT NULL,
            checksum TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            verification_status TEXT NOT NULL
                CHECK (verification_status IN ('APPLIED','VERIFIED'))
        )
    """)


def record_sse_hkex_schema_migration(conn: sqlite3.Connection) -> None:
    """Record the completed, idempotent SSE/HKEX schema migration contract.

    Called only after all application schema initializers have completed.
    A changed checksum for an already-recorded migration is a hard error.
    """
    initialize_schema_migrations(conn)
    row = conn.execute(
        "SELECT migration_name,checksum FROM schema_migrations WHERE migration_id=?",
        (SSE_HKEX_MIGRATION_ID,),
    ).fetchone()
    if row is not None:
        if str(row[0]) != SSE_HKEX_MIGRATION_NAME or str(row[1]) != SSE_HKEX_MIGRATION_CHECKSUM:
            raise RuntimeError(
                f"schema migration ledger checksum mismatch: {SSE_HKEX_MIGRATION_ID}"
            )
        return

    conn.execute(
        """INSERT INTO schema_migrations
           (migration_id,migration_name,checksum,applied_at,verification_status)
           VALUES (?,?,?,?,?)""",
        (
            SSE_HKEX_MIGRATION_ID,
            SSE_HKEX_MIGRATION_NAME,
            SSE_HKEX_MIGRATION_CHECKSUM,
            datetime.now(timezone.utc).isoformat(),
            "APPLIED",
        ),
    )


INDEX_QUOTE_QUALITY_MIGRATION_ID = "2026-12-24-index-quote-quality-review-v1"
INDEX_QUOTE_QUALITY_MIGRATION_NAME = "指数行情批次质量复核状态与审计日志"
INDEX_QUOTE_QUALITY_MIGRATION_SPEC = (
    "index_quote_ingestion_batches:quality_status default PENDING_REVIEW;"
    "batch states VALID,INVALID,PENDING_REVIEW,PENDING_CALENDAR legacy;"
    "daily_index_quotes and index_quote_ingestion_records states "
    "VALID,INVALID,PENDING_REVIEW,PENDING_CALENDAR;"
    "create append-only index_quote_batch_reviews with batch foreign key;"
    "preserve all historical batch, quote, audit and rejection rows and hashes;"
    "do not auto-review or rewrite legacy quality states"
)
INDEX_QUOTE_QUALITY_MIGRATION_CHECKSUM = hashlib.sha256(
    INDEX_QUOTE_QUALITY_MIGRATION_SPEC.encode("utf-8")
).hexdigest()


def record_index_quote_quality_schema_migration(conn: sqlite3.Connection) -> None:
    """Record the verified index quality schema migration after DT1 schema setup."""
    initialize_schema_migrations(conn)

    required_tables = {
        str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    expected_tables = {
        "index_quote_ingestion_batches",
        "daily_index_quotes",
        "index_quote_ingestion_records",
        "index_quote_batch_reviews",
    }
    missing = expected_tables - required_tables
    if missing:
        raise RuntimeError(
            f"index quote quality schema migration incomplete: missing {sorted(missing)}"
        )

    batch_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' "
        "AND name='index_quote_ingestion_batches'"
    ).fetchone()
    if batch_sql_row is None:
        raise RuntimeError("index quote batch table is missing")
    batch_sql = str(batch_sql_row[0] or "")
    if "PENDING_REVIEW" not in batch_sql or "DEFAULT 'PENDING_REVIEW'" not in batch_sql:
        raise RuntimeError("index quote batch quality default is not PENDING_REVIEW")

    for table in ("daily_index_quotes", "index_quote_ingestion_records"):
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        if row is None or "PENDING_REVIEW" not in str(row[0] or ""):
            raise RuntimeError(f"index quote quality state constraint missing PENDING_REVIEW: {table}")

    ledger_row = conn.execute(
        "SELECT migration_name,checksum FROM schema_migrations WHERE migration_id=?",
        (INDEX_QUOTE_QUALITY_MIGRATION_ID,),
    ).fetchone()
    if ledger_row is not None:
        if (
            str(ledger_row[0]) != INDEX_QUOTE_QUALITY_MIGRATION_NAME
            or str(ledger_row[1]) != INDEX_QUOTE_QUALITY_MIGRATION_CHECKSUM
        ):
            raise RuntimeError(
                f"schema migration ledger checksum mismatch: {INDEX_QUOTE_QUALITY_MIGRATION_ID}"
            )
        return

    conn.execute(
        """INSERT INTO schema_migrations
           (migration_id,migration_name,checksum,applied_at,verification_status)
           VALUES (?,?,?,?,?)""",
        (
            INDEX_QUOTE_QUALITY_MIGRATION_ID,
            INDEX_QUOTE_QUALITY_MIGRATION_NAME,
            INDEX_QUOTE_QUALITY_MIGRATION_CHECKSUM,
            datetime.now(timezone.utc).isoformat(),
            "VERIFIED",
        ),
    )
