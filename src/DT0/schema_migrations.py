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
