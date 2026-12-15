"""Append-only provenance audit for normalized ETF daily-quote rows.

The Tencent/AKShare response is normalized by fetch_quotes.py before persistence.
This repository stores that normalized source row and its fingerprint. It does not
claim that an exchange-calendar check has passed: without a pinned calendar feed,
otherwise-valid records remain PENDING_CALENDAR.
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


def _quality_decision(record: QuoteIngestionRecord) -> tuple[str, str | None]:
    prices = {
        "open": record.open, "high": record.high,
        "low": record.low, "close": record.close,
    }
    for name, value in prices.items():
        if not math.isfinite(value):
            return "INVALID", f"NON_FINITE_{name.upper()}"
        if value <= 0:
            return "INVALID", f"NON_POSITIVE_{name.upper()}"
    if record.high < max(record.open, record.low, record.close):
        return "INVALID", "INVALID_OHLC_HIGH"
    if record.low > min(record.open, record.high, record.close):
        return "INVALID", "INVALID_OHLC_LOW"
    for name, value in (("volume", record.volume), ("amount", record.amount)):
        if value is None:
            return "INVALID", f"MISSING_{name.upper()}"
        if not math.isfinite(value):
            return "INVALID", f"NON_FINITE_{name.upper()}"
        if value < 0:
            return "INVALID", f"NEGATIVE_{name.upper()}"
        if value == 0:
            return "INVALID", f"ZERO_TRADE_{name.upper()}"
    return "PENDING_CALENDAR", "EXCHANGE_CALENDAR_NOT_VERIFIED"


def _canonical_row(record: QuoteIngestionRecord) -> str:
    payload = asdict(record)
    for key, value in tuple(payload.items()):
        if isinstance(value, float) and not math.isfinite(value):
            payload[key] = repr(value)
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    )


def save_quote_ingestion_batch(
    conn: sqlite3.Connection,
    records: Sequence[QuoteIngestionRecord],
    requested_start: str,
    requested_end: str,
) -> tuple[str, int]:
    """Atomically upsert daily_quotes and append source/quality audit records.

    Existing legacy rows are not retroactively assigned a source or quality status.
    Known invalid OHLCV rows are retained with an INVALID reason. Other rows remain
    PENDING_CALENDAR until a pinned exchange calendar is connected and checked.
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
        if not record.code.strip() or not record.trade_date.strip():
            raise ValueError("code and trade_date are required")
        key = (record.code, record.trade_date)
        if key in seen:
            raise ValueError(f"duplicate code/trade_date in one ingestion batch: {key}")
        seen.add(key)
        row_json = _canonical_row(record)
        fingerprint = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        quality_status, quality_reason = _quality_decision(record)
        rows.append((
            batch_id, record.code, record.trade_date, fingerprint, row_json,
            "PASS", quality_status, quality_reason, fetched_at,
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
                "Batch source captured; row-level OHLCV checks recorded separately; exchange calendar not verified.",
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
