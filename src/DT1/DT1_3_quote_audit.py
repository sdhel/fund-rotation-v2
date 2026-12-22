"""Append-only provenance audit for normalized ETF daily-quote ingestion.

Rows are normalized from the Tencent/AKShare DataFrame, not raw HTTP payloads.
Trading dates are determined operationally by valid, audited quote records;
official exchange calendars are not a prerequisite for quote validity.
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
INGESTION_STATUSES = {"SUCCESS", "EMPTY", "PARTIAL", "FAILED"}


@dataclass(frozen=True, slots=True)
class QuoteIngestionRecord:
    code: str
    trade_date: str
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None
    amount: float | None


@dataclass(frozen=True, slots=True)
class QuoteIngestionRejection:
    """A source DataFrame row that could not become a daily quote row."""

    source_row_index: int
    source_row_json: str
    rejection_reason: str


def initialize_quote_audit_schema(conn: sqlite3.Connection) -> None:
    """Create audit tables and add compatible columns to earlier audit schemas."""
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

        CREATE TABLE IF NOT EXISTS quote_ingestion_rejections (
            batch_id TEXT NOT NULL REFERENCES quote_ingestion_batches(batch_id),
            source_row_index INTEGER NOT NULL,
            source_row_json TEXT NOT NULL,
            rejection_reason TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (batch_id, source_row_index)
        );

        CREATE INDEX IF NOT EXISTS idx_quote_ingestion_records_lookup
            ON quote_ingestion_records(code, trade_date, created_at);
        CREATE INDEX IF NOT EXISTS idx_quote_ingestion_rejections_batch
            ON quote_ingestion_rejections(batch_id, source_row_index);
        """
    )

    # Additive migration for databases created before ingestion outcome fields existed.
    columns = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(quote_ingestion_batches)").fetchall()
    }
    migrations = (
        ("ingestion_status", "TEXT NOT NULL DEFAULT 'SUCCESS'"),
        ("raw_row_count", "INTEGER NOT NULL DEFAULT 0"),
        ("rejected_record_count", "INTEGER NOT NULL DEFAULT 0"),
        ("error_type", "TEXT"),
        ("error_message", "TEXT"),
    )
    for column, definition in migrations:
        if column not in columns:
            conn.execute(
                f"ALTER TABLE quote_ingestion_batches ADD COLUMN {column} {definition}"
            )


def _same_number(left: object, right: object) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    try:
        return math.isfinite(float(left)) and math.isfinite(float(right)) and float(left) == float(right)
    except (TypeError, ValueError, OverflowError):
        return False


