"""Calendar-aware chunk planning and safe resume checks for quote backfills."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from collections.abc import Iterator


def iter_date_chunks(
    start_date: str, end_date: str, chunk_days: int
) -> Iterator[tuple[str, str]]:
    """Yield inclusive, contiguous, non-overlapping calendar-date chunks."""
    if chunk_days < 1:
        raise ValueError("chunk_days must be at least 1")
    start = date.fromisoformat(
        f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}"
    )
    end = date.fromisoformat(
        f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}"
    )
    if start > end:
        raise ValueError("end_date must not be before start_date")
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=chunk_days - 1), end)
        yield cursor.strftime("%Y%m%d"), chunk_end.strftime("%Y%m%d")
        cursor = chunk_end + timedelta(days=1)


def completed_chunk_exists(
    conn: sqlite3.Connection, code: str, start_date: str, end_date: str
) -> bool:
    """Return true only if a successful batch covers every expected session.

    A single verified project calendar must cover the entire chunk. The matching
    batch must be SUCCESS, have no rejected rows, and contain exactly one
    normalized quote record for each expected trading date. This is read-only.
    """
    start = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}"
    end = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}"
    versions = conn.execute(
        """SELECT version_id FROM exchange_calendar_versions
           WHERE exchange='SSE' AND status='VERIFIED'
             AND valid_from<=? AND valid_to>=?""",
        (start, end),
    ).fetchall()
    if len(versions) != 1:
        return False

    version_id = str(versions[0][0])
    expected_dates = {
        str(row[0]) for row in conn.execute(
            """SELECT calendar_date FROM exchange_calendar_days
               WHERE version_id=? AND is_trading_day=1
                 AND calendar_date BETWEEN ? AND ?""",
            (version_id, start, end),
        ).fetchall()
    }
    if not expected_dates:
        return False

    candidates = conn.execute(
        """SELECT batch_id,raw_row_count,persisted_record_count,
                  rejected_record_count,ingestion_status
           FROM quote_ingestion_batches
           WHERE source_id='akshare.stock_zh_a_hist_tx'
             AND requested_start=? AND requested_end=?
             AND ingestion_status='SUCCESS'
           ORDER BY fetched_at DESC""",
        (start_date, end_date),
    ).fetchall()
    for batch_id, raw_count, persisted_count, rejected_count, status in candidates:
        if status != "SUCCESS" or raw_count != len(expected_dates):
            continue
        if persisted_count != len(expected_dates) or rejected_count != 0:
            continue
        rows = conn.execute(
            """SELECT trade_date,ingestion_validation,indicator_quality_status
               FROM quote_ingestion_records
               WHERE batch_id=? AND code=?""",
            (batch_id, code),
        ).fetchall()
        returned_dates = {str(row[0]) for row in rows}
        rows_are_usable = all(
            row[1] == "PASS" and row[2] in {"PENDING_CALENDAR", "VALID"}
            for row in rows
        )
        if (
            len(rows) == len(expected_dates)
            and returned_dates == expected_dates
            and rows_are_usable
        ):
            return True
    return False
