"""Versioned single-source A-share trading-calendar storage and quote validation."""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta, datetime, timezone
from urllib.parse import urlparse


EXCHANGE_HOSTS = {
    "SSE": ("sse.com.cn",),
    "HKEX": ("hkex.com.hk",),
}
CALENDAR_STATUSES = {"PENDING_REVIEW", "VERIFIED", "SUPERSEDED", "REVOKED"}

# One SSE-published calendar is used as the project-wide A-share session calendar.
PROJECT_CALENDAR_SOURCE = "SSE"


@dataclass(frozen=True, slots=True)
class CalendarValidation:
    status: str
    reason: str | None
    exchange: str | None
    version_name: str | None


def initialize_trading_calendar_schema(conn: sqlite3.Connection) -> None:
    """Create versioned calendar tables without modifying existing quote data."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS exchange_calendar_versions (
            version_id TEXT PRIMARY KEY,
            exchange TEXT NOT NULL CHECK (exchange IN ('SSE','HKEX')),
            version_name TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            source_url TEXT NOT NULL,
            source_document_name TEXT NOT NULL,
            source_document_sha256 TEXT NOT NULL,
            imported_at TEXT NOT NULL,
            verified_by TEXT,
            verification_note TEXT,
            revoked_by TEXT,
            revocation_note TEXT,
            revoked_at TEXT,
            status TEXT NOT NULL CHECK (
                status IN ('PENDING_REVIEW','VERIFIED','SUPERSEDED','REVOKED')
            ),
            UNIQUE(exchange, version_name),
            CHECK (valid_from <= valid_to)
        );

        CREATE TABLE IF NOT EXISTS exchange_calendar_days (
            version_id TEXT NOT NULL REFERENCES exchange_calendar_versions(version_id),
            exchange TEXT NOT NULL CHECK (exchange IN ('SSE','SZSE','HKEX')),
            calendar_date TEXT NOT NULL,
            is_trading_day INTEGER NOT NULL CHECK (is_trading_day IN (0,1)),
            PRIMARY KEY(version_id, calendar_date)
        );

        CREATE INDEX IF NOT EXISTS idx_exchange_calendar_lookup
            ON exchange_calendar_days(exchange, calendar_date, version_id);
        CREATE INDEX IF NOT EXISTS idx_exchange_calendar_versions_status
            ON exchange_calendar_versions(exchange, status, valid_from, valid_to);

        CREATE TABLE IF NOT EXISTS exchange_calendar_audit_history (
            history_id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL CHECK (action IN ('SUPERSEDED','REVOKED')),
            version_id TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            previous_quality_status TEXT NOT NULL,
            previous_quality_reason TEXT,
            previous_batch_calendar_version TEXT NOT NULL,
            recorded_at TEXT NOT NULL
        );
        """
    )
    version_columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(exchange_calendar_versions)").fetchall()
    }
    for column, definition in (
        ("revoked_by", "TEXT"),
        ("revocation_note", "TEXT"),
        ("revoked_at", "TEXT"),
    ):
        if column not in version_columns:
            conn.execute(f"ALTER TABLE exchange_calendar_versions ADD COLUMN {column} {definition}")

    columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(etf_master)").fetchall()
    }
    if "exchange" not in columns:
        conn.execute("ALTER TABLE etf_master ADD COLUMN exchange TEXT")
    _migrate_calendar_exchange_constraints(conn)
    _initialize_calendar_source_documents(conn)


def _initialize_calendar_source_documents(conn: sqlite3.Connection) -> None:
    """Create multi-document provenance and backfill legacy primary sources."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS exchange_calendar_source_documents (
            source_document_id TEXT PRIMARY KEY,
            version_id TEXT NOT NULL REFERENCES exchange_calendar_versions(version_id),
            document_type TEXT NOT NULL CHECK (document_type IN (
                'PRIMARY_CALENDAR_SOURCE','ANNUAL_CALENDAR',
                'SUPPLEMENTAL_NOTICE','INDEX_FEED_ARRANGEMENT','OTHER'
            )),
            document_year INTEGER CHECK (
                document_year IS NULL OR document_year BETWEEN 1900 AND 2200
            ),
            source_url TEXT NOT NULL,
            source_document_name TEXT NOT NULL,
            source_document_sha256 TEXT NOT NULL,
            imported_at TEXT NOT NULL,
            notes TEXT,
            UNIQUE(version_id, source_document_sha256)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_calendar_source_documents_version
        ON exchange_calendar_source_documents(version_id, document_year, document_type)
    """)
    legacy_rows = conn.execute("""
        SELECT version_id, source_url, source_document_name,
               source_document_sha256, imported_at
        FROM exchange_calendar_versions
    """).fetchall()
    for version_id, source_url, name, digest, imported_at in legacy_rows:
        document_id = hashlib.sha256(
            f"{version_id}|{str(digest).lower()}".encode("utf-8")
        ).hexdigest()
        conn.execute("""
            INSERT OR IGNORE INTO exchange_calendar_source_documents
            (source_document_id,version_id,document_type,document_year,source_url,
             source_document_name,source_document_sha256,imported_at,notes)
            VALUES (?,?,'PRIMARY_CALENDAR_SOURCE',NULL,?,?,?,?,?)
        """, (document_id, version_id, source_url, name, digest, imported_at,
              "Backfilled from the legacy calendar-version primary source fields."))