def _quality_decision(record: QuoteIngestionRecord) -> tuple[str, str | None]:
    prices = {
        "open": record.open, "high": record.high,
        "low": record.low, "close": record.close,
    }
    normalized: dict[str, float] = {}

    def numeric_value(name: str, value: object) -> tuple[float | None, str | None]:
        if value is None:
            return None, f"MISSING_{name.upper()}"
        if isinstance(value, bool):
            return None, f"INVALID_TYPE_{name.upper()}"
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None, f"NON_NUMERIC_{name.upper()}"
        if not math.isfinite(number):
            return None, f"NON_FINITE_{name.upper()}"
        return number, None

    for name, value in prices.items():
        number, reason = numeric_value(name, value)
        if reason is not None:
            return "INVALID", reason
        assert number is not None
        if number <= 0:
            return "INVALID", f"NON_POSITIVE_{name.upper()}"
        normalized[name] = number
    if normalized["high"] < max(normalized["open"], normalized["low"], normalized["close"]):
        return "INVALID", "INVALID_OHLC_HIGH"
    if normalized["low"] > min(normalized["open"], normalized["high"], normalized["close"]):
        return "INVALID", "INVALID_OHLC_LOW"

    for name, value in (("volume", record.volume), ("amount", record.amount)):
        number, reason = numeric_value(name, value)
        if reason is not None:
            return "INVALID", reason
        assert number is not None
        if number < 0:
            return "INVALID", f"NEGATIVE_{name.upper()}"
        if number == 0:
            return "INVALID", f"ZERO_TRADE_{name.upper()}"
    return "VALID", None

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
    *,
    rejections: Sequence[QuoteIngestionRejection] = (),
    raw_row_count: int | None = None,
    ingestion_status: str | None = None,
    note: str | None = None,
    error_type: str | None = None,
    error_message: str | None = None,
) -> tuple[str, int]:
    """Atomically save a request batch, accepted quotes, and rejected source rows.

    Empty and failed requests are audited too. Known invalid OHLCV rows are kept
    in daily_quotes with INVALID quality status for traceability, not indicator use.
    """
    if (
        len(requested_start) != 8
        or len(requested_end) != 8
        or not requested_start.isdigit()
        or not requested_end.isdigit()
        or requested_start > requested_end
    ):
        raise ValueError("requested dates must be valid ordered YYYYMMDD strings")
    if raw_row_count is not None and raw_row_count < 0:
        raise ValueError("raw_row_count cannot be negative")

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
        existing = conn.execute(
            """SELECT open,high,low,close,volume,amount
               FROM daily_quotes WHERE code=? AND trade_date=?""",
            key,
        ).fetchone()
        incoming_values = (
            record.open, record.high, record.low, record.close,
            record.volume, record.amount,
        )
        if existing is not None and any(
            not _same_number(left, right)
            for left, right in zip(existing, incoming_values)
        ):
            quality_status = "INVALID"
            quality_reason = "SOURCE_DATA_CONFLICT_REQUIRES_REVIEW"
        else:
            quality_status, quality_reason = _quality_decision(record)
            if existing is None:
                quote_rows.append((
                    record.code, record.trade_date, record.open, record.high,
                    record.low, record.close, record.volume, record.amount,
                ))
        rows.append((
            batch_id, record.code, record.trade_date, fingerprint, row_json,
            "PASS", quality_status, quality_reason, fetched_at,
        ))

    rejected_keys = [item.source_row_index for item in rejections]
    if len(rejected_keys) != len(set(rejected_keys)):
        raise ValueError("duplicate source_row_index in rejection list")

    if ingestion_status is None:
        if records and rejections:
            ingestion_status = "PARTIAL"
        elif records:
            ingestion_status = "SUCCESS"
        elif rejections:
            ingestion_status = "PARTIAL"
        else:
            ingestion_status = "EMPTY"
    if ingestion_status not in INGESTION_STATUSES:
        raise ValueError(f"unsupported ingestion_status: {ingestion_status}")

    actual_raw_count = (
        raw_row_count
        if raw_row_count is not None
        else len(records) + len(rejections)
    )
    if actual_raw_count < len(records) + len(rejections):
        raise ValueError("raw_row_count is smaller than accepted plus rejected rows")

    rejection_rows = [
        (
            batch_id, item.source_row_index, item.source_row_json,
            item.rejection_reason, fetched_at,
        )
        for item in rejections
    ]

    try:
        conn.execute("BEGIN")
        conn.execute(
            """INSERT INTO quote_ingestion_batches
            (batch_id,source_id,source_endpoint,requested_start,requested_end,
             fetched_at,persisted_record_count,calendar_version,quality_status,note,
             ingestion_status,raw_row_count,rejected_record_count,error_type,error_message)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                batch_id, SOURCE_ID, SOURCE_ENDPOINT, requested_start, requested_end,
                fetched_at, len(rows), "UNVERIFIED", "PENDING_CALENDAR",
                note or "Normalized source rows captured; quote quality is checked independently of exchange calendars.",
                ingestion_status, actual_raw_count, len(rejection_rows),
                error_type, error_message,
            ),
        )
        if quote_rows:
            conn.executemany(
                """INSERT INTO daily_quotes
                (code,trade_date,open,high,low,close,volume,amount)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(code,trade_date) DO NOTHING""",
                quote_rows,
            )
        if rows:
            conn.executemany(
                """INSERT INTO quote_ingestion_records
                (batch_id,code,trade_date,source_record_ref,source_row_json,
                 ingestion_validation,indicator_quality_status,
                 indicator_quality_reason,created_at)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                rows,
            )
        if rejection_rows:
            conn.executemany(
                """INSERT INTO quote_ingestion_rejections
                (batch_id,source_row_index,source_row_json,rejection_reason,created_at)
                VALUES (?,?,?,?,?)""",
                rejection_rows,
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return batch_id, len(rows)
