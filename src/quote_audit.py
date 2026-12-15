"""Append-only provenance audit for normalized ETF daily-quote rows.

The Tencent/AKShare response is normalized by fetch_quotes.py before persistence.
This repository stores that normalized source row and its fingerprint. It does not
claim that an exchange-calendar check has passed: without a pinned calendar feed,
records remain PENDING_CALENDAR and cannot be treated as V3.2-valid inputs.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Sequence


SOURCE_ID = "akshare.stock_zh_a_hist_tx"
SOURCE_ENDPOINT = "Tencent historical ETF daily quotes via AKShare"


@dataclass(frozen=True, slots=True)
class QuoteIngestionRecord:
    code: str
    trade_date: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None
    amount: float | None


def initialize_quote_audit_schema(conn: sqlite3.Connection) -> None:
    """Create additive ingestion audit tables; never rewrite legacy quote rows."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS quote_ingestion_batches (
            batch_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            source_endpoint TEXT NOT NULL,
            requested_start TEXT NOT NULL,
            requested_end TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            persisted_record_count INTEGER NOT NULL CHECK (persisted_record_count >= 0),
            calendar_version TEXT NOT NULL,
            quality_status TEXT NOT NULL CHECK (
                quality_status IN ('PENDING_CALENDAR', 'CALENDAR_VERIFIED')
            ),
            note TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS quote_ingestion_records (
            batch_id TEXT NOT NULL REFERENCES quote_ingestion_batches(batch_id),
            code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            source_record_ref TEXT NOT NULL,
            source_row_json TEXT NOT NULL,
            ingestion_validation TEXT NOT NULL CHECK (ingestion_validation = 'PASS'),
            indicator_quality_status TEXT NOT NULL CHECK (
                indicator_quality_status IN ('PENDING_CALENDAR', 'VALID', 'INVALID')
            ),
            indicator_quality_reason TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (batch_id, code, trade_date)
        );

        CREATE INDEX IF NOT EXISTS idx_quote_ingestion_records_lookup
            ON quote_ingestion_records(code, trade_date, created_at);
        """
    )
    conn.commit()


def _canonical_row(record: QuoteIngestionRecord) -> str:
    return json.dumps(
        asdict(record), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    )


def _validate_record(record: QuoteIngestionRecord) -> None:
    if not record.code.strip() or not record.trade_date.strip():
        raise ValueError("code and trade_date are required")
    prices = (record.open, record.high, record.low, record.close)
    if not all(math.isfinite(value) and value > 0 for value in prices):
        raise ValueError("OHLC values must be positive and finite")
    if record.high < max(record.open, record.low, record.close):
        raise ValueError("high must be >= open, low, and close")
    if record.low > min(record.open, record.high, record.close):
        raise ValueError("low must be <= open, high, and close")
    for name, value in (("volume", record.volume), ("amount", record.amount)):
        if value is None or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be positive and finite for an effective ETF session")


def save_quote_ingestion_batch(
    conn: sqlite3.Connection,
    records: Sequence[QuoteIngestionRecord],
    requested_start: str,
    requested_end: str,
) -> tuple[str, int]:
    """Atomically upsert legacy daily_quotes and append provenance records.

    The exchange calendar is deliberately marked UNVERIFIED. Existing legacy
    rows are not retroactively assigned a source or quality status.
    """
    if not requested_start or not requested_end or requested_start > requested_end:
        raise ValueError("a valid requested date range is required")
    if not records:
        return "", 0

    initialize_quote_audit_schema(conn)
    batch_id = str(uuid.uuid4())
    fetched_at = datetime.now(timezone.utc).isoformat()
    rows: list[tuple[object, ...]] = []
    quote_rows: list[tuple[object, ...]] = []
    seen: set[tuple[str, str]] = set()

    for record in records:
        _validate_record(record)
        key = (record.code, record.trade_date)
        if key in seen:
            raise ValueError(f"duplicate code/trade_date in one ingestion batch: {key}")
        seen.add(key)
        row_json = _canonical_row(record)
        fingerprint = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        rows.append((
            batch_id, record.code, record.trade_date, fingerprint, row_json,
            "PASS", "PENDING_CALENDAR", "EXCHANGE_CALENDAR_NOT_VERIFIED", fetched_at,
        ))
        quote_rows.append((
            record.code, record.trade_date, record.open, record.high, record.low,
            record.close, record.volume, record.amount,
        ))

    try:
        conn.execute("BEGIN")
        conn.execute(
            """INSERT INTO quote_ingestion_batches
            (batch_id,source_id,source_endpoint,requested_start,requested_end,
             fetched_at,persisted_record_count,calendar_version,quality_status,note)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                batch_id, SOURCE_ID, SOURCE_ENDPOINT, requested_start, requested_end,
                fetched_at, len(rows), "UNVERIFIED",
                "PENDING_CALENDAR",
                "Rows passed OHLCV ingestion validation only; exchange-session calendar has not been verified.",
            ),
        )
        conn.executemany(
            """INSERT INTO daily_quotes
            (code,trade_date,open,high,low,close,volume,amount)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(code,trade_date) DO UPDATE SET
                open=excluded.open, high=excluded.high, low=excluded.low,
                close=excluded.close, volume=excluded.volume, amount=excluded.amount""",
            quote_rows,
        )
        conn.executemany(
            """INSERT INTO quote_ingestion_records
            (batch_id,code,trade_date,source_record_ref,source_row_json,
             ingestion_validation,indicator_quality_status,
             indicator_quality_reason,created_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return batch_id, len(rows)