def _migrate_calendar_exchange_constraints(conn: sqlite3.Connection) -> None:
    """Rebuild legacy calendar tables to allow exactly SSE and HKEX.

    Existing SZSE rows are never silently discarded: they stop the migration.
    All row counts and foreign keys are checked before the transaction commits.
    """
    versions_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='exchange_calendar_versions'"
    ).fetchone()
    days_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='exchange_calendar_days'"
    ).fetchone()
    if versions_sql_row is None or days_sql_row is None:
        return

    versions_sql = str(versions_sql_row[0] or "")
    days_sql = str(days_sql_row[0] or "")
    needs_rebuild = "'SZSE'" in versions_sql or "'SZSE'" in days_sql
    if not needs_rebuild:
        return

    szse_versions = int(conn.execute(
        "SELECT COUNT(*) FROM exchange_calendar_versions WHERE exchange='SZSE'"
    ).fetchone()[0])
    szse_days = int(conn.execute(
        "SELECT COUNT(*) FROM exchange_calendar_days WHERE exchange='SZSE'"
    ).fetchone()[0])
    if szse_versions or szse_days:
        raise RuntimeError(
            "SSE/HKEX calendar migration stopped: legacy SZSE calendar data exists "
            f"(versions={szse_versions}, days={szse_days}); export and resolve it explicitly."
        )

    before_versions = int(conn.execute(
        "SELECT COUNT(*) FROM exchange_calendar_versions"
    ).fetchone()[0])
    before_days = int(conn.execute(
        "SELECT COUNT(*) FROM exchange_calendar_days"
    ).fetchone()[0])

    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            CREATE TABLE exchange_calendar_versions_new (
                version_id TEXT PRIMARY KEY,
                exchange TEXT NOT NULL CHECK (exchange IN ('SSE','HKEX')),
                version_name TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                source_url TEXT NOT NULL,
                source_document_name TEXT NOT NULL,
                source_document_sha256 TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                verified_by TEXT,
                verification_note TEXT,
                revoked_by TEXT,
                revocation_note TEXT,
                revoked_at TEXT,
                status TEXT NOT NULL CHECK (status IN ('PENDING_REVIEW','VERIFIED','SUPERSEDED','REVOKED')),
                UNIQUE(exchange, version_name),
                CHECK (valid_from <= valid_to)
            )
        """)
        conn.execute("""
            INSERT INTO exchange_calendar_versions_new
            SELECT version_id,exchange,version_name,valid_from,valid_to,source_url,
                   source_document_name,source_document_sha256,imported_at,
                   verified_by,verification_note,revoked_by,revocation_note,revoked_at,status
            FROM exchange_calendar_versions
        """)
        conn.execute("""
            CREATE TABLE exchange_calendar_days_new (
                version_id TEXT NOT NULL REFERENCES exchange_calendar_versions_new(version_id),
                exchange TEXT NOT NULL CHECK (exchange IN ('SSE','HKEX')),
                calendar_date TEXT NOT NULL,
                is_trading_day INTEGER NOT NULL CHECK (is_trading_day IN (0,1)),
                PRIMARY KEY(version_id,calendar_date)
            )
        """)
        conn.execute("""
            INSERT INTO exchange_calendar_days_new
            SELECT version_id,exchange,calendar_date,is_trading_day FROM exchange_calendar_days
        """)
        conn.execute("DROP TABLE exchange_calendar_days")
        conn.execute("DROP TABLE exchange_calendar_versions")
        conn.execute("ALTER TABLE exchange_calendar_versions_new RENAME TO exchange_calendar_versions")
        conn.execute("ALTER TABLE exchange_calendar_days_new RENAME TO exchange_calendar_days")
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_exchange_calendar_lookup
            ON exchange_calendar_days(exchange,calendar_date,version_id)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_exchange_calendar_versions_status
            ON exchange_calendar_versions(exchange,status,valid_from,valid_to)
        """)
        after_versions = int(conn.execute(
            "SELECT COUNT(*) FROM exchange_calendar_versions"
        ).fetchone()[0])
        after_days = int(conn.execute(
            "SELECT COUNT(*) FROM exchange_calendar_days"
        ).fetchone()[0])
        if (before_versions, before_days) != (after_versions, after_days):
            raise RuntimeError(
                "calendar migration row-count mismatch: "
                f"before={(before_versions, before_days)}, after={(after_versions, after_days)}"
            )
        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise RuntimeError(f"calendar migration foreign-key check failed: {fk_errors[:10]}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def _official_url(exchange: str, source_url: str) -> bool:
    hosts = EXCHANGE_HOSTS.get(exchange)
    if not hosts:
        return False
    parsed = urlparse(source_url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == item or host.endswith("." + item) for item in hosts)


def import_official_calendar(
    conn: sqlite3.Connection,
    *,
    exchange: str,
    version_name: str,
    valid_from: str,
    valid_to: str,
    source_url: str,
    source_document_name: str,
    source_document_sha256: str,
    days: list[tuple[str, bool]],
    verified_by: str | None = None,
    verification_note: str | None = None,
    source_documents: list[dict[str, object]] | None = None,
) -> str:
    """Import a complete daily calendar derived from an official exchange document.

    The caller must compute SHA-256 from every downloaded official document.
    The primary source is always recorded; supporting annual notices and feed
    arrangements may be supplied through source_documents. A calendar is VERIFIED
    only when an operator supplies a reviewer and note. Every date in range must
    be present; weekends/holidays must be explicitly represented as False.
    """
    if exchange not in EXCHANGE_HOSTS:
        raise ValueError("exchange must be SSE or HKEX")
    if not _official_url(exchange, source_url):
        raise ValueError(f"source_url must use the official {exchange} domain")
    start = date.fromisoformat(valid_from)
    end = date.fromisoformat(valid_to)
    if start > end:
        raise ValueError("valid_from must not be after valid_to")
    if len(source_document_sha256) != 64 or any(
        c not in "0123456789abcdef" for c in source_document_sha256.lower()
    ):
        raise ValueError("source_document_sha256 must be a 64-character SHA-256 hex digest")
    if not source_document_name.strip():
        raise ValueError("source_document_name is required")
    if not version_name.strip():
        raise ValueError("version_name is required")
    if (verified_by is None) != (verification_note is None):
        raise ValueError("verified_by and verification_note must be supplied together")
    if verified_by is not None and (
        not verified_by.strip() or not verification_note or not verification_note.strip()
    ):
        raise ValueError("verified_by and verification_note must be non-empty")

    source_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='exchange_calendar_source_documents'"
    ).fetchone()
    if source_table is None:
        raise RuntimeError("initialize_trading_calendar_schema must run before calendar import")
    evidence_documents: list[dict[str, object]] = [{
        "document_type": "PRIMARY_CALENDAR_SOURCE",
        "document_year": None,
        "source_url": source_url,
        "source_document_name": source_document_name,
        "source_document_sha256": source_document_sha256.lower(),
        "notes": "Primary source document supplied to the calendar import command.",
    }]
    allowed_document_types = {
        "ANNUAL_CALENDAR", "SUPPLEMENTAL_NOTICE",
        "INDEX_FEED_ARRANGEMENT", "OTHER",
    }
    for item in source_documents or []:
        if not isinstance(item, dict):
            raise ValueError("each source document must be a mapping")
        doc_type = str(item.get("document_type", "")).strip().upper()
        doc_url = str(item.get("source_url", "")).strip()
        doc_name = str(item.get("source_document_name", "")).strip()
        digest = str(item.get("source_document_sha256", "")).strip().lower()
        if doc_type not in allowed_document_types:
            raise ValueError(f"unsupported source document type: {doc_type}")
        if not _official_url(exchange, doc_url):
            raise ValueError(f"source document URL must use the official {exchange} domain: {doc_url}")
        if not doc_name:
            raise ValueError("source_document_name is required for every source document")
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError(f"invalid SHA-256 for source document: {doc_name}")
        raw_year = item.get("document_year")
        try:
            doc_year = None if raw_year in (None, "") else int(raw_year)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid document_year for {doc_name}") from exc
        if doc_year is not None and not 1900 <= doc_year <= 2200:
            raise ValueError(f"document_year out of range for {doc_name}")
        evidence_documents.append({
            "document_type": doc_type,
            "document_year": doc_year,
            "source_url": doc_url,
            "source_document_name": doc_name,
            "source_document_sha256": digest,
            "notes": str(item.get("notes") or "").strip() or None,
        })

    seen_hashes: set[str] = set()
    for item in evidence_documents:
        digest = str(item["source_document_sha256"])
        if digest in seen_hashes:
            raise ValueError(f"duplicate source document SHA-256 in calendar import: {digest}")
        seen_hashes.add(digest)

    normalized: dict[str, int] = {}
    for raw_day, is_open in days:
        parsed = date.fromisoformat(raw_day)
        if parsed.isoformat() != raw_day:
            raise ValueError(f"calendar date must use canonical YYYY-MM-DD format: {raw_day}")
        if not isinstance(is_open, bool):
            raise ValueError(f"is_trading_day must be bool for {raw_day}")
        if parsed < start or parsed > end:
            raise ValueError(f"calendar date outside declared range: {raw_day}")
        if raw_day in normalized:
            raise ValueError(f"duplicate calendar date: {raw_day}")
        normalized[raw_day] = int(is_open)

    expected_count = (end - start).days + 1
    if len(normalized) != expected_count:
        raise ValueError(
            f"calendar must contain every date in range: expected {expected_count}, got {len(normalized)}"
        )
    cursor = start
    while cursor <= end:
        key = cursor.isoformat()
        if key not in normalized:
            raise ValueError(f"calendar date missing: {key}")
        cursor += timedelta(days=1)

    status = "VERIFIED" if verified_by else "PENDING_REVIEW"
    version_id = hashlib.sha256(
        f"{exchange}|{version_name}|{source_document_sha256}".encode("utf-8")
    ).hexdigest()
    imported_at = datetime.now(timezone.utc).isoformat()

    conn.execute("BEGIN")
    try:
        if status == "VERIFIED":
            overlapping = conn.execute(
                """SELECT version_name,valid_from,valid_to
                   FROM exchange_calendar_versions
                   WHERE exchange=? AND status='VERIFIED'
                     AND NOT (valid_to < ? OR valid_from > ?)""",
                (exchange, valid_from, valid_to),
            ).fetchall()
            # Replacing only part of an existing verified range would supersede
            # dates that the new version does not cover. Require a merged,
            # complete replacement range instead of silently creating a gap.
            for old_name, old_from, old_to in overlapping:
                if valid_from > str(old_from) or valid_to < str(old_to):
                    raise ValueError(
                        "verified calendar replacement must fully cover the existing "
                        f"verified version {old_name} ({old_from}..{old_to}); "
                        "import a merged complete range"
                    )
        conn.execute(
            """INSERT INTO exchange_calendar_versions
            (version_id,exchange,version_name,valid_from,valid_to,source_url,
             source_document_name,source_document_sha256,imported_at,
             verified_by,verification_note,status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                version_id, exchange, version_name, valid_from, valid_to, source_url,
                source_document_name, source_document_sha256.lower(), imported_at,
                verified_by, verification_note, status,
            ),
        )
        for document in evidence_documents:
            document_digest = str(document["source_document_sha256"])
            document_id = hashlib.sha256(
                f"{version_id}|{document_digest}".encode("utf-8")
            ).hexdigest()
            conn.execute(
                """INSERT INTO exchange_calendar_source_documents
                   (source_document_id,version_id,document_type,document_year,source_url,
                    source_document_name,source_document_sha256,imported_at,notes)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (document_id, version_id, document["document_type"],
                 document["document_year"], document["source_url"],
                 document["source_document_name"], document_digest, imported_at,
                 document["notes"]),
            )
        conn.executemany(
            """INSERT INTO exchange_calendar_days
            (version_id,exchange,calendar_date,is_trading_day)
            VALUES (?,?,?,?)""",
            [(version_id, exchange, day, is_open) for day, is_open in sorted(normalized.items())],
        )
        if status == "VERIFIED":
            replaced = conn.execute(
                """SELECT version_id,version_name
                   FROM exchange_calendar_versions
                   WHERE exchange=? AND version_id<>? AND status='VERIFIED'
                     AND NOT (valid_to < ? OR valid_from > ?)""",
                (exchange, version_id, valid_from, valid_to),
            ).fetchall()
            for old_version_id, old_version_name in replaced:
                _invalidate_calendar_audits(
                    conn, str(old_version_id), str(old_version_name), "SUPERSEDED"
                )
            conn.execute(
                """UPDATE exchange_calendar_versions
                   SET status='SUPERSEDED'
                   WHERE exchange=? AND version_id<>? AND status='VERIFIED'
                     AND NOT (valid_to < ? OR valid_from > ?)""",
                (exchange, version_id, valid_from, valid_to),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return version_id




def verify_calendar_version(
    conn: sqlite3.Connection, *, exchange: str, version_name: str,
    verified_by: str, verification_note: str,
) -> str:
    """Verify an imported pending calendar after checking its source and full date coverage.

    This operation changes only the calendar version metadata. It does not
    update quote-ingestion quality decisions; those require a separate,
    explicit validation step.
    """
    if exchange not in EXCHANGE_HOSTS:
        raise ValueError("exchange must be SSE or HKEX")
    if not verified_by.strip() or not verification_note.strip():
        raise ValueError("verified_by and verification_note are required")
    row = conn.execute(
        """SELECT version_id,valid_from,valid_to,source_url,source_document_sha256,status
           FROM exchange_calendar_versions
           WHERE exchange=? AND version_name=?""",
        (exchange, version_name),
    ).fetchone()
    if row is None:
        raise ValueError("calendar version not found")
    version_id, valid_from, valid_to, source_url, digest, status = row
    if status != "PENDING_REVIEW":
        raise ValueError(f"calendar version must be PENDING_REVIEW, got {status}")
    if not _official_url(exchange, str(source_url)):
        raise ValueError("calendar source URL is not an approved official domain")
    digest_text = str(digest).lower()
    if len(digest_text) != 64 or any(c not in "0123456789abcdef" for c in digest_text):
        raise ValueError("stored source document SHA-256 is invalid")

    source_rows = conn.execute(
        """SELECT document_type,source_url,source_document_sha256
           FROM exchange_calendar_source_documents WHERE version_id=?""",
        (version_id,),
    ).fetchall()
    if not source_rows or not any(str(row[0]) == "PRIMARY_CALENDAR_SOURCE" for row in source_rows):
        raise ValueError("calendar version has no registered primary source document")
    for document_type, document_url, document_digest in source_rows:
        if not _official_url(exchange, str(document_url)):
            raise ValueError(f"registered {document_type} source URL is not official")
        digest_value = str(document_digest).lower()
        if len(digest_value) != 64 or any(ch not in "0123456789abcdef" for ch in digest_value):
            raise ValueError(f"registered {document_type} source SHA-256 is invalid")

    start = date.fromisoformat(str(valid_from))
    end = date.fromisoformat(str(valid_to))
    expected = (end - start).days + 1
    day_rows = conn.execute(
        """SELECT calendar_date,is_trading_day
           FROM exchange_calendar_days
           WHERE version_id=? ORDER BY calendar_date""",
        (version_id,),
    ).fetchall()
    if len(day_rows) != expected:
        raise ValueError(f"calendar coverage mismatch: expected {expected}, got {len(day_rows)}")
    cursor = start
    for calendar_date, is_trading_day in day_rows:
        if str(calendar_date) != cursor.isoformat():
            raise ValueError(f"calendar date gap or disorder at {cursor.isoformat()}")
        if int(is_trading_day) not in (0, 1):
            raise ValueError(f"invalid trading-day flag at {calendar_date}")
        cursor += timedelta(days=1)
    if cursor != end + timedelta(days=1):
        raise ValueError("calendar does not cover the declared end date")

    conn.execute("BEGIN")
    try:
        conn.execute(
            """UPDATE exchange_calendar_versions
               SET status='VERIFIED',verified_by=?,verification_note=?
               WHERE version_id=? AND status='PENDING_REVIEW'""",
            (verified_by.strip(), verification_note.strip(), version_id),
        )
        if conn.execute("SELECT changes()").fetchone()[0] != 1:
            raise ValueError("calendar status changed during verification")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return str(version_id)


def _invalidate_calendar_audits(
    conn: sqlite3.Connection, version_id: str, version_name: str, action: str,
) -> int:
    """Snapshot prior decisions, then return affected quote audits to pending."""
    required = {"quote_ingestion_records", "quote_ingestion_batches"}
    index_required = {"index_quote_ingestion_records", "index_quote_ingestion_batches"}
    present = {
        str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if not required.issubset(present) and not index_required.issubset(present):
        return 0
    rows = []
    if required.issubset(present):
        rows = conn.execute(
            """SELECT r.batch_id,r.code,r.trade_date,r.indicator_quality_status,
                      r.indicator_quality_reason,b.calendar_version
               FROM quote_ingestion_records r
               JOIN quote_ingestion_batches b ON b.batch_id=r.batch_id
               WHERE b.calendar_version=?""", (version_name,)
        ).fetchall()
    now = datetime.now(timezone.utc).isoformat()
    affected = 0
    for batch_id, code, trade_date, quality, reason, batch_version in rows:
        conn.execute(
            """INSERT INTO exchange_calendar_audit_history
               (action,version_id,batch_id,code,trade_date,previous_quality_status,
                previous_quality_reason,previous_batch_calendar_version,recorded_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (action, version_id, batch_id, code, trade_date, quality, reason, batch_version, now),
        )
        reset_calendar_decision = str(quality) != "INVALID" or str(reason) == "DATE_NOT_EXCHANGE_TRADING_DAY"
        next_status = "PENDING_CALENDAR" if reset_calendar_decision else "INVALID"
        next_reason = f"CALENDAR_VERSION_{action}" if reset_calendar_decision else reason
        conn.execute(
            """UPDATE quote_ingestion_records SET indicator_quality_status=?,
               indicator_quality_reason=? WHERE batch_id=? AND code=? AND trade_date=?""",
            (next_status, next_reason, batch_id, code, trade_date),
        )
        conn.execute(
            "UPDATE quote_ingestion_batches SET quality_status='PENDING_CALENDAR' WHERE batch_id=?",
            (batch_id,),
        )
        affected += 1
    if index_required.issubset(present):
        index_rows = conn.execute(
            """SELECT r.batch_id,r.index_code,r.trade_date,r.quality_status,r.quality_reason,
                      COALESCE(b.calendar_version,'UNVERIFIED')
               FROM index_quote_ingestion_records r
               JOIN index_quote_ingestion_batches b ON b.batch_id=r.batch_id
               WHERE b.calendar_version=?""", (version_name,)
        ).fetchall()
        for batch_id, code, trade_date, quality, reason, batch_version in index_rows:
            conn.execute(
                """INSERT INTO exchange_calendar_audit_history
                   (action,version_id,batch_id,code,trade_date,previous_quality_status,
                    previous_quality_reason,previous_batch_calendar_version,recorded_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (action, version_id, batch_id, code, trade_date, quality, reason, batch_version, now),
            )
            reset_calendar_decision = str(quality) != "INVALID" or str(reason) == "DATE_NOT_EXCHANGE_TRADING_DAY"
            next_status = "PENDING_CALENDAR" if reset_calendar_decision else "INVALID"
            next_reason = f"CALENDAR_VERSION_{action}" if reset_calendar_decision else reason
            conn.execute(
                """UPDATE index_quote_ingestion_records SET quality_status=?,quality_reason=?
                   WHERE batch_id=? AND index_code=? AND trade_date=?""",
                (next_status, next_reason, batch_id, code, trade_date),
            )
            conn.execute(
                "UPDATE index_quote_ingestion_batches SET quality_status='PENDING_CALENDAR' WHERE batch_id=?",
                (batch_id,),
            )
            affected += 1
        if index_rows:
            for code, trade_date in sorted({(str(row[1]), str(row[2])) for row in index_rows}):
                statuses = conn.execute(
                    """SELECT quality_status,quality_reason FROM index_quote_ingestion_records
                       WHERE index_code=? AND trade_date=?""", (code, trade_date)
                ).fetchall()
                if any(str(row[0]) == "INVALID" for row in statuses):
                    main_status = "INVALID"
                    main_reason = next((str(row[1]) for row in statuses
                                        if str(row[0]) == "INVALID" and row[1]),
                                       "INDEX_SOURCE_OR_CALENDAR_INVALID")
                elif any(str(row[0]) != "VALID" for row in statuses):
                    main_status, main_reason = "PENDING_CALENDAR", f"CALENDAR_VERSION_{action}"
                else:
                    main_status, main_reason = "VALID", None
                conn.execute(
                    """UPDATE daily_index_quotes SET quality_status=?,quality_reason=?
                       WHERE index_code=? AND trade_date=?""",
                    (main_status, main_reason, code, trade_date),
                )
    return affected


def revoke_calendar_version(
    conn: sqlite3.Connection, *, exchange: str, version_name: str,
    revoked_by: str, revocation_note: str,
) -> int:
    """Revoke one calendar version and invalidate every quote decision based on it.

    Prior quote-quality decisions are copied to exchange_calendar_audit_history
    before current audit rows are returned to PENDING_CALENDAR.
    """
    if exchange not in EXCHANGE_HOSTS:
        raise ValueError("exchange must be SSE or HKEX")
    if not revoked_by.strip() or not revocation_note.strip():
        raise ValueError("revoked_by and revocation_note are required")
    row = conn.execute(
        """SELECT version_id,status FROM exchange_calendar_versions
           WHERE exchange=? AND version_name=?""",
        (exchange, version_name),
    ).fetchone()
    if row is None:
        raise ValueError("calendar version not found")
    version_id, status = str(row[0]), str(row[1])
    if status == "REVOKED":
        raise ValueError("calendar version is already revoked")

    conn.execute("BEGIN")
    try:
        affected = _invalidate_calendar_audits(conn, version_id, version_name, "REVOKED")
        conn.execute(
            """UPDATE exchange_calendar_versions
               SET status='REVOKED',revoked_by=?,revocation_note=?,revoked_at=?
               WHERE version_id=?""",
            (revoked_by.strip(), revocation_note.strip(),
             datetime.now(timezone.utc).isoformat(), version_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return affected

def validate_quote_calendar(
    conn: sqlite3.Connection, code: str, trade_date: str
) -> CalendarValidation:
    """Validate an ETF or index date against its mapped official calendar."""
    table_names = {str(row[0]) for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    index_row = None
    if "index_master" in table_names:
        master_columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(index_master)").fetchall()
        }
        if "calendar_code" not in master_columns:
            return CalendarValidation(
                "PENDING_CALENDAR", "INDEX_CALENDAR_CODE_NOT_CONFIGURED", None, None
            )
        index_row = conn.execute(
            "SELECT market,calendar_code FROM index_master WHERE index_code=?", (code,)
        ).fetchone()
    if index_row is not None:
        market, raw_calendar_code = str(index_row[0]), index_row[1]
        expected_calendar = {"CN": PROJECT_CALENDAR_SOURCE, "HK": "HKEX"}.get(market)
        if expected_calendar is None:
            return CalendarValidation("PENDING_CALENDAR", "INDEX_MARKET_NOT_CONFIGURED", None, None)
        if raw_calendar_code not in EXCHANGE_HOSTS:
            return CalendarValidation(
                "PENDING_CALENDAR", "INDEX_CALENDAR_CODE_NOT_CONFIGURED", None, None
            )
        calendar_source = str(raw_calendar_code)
        if calendar_source != expected_calendar:
            return CalendarValidation(
                "PENDING_CALENDAR", "INDEX_CALENDAR_CODE_MISMATCH", calendar_source, None
            )
    else:
        row = conn.execute("SELECT exchange FROM etf_master WHERE code=?", (code,)).fetchone()
        if row is None:
            return CalendarValidation("PENDING_CALENDAR", "ETF_NOT_CONFIGURED", None, None)
        # Every A-share ETF uses the single project-wide SSE calendar,
        # regardless of the listing venue recorded on etf_master.
        calendar_source = PROJECT_CALENDAR_SOURCE

    versions = conn.execute(
        """SELECT version_id,version_name FROM exchange_calendar_versions
           WHERE exchange=? AND status='VERIFIED' AND valid_from<=? AND valid_to>=?
           ORDER BY imported_at DESC""", (calendar_source, trade_date, trade_date)
    ).fetchall()
    if not versions:
        return CalendarValidation("PENDING_CALENDAR", "OFFICIAL_CALENDAR_NOT_AVAILABLE", calendar_source, None)
    if len(versions) != 1:
        return CalendarValidation("PENDING_CALENDAR", "CALENDAR_VERSION_AMBIGUOUS", calendar_source, None)
    version_id, version_name = str(versions[0][0]), str(versions[0][1])
    day = conn.execute(
        "SELECT is_trading_day FROM exchange_calendar_days WHERE version_id=? AND calendar_date=?",
        (version_id, trade_date),
    ).fetchone()
    if day is None:
        return CalendarValidation("PENDING_CALENDAR", "CALENDAR_DATE_MISSING", calendar_source, version_name)
    if int(day[0]) == 0:
        return CalendarValidation("INVALID", "DATE_NOT_EXCHANGE_TRADING_DAY", calendar_source, version_name)
    return CalendarValidation("VALID", None, calendar_source, version_name)


def validate_and_update_quote_audit(
    conn: sqlite3.Connection, code: str, trade_date: str
) -> CalendarValidation:
    """Update all ETF or index audit copies and the corresponding quote master row."""
    result = validate_quote_calendar(conn, code, trade_date)
    present = {str(r[0]) for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    etf_audits = []
    index_audits = []
    if "quote_ingestion_records" in present:
        etf_audits = conn.execute(
            """SELECT batch_id,ingestion_validation,indicator_quality_status,indicator_quality_reason
               FROM quote_ingestion_records WHERE code=? AND trade_date=?""", (code, trade_date)
        ).fetchall()
    if "index_quote_ingestion_records" in present:
        index_audits = conn.execute(
            """SELECT batch_id,ingestion_validation,quality_status,quality_reason
               FROM index_quote_ingestion_records WHERE index_code=? AND trade_date=?""",
            (code, trade_date)
        ).fetchall()
    if not etf_audits and not index_audits:
        return result

    conn.execute("BEGIN")
    try:
        for batch_id, ingestion_status, current_status, current_reason in etf_audits:
            if ingestion_status != "PASS" or current_status == "INVALID":
                final_status, final_reason = "INVALID", current_reason or "INGESTION_VALIDATION_FAILED"
            else:
                final_status, final_reason = result.status, result.reason
            conn.execute(
                """UPDATE quote_ingestion_records SET indicator_quality_status=?,indicator_quality_reason=?
                   WHERE batch_id=? AND code=? AND trade_date=?""",
                (final_status, final_reason, batch_id, code, trade_date)
            )
            remaining = conn.execute(
                "SELECT COUNT(*) FROM quote_ingestion_records WHERE batch_id=? AND indicator_quality_status<>'VALID'",
                (batch_id,)
            ).fetchone()[0]
            conn.execute(
                "UPDATE quote_ingestion_batches SET calendar_version=?,quality_status=? WHERE batch_id=?",
                (result.version_name or "UNVERIFIED",
                 "CALENDAR_VERIFIED" if remaining == 0 else "PENDING_CALENDAR", batch_id)
            )

        for batch_id, ingestion_status, current_status, current_reason in index_audits:
            if ingestion_status != "PASS" or current_status == "INVALID":
                final_status, final_reason = "INVALID", current_reason or "INGESTION_VALIDATION_FAILED"
            else:
                final_status, final_reason = result.status, result.reason
            conn.execute(
                """UPDATE index_quote_ingestion_records SET quality_status=?,quality_reason=?
                   WHERE batch_id=? AND index_code=? AND trade_date=?""",
                (final_status, final_reason, batch_id, code, trade_date)
            )
            remaining = conn.execute(
                "SELECT COUNT(*) FROM index_quote_ingestion_records WHERE batch_id=? AND quality_status<>'VALID'",
                (batch_id,)
            ).fetchone()[0]
            conn.execute(
                "UPDATE index_quote_ingestion_batches SET calendar_version=?,quality_status=? WHERE batch_id=?",
                (result.version_name or "UNVERIFIED",
                 "CALENDAR_VERIFIED" if remaining == 0 else "PENDING_CALENDAR", batch_id)
            )

        if index_audits:
            statuses = conn.execute(
                "SELECT quality_status,quality_reason FROM index_quote_ingestion_records WHERE index_code=? AND trade_date=?",
                (code, trade_date)
            ).fetchall()
            if any(str(row[0]) == "INVALID" for row in statuses):
                main_status = "INVALID"
                main_reason = next((str(row[1]) for row in statuses if str(row[0]) == "INVALID" and row[1]),
                                   "INDEX_SOURCE_OR_CALENDAR_INVALID")
            elif any(str(row[0]) != "VALID" for row in statuses):
                main_status, main_reason = "PENDING_CALENDAR", result.reason or "INDEX_AUDIT_NOT_FULLY_VERIFIED"
            else:
                main_status, main_reason = "VALID", None
            conn.execute(
                "UPDATE daily_index_quotes SET quality_status=?,quality_reason=? WHERE index_code=? AND trade_date=?",
                (main_status, main_reason, code, trade_date)
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return result
