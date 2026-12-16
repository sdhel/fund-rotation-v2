"""Calendar-aware chunk planning and conservative quote-ingestion deduplication."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, timedelta
from collections.abc import Iterator


_QUOTE_FIELDS = ("open", "high", "low", "close", "volume", "amount")


def iter_date_chunks(start_date: str, end_date: str, chunk_days: int) -> Iterator[tuple[str, str]]:
    """Yield inclusive, contiguous, non-overlapping calendar-date chunks."""
    if chunk_days < 1:
        raise ValueError("chunk_days must be at least 1")
    start = date.fromisoformat(f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}")
    end = date.fromisoformat(f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}")
    if start > end:
        raise ValueError("end_date must not be before start_date")
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=chunk_days - 1), end)
        yield cursor.strftime("%Y%m%d"), chunk_end.strftime("%Y%m%d")
        cursor = chunk_end + timedelta(days=1)


def _same_number(left: object, right: object) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    try:
        return float(left) == float(right)
    except (TypeError, ValueError, OverflowError):
        return False


def _record_matches_master(row_json: str, source_ref: str, master: tuple[object, ...]) -> bool:
    digest = "sha256:" + hashlib.sha256(row_json.encode("utf-8")).hexdigest()
    if digest != source_ref:
        return False
    try:
        payload = json.loads(row_json)
    except (TypeError, json.JSONDecodeError):
        return False
    if payload.get("code") != master[0] or payload.get("trade_date") != master[1]:
        return False
    return all(
        _same_number(payload.get(field), master[index])
        for index, field in enumerate(_QUOTE_FIELDS, start=2)
    )


def completed_chunk_exists(conn: sqlite3.Connection, code: str, start_date: str, end_date: str) -> bool:
    """Skip only a fully calendar-verified chunk whose every audit copy matches master data."""
    start = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}"
    end = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}"
    versions = conn.execute(
        """SELECT version_id,version_name FROM exchange_calendar_versions
           WHERE exchange='SSE' AND status='VERIFIED'
             AND valid_from<=? AND valid_to>=?""", (start, end),
    ).fetchall()
    if len(versions) != 1:
        return False
    version_id, version_name = versions[0]
    expected_dates = {
        str(row[0]) for row in conn.execute(
            """SELECT calendar_date FROM exchange_calendar_days
               WHERE version_id=? AND is_trading_day=1 AND calendar_date BETWEEN ? AND ?""",
            (version_id, start, end),
        ).fetchall()
    }
    if not expected_dates:
        return False
    candidates = conn.execute(
        """SELECT batch_id,raw_row_count,persisted_record_count,rejected_record_count,
                  ingestion_status,calendar_version,quality_status
           FROM quote_ingestion_batches
           WHERE source_id='akshare.stock_zh_a_hist_tx'
             AND requested_start=? AND requested_end=? AND ingestion_status='SUCCESS'
           ORDER BY fetched_at DESC""", (start_date, end_date),
    ).fetchall()
    for batch in candidates:
        batch_id, raw_count, persisted_count, rejected_count, status, cal_version, batch_quality = batch
        if (status != "SUCCESS" or raw_count != len(expected_dates)
            or persisted_count != len(expected_dates) or rejected_count != 0
            or cal_version != version_name or batch_quality != "CALENDAR_VERIFIED"):
            continue
        batch_rows = conn.execute(
            """SELECT trade_date,ingestion_validation,indicator_quality_status,
                      indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=? AND code=?""",
            (batch_id, code),
        ).fetchall()
        returned_dates = {str(row[0]) for row in batch_rows}
        if (len(batch_rows) != len(expected_dates) or returned_dates != expected_dates
            or any(row[1] != "PASS" or row[2] != "VALID" or row[3] is not None for row in batch_rows)):
            continue
        all_consistent = True
        for trade_date in sorted(expected_dates):
            master = conn.execute(
                """SELECT code,trade_date,open,high,low,close,volume,amount
                   FROM daily_quotes WHERE code=? AND trade_date=?""", (code, trade_date),
            ).fetchone()
            if master is None:
                all_consistent = False
                break
            copies = conn.execute(
                """SELECT source_record_ref,source_row_json,ingestion_validation,
                          indicator_quality_status,indicator_quality_reason
                   FROM quote_ingestion_records WHERE code=? AND trade_date=?""",
                (code, trade_date),
            ).fetchall()
            refs: set[str] = set()
            payloads: set[str] = set()
            for ref, row_json, validation, quality, reason in copies:
                if (validation != "PASS" or quality != "VALID" or reason is not None
                    or not _record_matches_master(str(row_json), str(ref), tuple(master))):
                    all_consistent = False
                    break
                refs.add(str(ref))
                payloads.add(str(row_json))
            if not all_consistent or len(refs) != 1 or len(payloads) != 1:
                all_consistent = False
                break
        if all_consistent:
            return True
    return False
