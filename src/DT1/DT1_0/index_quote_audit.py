"""Append-only provenance audit and persistence for Tencent index daily quotes."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Sequence

SOURCE_ID = "akshare.index_zh_daily_tx"
SOURCE_ENDPOINT = "Tencent historical index daily quotes via AKShare"
INGESTION_STATUSES = {"SUCCESS", "EMPTY", "PARTIAL", "FAILED"}


@dataclass(frozen=True, slots=True)
class IndexQuoteRecord:
    index_code: str
    trade_date: str
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    source_row_json: str


@dataclass(frozen=True, slots=True)
class IndexQuoteRejection:
    source_row_index: int
    source_row_json: str
    rejection_reason: str


def initialize_index_quote_schema(conn: sqlite3.Connection) -> None:
    """Create isolated index master, daily quotes, and append-only source audit tables."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS index_master (
            index_code TEXT PRIMARY KEY,
            index_name TEXT NOT NULL,
            market TEXT NOT NULL,
            calendar_code TEXT,
            source_id TEXT NOT NULL,
            source_symbol TEXT NOT NULL,
            configured_start_date TEXT NOT NULL,
            first_available_date TEXT,
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS index_quote_ingestion_batches (
            batch_id TEXT PRIMARY KEY,
            index_code TEXT NOT NULL REFERENCES index_master(index_code),
            source_id TEXT NOT NULL,
            source_endpoint TEXT NOT NULL,
            source_symbol TEXT NOT NULL,
            requested_start TEXT NOT NULL,
            requested_end TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            raw_row_count INTEGER NOT NULL CHECK(raw_row_count >= 0),
            persisted_record_count INTEGER NOT NULL CHECK(persisted_record_count >= 0),
            rejected_record_count INTEGER NOT NULL CHECK(rejected_record_count >= 0),
            ingestion_status TEXT NOT NULL CHECK(ingestion_status IN ('SUCCESS','EMPTY','PARTIAL','FAILED')),
            quality_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW'\n                CHECK(quality_status IN ('VALID','INVALID','PENDING_REVIEW','PENDING_CALENDAR')),
            note TEXT NOT NULL,
            error_type TEXT,
            error_message TEXT
        );

        CREATE TABLE IF NOT EXISTS daily_index_quotes (
            index_code TEXT NOT NULL REFERENCES index_master(index_code),
            trade_date TEXT NOT NULL,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            source_batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
            source_record_ref TEXT NOT NULL,
            quality_status TEXT NOT NULL CHECK(quality_status IN ('PENDING_CALENDAR','PENDING_REVIEW','INVALID','VALID')),
            quality_reason TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY(index_code, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_daily_index_quotes_date
            ON daily_index_quotes(trade_date, index_code);

        CREATE TABLE IF NOT EXISTS index_quote_ingestion_records (
            batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
            index_code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            source_record_ref TEXT NOT NULL,
            source_row_json TEXT NOT NULL,
            ingestion_validation TEXT NOT NULL CHECK(ingestion_validation IN ('PASS','REJECTED')),
            quality_status TEXT NOT NULL CHECK(quality_status IN ('PENDING_CALENDAR','INVALID')),
            quality_reason TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY(batch_id, index_code, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_index_quote_audit_lookup
            ON index_quote_ingestion_records(index_code, trade_date, created_at);

        CREATE TABLE IF NOT EXISTS index_quote_ingestion_rejections (
            batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
            source_row_index INTEGER NOT NULL,
            source_row_json TEXT NOT NULL,
            rejection_reason TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(batch_id, source_row_index)
        );
        """
    )

    master_columns = {str(row[1]) for row in conn.execute(
        "PRAGMA table_info(index_master)"
    ).fetchall()}
    if "calendar_code" not in master_columns:
        conn.execute("ALTER TABLE index_master ADD COLUMN calendar_code TEXT")
    # Existing project markets have one explicit mapping: CN uses the project's
    # SSE calendar; HK uses HKEX. Unknown markets remain unset and fail closed.
    conn.execute("""
        UPDATE index_master
        SET calendar_code=CASE market WHEN 'CN' THEN 'SSE' WHEN 'HK' THEN 'HKEX' ELSE NULL END
        WHERE calendar_code IS NULL
    """)

    # Calendar validation needs a durable link from each index batch to the
    # exact verified calendar version used for its quality decision.
    batch_columns = {str(row[1]) for row in conn.execute(
        "PRAGMA table_info(index_quote_ingestion_batches)"
    ).fetchall()}
    if "calendar_version" not in batch_columns:
        conn.execute("ALTER TABLE index_quote_ingestion_batches ADD COLUMN calendar_version TEXT")

    _migrate_index_quality_constraints(conn)


def _table_digest(conn: sqlite3.Connection, table: str) -> str:
    columns = [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")]
    if not columns:
        raise RuntimeError(f"required table is missing: {table}")
    primary = [
        str(row[1]) for row in sorted(
            (row for row in conn.execute(f"PRAGMA table_info({table})") if int(row[5]) > 0),
            key=lambda row: int(row[5]),
        )
    ]
    order = primary or columns
    quoted = ",".join('"' + name.replace('"', '""') + '"' for name in order)
    h = hashlib.sha256()
    for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY {quoted}'):
        h.update(repr(tuple(row)).encode("utf-8"))
        h.update(b"\\n")
    return h.hexdigest()


def _migrate_index_quality_constraints(conn: sqlite3.Connection) -> None:
    """Add PENDING_REVIEW safely and create the append-only batch review ledger."""
    tables = {
        str(row[0]): str(row[1] or "")
        for row in conn.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    required = (
        "index_quote_ingestion_batches",
        "daily_index_quotes",
        "index_quote_ingestion_records",
        "index_quote_ingestion_rejections",
    )
    missing = [name for name in required if name not in tables]
    if missing:
        raise RuntimeError(f"index quote schema is incomplete: {missing}")

    batch_sql = tables["index_quote_ingestion_batches"]
    quote_sql = tables["daily_index_quotes"]
    record_sql = tables["index_quote_ingestion_records"]
    batch_columns = [str(row[1]) for row in conn.execute(
        "PRAGMA table_info(index_quote_ingestion_batches)"
    )]
    expected_batch_columns = {
        "batch_id", "index_code", "source_id", "source_endpoint", "source_symbol",
        "requested_start", "requested_end", "fetched_at", "raw_row_count",
        "persisted_record_count", "rejected_record_count", "ingestion_status",
        "quality_status", "note", "error_type", "error_message", "calendar_version",
    }
    if set(batch_columns) != expected_batch_columns:
        raise RuntimeError(
            "unsupported index_quote_ingestion_batches columns; "
            f"expected={sorted(expected_batch_columns)}, actual={sorted(batch_columns)}"
        )

    quote_columns = {
        str(row[1]): int(row[3])
        for row in conn.execute("PRAGMA table_info(daily_index_quotes)")
    }
    needs_batches = (
        "DEFAULT 'PENDING_REVIEW'" not in batch_sql
        or "CHECK(quality_status IN" not in batch_sql
        or "PENDING_REVIEW" not in batch_sql
    )
    needs_quotes = (
        "PENDING_REVIEW" not in quote_sql
        or any(quote_columns.get(name, 0) for name in ("open", "high", "low", "close"))
    )
    needs_records = "PENDING_REVIEW" not in record_sql
    review_table_exists = "index_quote_batch_reviews" in tables
    if not (needs_batches or needs_quotes or needs_records or not review_table_exists):
        return

    protected_tables = [
        "index_quote_ingestion_batches",
        "daily_index_quotes",
        "index_quote_ingestion_records",
        "index_quote_ingestion_rejections",
    ]
    before = {name: _table_digest(conn, name) for name in protected_tables}
    saved_objects: dict[str, list[str]] = {}
    for table in protected_tables[:3]:
        saved_objects[table] = [
            str(row[0]) for row in conn.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type IN ('index','trigger') AND tbl_name=? AND sql IS NOT NULL "
                "ORDER BY type,name",
                (table,),
            )
        ]

    rebuilt_tables: set[str] = set()
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        if needs_batches:
            conn.execute("""
                CREATE TABLE index_quote_ingestion_batches_new (
                    batch_id TEXT PRIMARY KEY,
                    index_code TEXT NOT NULL REFERENCES index_master(index_code),
                    source_id TEXT NOT NULL,
                    source_endpoint TEXT NOT NULL,
                    source_symbol TEXT NOT NULL,
                    requested_start TEXT NOT NULL,
                    requested_end TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    raw_row_count INTEGER NOT NULL CHECK(raw_row_count >= 0),
                    persisted_record_count INTEGER NOT NULL CHECK(persisted_record_count >= 0),
                    rejected_record_count INTEGER NOT NULL CHECK(rejected_record_count >= 0),
                    ingestion_status TEXT NOT NULL
                        CHECK(ingestion_status IN ('SUCCESS','EMPTY','PARTIAL','FAILED')),
                    quality_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW'
                        CHECK(quality_status IN ('VALID','INVALID','PENDING_REVIEW','PENDING_CALENDAR')),
                    note TEXT NOT NULL,
                    error_type TEXT,
                    error_message TEXT,
                    calendar_version TEXT
                )
            """)
            conn.execute("""
                INSERT INTO index_quote_ingestion_batches_new
                SELECT batch_id,index_code,source_id,source_endpoint,source_symbol,
                       requested_start,requested_end,fetched_at,raw_row_count,
                       persisted_record_count,rejected_record_count,ingestion_status,
                       quality_status,note,error_type,error_message,calendar_version
                FROM index_quote_ingestion_batches
            """)
            conn.execute("DROP TABLE index_quote_ingestion_batches")
            conn.execute(
                "ALTER TABLE index_quote_ingestion_batches_new "
                "RENAME TO index_quote_ingestion_batches"
            )
            rebuilt_tables.add("index_quote_ingestion_batches")

        if needs_quotes:
            conn.execute("""
                CREATE TABLE daily_index_quotes_new (
                    index_code TEXT NOT NULL REFERENCES index_master(index_code),
                    trade_date TEXT NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    source_batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
                    source_record_ref TEXT NOT NULL,
                    quality_status TEXT NOT NULL
                        CHECK(quality_status IN ('PENDING_CALENDAR','PENDING_REVIEW','INVALID','VALID')),
                    quality_reason TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(index_code,trade_date)
                )
            """)
            conn.execute("""
                INSERT INTO daily_index_quotes_new
                SELECT index_code,trade_date,open,high,low,close,source_batch_id,
                       source_record_ref,quality_status,quality_reason,created_at
                FROM daily_index_quotes
            """)
            conn.execute("DROP TABLE daily_index_quotes")
            conn.execute(
                "ALTER TABLE daily_index_quotes_new RENAME TO daily_index_quotes"
            )
            rebuilt_tables.add("daily_index_quotes")

        if needs_records:
            conn.execute("""
                CREATE TABLE index_quote_ingestion_records_new (
                    batch_id TEXT NOT NULL REFERENCES index_quote_ingestion_batches(batch_id),
                    index_code TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    source_record_ref TEXT NOT NULL,
                    source_row_json TEXT NOT NULL,
                    ingestion_validation TEXT NOT NULL
                        CHECK(ingestion_validation IN ('PASS','REJECTED')),
                    quality_status TEXT NOT NULL
                        CHECK(quality_status IN ('PENDING_CALENDAR','PENDING_REVIEW','INVALID','VALID')),
                    quality_reason TEXT,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(batch_id,index_code,trade_date)
                )
            """)
            conn.execute("""
                INSERT INTO index_quote_ingestion_records_new
                SELECT batch_id,index_code,trade_date,source_record_ref,source_row_json,
                       ingestion_validation,quality_status,quality_reason,created_at
                FROM index_quote_ingestion_records
            """)
            conn.execute("DROP TABLE index_quote_ingestion_records")
            conn.execute(
                "ALTER TABLE index_quote_ingestion_records_new "
                "RENAME TO index_quote_ingestion_records"
            )
            rebuilt_tables.add("index_quote_ingestion_records")

        for table in rebuilt_tables:
            for statement in saved_objects[table]:
                conn.execute(statement)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS index_quote_batch_reviews (
                review_id TEXT PRIMARY KEY,
                batch_id TEXT NOT NULL
                    REFERENCES index_quote_ingestion_batches(batch_id),
                reviewed_at TEXT NOT NULL,
                previous_batch_quality_status TEXT NOT NULL,
                resulting_batch_quality_status TEXT NOT NULL
                    CHECK(resulting_batch_quality_status IN ('VALID','INVALID','PENDING_REVIEW')),
                source_audit_status TEXT NOT NULL
                    CHECK(source_audit_status IN ('PASS','FAIL','PENDING_REVIEW')),
                report_sha256 TEXT NOT NULL,
                report_json TEXT NOT NULL,
                operator_confirmation TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_index_quote_batch_reviews_no_update
            BEFORE UPDATE ON index_quote_batch_reviews
            BEGIN
                SELECT RAISE(ABORT, 'index quote batch review log is append-only');
            END
        """)
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_index_quote_batch_reviews_no_delete
            BEFORE DELETE ON index_quote_batch_reviews
            BEGIN
                SELECT RAISE(ABORT, 'index quote batch review log is append-only');
            END
        """)

        after = {name: _table_digest(conn, name) for name in protected_tables}
        if before != after:
            raise RuntimeError(
                f"index quote migration content hash mismatch: before={before}, after={after}"
            )
        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise RuntimeError(
                f"index quote migration foreign-key check failed: {fk_errors[:10]}"
            )
        integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity.lower() != "ok":
            raise RuntimeError(f"index quote migration integrity check failed: {integrity}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def upsert_index_master(
    conn: sqlite3.Connection,
    *,
    index_code: str,
    index_name: str,
    market: str,
    source_symbol: str,
    configured_start_date: str,
    enabled: bool = True,
) -> None:
    calendar_code = {"CN": "SSE", "HK": "HKEX"}.get(market)
    if calendar_code is None:
        raise ValueError(f"unsupported index market: {market}")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO index_master
        (index_code,index_name,market,calendar_code,source_id,source_symbol,
         configured_start_date,first_available_date,enabled,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,NULL,?,?,?)
        ON CONFLICT(index_code) DO UPDATE SET
          index_name=excluded.index_name, market=excluded.market,
          calendar_code=excluded.calendar_code, source_id=excluded.source_id,
          source_symbol=excluded.source_symbol,
          configured_start_date=excluded.configured_start_date,
          enabled=excluded.enabled, updated_at=excluded.updated_at""",
        (index_code,index_name,market,calendar_code,SOURCE_ID,source_symbol,
         configured_start_date,int(enabled),now,now),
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


def _quality(record: IndexQuoteRecord) -> tuple[str, str | None]:
    values = {"open": record.open, "high": record.high,
              "low": record.low, "close": record.close}
    normalized: dict[str, float] = {}
    for name, value in values.items():
        if value is None:
            return "INVALID", f"MISSING_{name.upper()}"
        if isinstance(value, bool):
            return "INVALID", f"INVALID_TYPE_{name.upper()}"
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return "INVALID", f"NON_NUMERIC_{name.upper()}"
        if not math.isfinite(number):
            return "INVALID", f"NON_FINITE_{name.upper()}"
        if number <= 0:
            return "INVALID", f"NON_POSITIVE_{name.upper()}"
        normalized[name] = number
    if normalized["high"] < max(normalized["open"], normalized["low"], normalized["close"]):
        return "INVALID", "INVALID_OHLC_HIGH"
    if normalized["low"] > min(normalized["open"], normalized["high"], normalized["close"]):
        return "INVALID", "INVALID_OHLC_LOW"
    return "VALID", None


def _canonical_record(record: IndexQuoteRecord) -> str:
    payload = asdict(record)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def save_index_quote_batch(
    conn: sqlite3.Connection,
    *,
    index_code: str,
    source_symbol: str,
    requested_start: str,
    requested_end: str,
    records: Sequence[IndexQuoteRecord],
    rejections: Sequence[IndexQuoteRejection] = (),
    raw_row_count: int | None = None,
    ingestion_status: str | None = None,
    note: str | None = None,
    error_type: str | None = None,
    error_message: str | None = None,
) -> tuple[str, int]:
    """Atomically persist one index request, accepted rows, and rejections.

    Existing daily values are never overwritten. Conflicting source values are
    retained in the audit record and marked INVALID for manual review.
    """
    for value in (requested_start, requested_end):
        if len(value) != 8 or not value.isascii() or not value.isdigit():
            raise ValueError("requested dates must be YYYYMMDD")
    if requested_start > requested_end:
        raise ValueError("requested_start must not exceed requested_end")
    if conn.execute("SELECT 1 FROM index_master WHERE index_code=?", (index_code,)).fetchone() is None:
        raise ValueError(f"index_code is not registered in index_master: {index_code}")
    if raw_row_count is not None and raw_row_count < len(records) + len(rejections):
        raise ValueError("raw_row_count is smaller than accepted plus rejected rows")

    seen: set[str] = set()
    prepared: list[tuple[IndexQuoteRecord, str, str, str | None, str]] = []
    for record in records:
        if record.index_code != index_code:
            raise ValueError("record index_code does not match batch index_code")
        if record.trade_date in seen:
            raise ValueError(f"duplicate index/date in one batch: {record.trade_date}")
        seen.add(record.trade_date)
        row_json = _canonical_record(record)
        fingerprint = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        status, reason = _quality(record)
        existing = conn.execute(
            "SELECT open,high,low,close FROM daily_index_quotes WHERE index_code=? AND trade_date=?",
            (index_code, record.trade_date),
        ).fetchone()
        values = (record.open, record.high, record.low, record.close)
        if existing is not None and any(
            not _same_number(a, b)
            for a, b in zip(existing, values)
        ):
            status, reason = "INVALID", "SOURCE_DATA_CONFLICT_REQUIRES_REVIEW"
        prepared.append((record, row_json, fingerprint, reason, status))

    rejection_ids = [item.source_row_index for item in rejections]
    if len(rejection_ids) != len(set(rejection_ids)):
        raise ValueError("duplicate source_row_index in rejection list")
    actual_raw = raw_row_count if raw_row_count is not None else len(records) + len(rejections)
    if ingestion_status is None:
        ingestion_status = "PARTIAL" if rejections else ("SUCCESS" if records else "EMPTY")
    if ingestion_status not in INGESTION_STATUSES:
        raise ValueError(f"unsupported ingestion_status: {ingestion_status}")

    batch_id = str(uuid.uuid4())
    fetched_at = datetime.now(timezone.utc).isoformat()
    saved_count = 0
    try:
        conn.execute("BEGIN")
        conn.execute(
            """INSERT INTO index_quote_ingestion_batches
            (batch_id,index_code,source_id,source_endpoint,source_symbol,requested_start,
             requested_end,fetched_at,raw_row_count,persisted_record_count,
             rejected_record_count,ingestion_status,quality_status,note,error_type,error_message)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (batch_id,index_code,SOURCE_ID,SOURCE_ENDPOINT,source_symbol,requested_start,
             requested_end,fetched_at,actual_raw,len(prepared),len(rejections),
             ingestion_status,"PENDING_REVIEW",
             note or "Tencent index OHLC captured; quote quality is pending independent batch review.",
             error_type,error_message),
        )
        for record,row_json,fingerprint,reason,status in prepared:
            conn.execute(
                """INSERT INTO index_quote_ingestion_records
                (batch_id,index_code,trade_date,source_record_ref,source_row_json,
                 ingestion_validation,quality_status,quality_reason,created_at)
                VALUES (?,?,?,?,?,'PASS',?,?,?)""",
                (batch_id,index_code,record.trade_date,fingerprint,row_json,status,reason,fetched_at),
            )
            conn.execute(
                """INSERT INTO daily_index_quotes
                (index_code,trade_date,open,high,low,close,source_batch_id,
                 source_record_ref,quality_status,quality_reason,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(index_code,trade_date) DO NOTHING""",
                (index_code,record.trade_date,record.open,record.high,record.low,
                 record.close,batch_id,fingerprint,status,reason,fetched_at),
            )
            saved_count += 1
        if rejections:
            conn.executemany(
                """INSERT INTO index_quote_ingestion_rejections
                (batch_id,source_row_index,source_row_json,rejection_reason,created_at)
                VALUES (?,?,?,?,?)""",
                [(batch_id,x.source_row_index,x.source_row_json,x.rejection_reason,fetched_at)
                 for x in rejections],
            )
        first_date = min((x.trade_date for x in records), default=None)
        if first_date:
            conn.execute(
                """UPDATE index_master SET
                   first_available_date=CASE
                     WHEN first_available_date IS NULL OR first_available_date>? THEN ?
                     ELSE first_available_date END,
                   updated_at=? WHERE index_code=?""",
                (first_date,first_date,fetched_at,index_code),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return batch_id, saved_count
