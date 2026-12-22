"""Date-chunk planning and conservative quote-ingestion deduplication."""
from __future__ import annotations

import hashlib
import json
import math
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
        left_number = float(left)
        right_number = float(right)
        return math.isfinite(left_number) and math.isfinite(right_number) and left_number == right_number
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
    if not isinstance(payload, dict):
        return False
    if payload.get("code") != master[0] or payload.get("trade_date") != master[1]:
        return False
    return all(
        _same_number(payload.get(field), master[index])
        for index, field in enumerate(_QUOTE_FIELDS, start=2)
    )


def completed_chunk_exists(conn: sqlite3.Connection, code: str, start_date: str, end_date: str) -> bool:
    """Skip only a complete, clean batch whose audit copies match master data."""
    start = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}"
    end = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}"
    candidates = conn.execute(
        """SELECT batch_id,raw_row_count,persisted_record_count,rejected_record_count,
                  ingestion_status
           FROM quote_ingestion_batches
           WHERE source_id='akshare.stock_zh_a_hist_tx'
             AND requested_start=? AND requested_end=? AND ingestion_status='SUCCESS'
           ORDER BY fetched_at DESC""", (start_date, end_date),
    ).fetchall()
    for batch in candidates:
        batch_id, raw_count, persisted_count, rejected_count, status = batch
        if (status != "SUCCESS" or persisted_count <= 0 or rejected_count != 0
            or raw_count != persisted_count + rejected_count):
            continue
        batch_rows = conn.execute(
            """SELECT code,trade_date,ingestion_validation,indicator_quality_status,
                      indicator_quality_reason
               FROM quote_ingestion_records WHERE batch_id=?""",
            (batch_id,),
        ).fetchall()
        if (len(batch_rows) != persisted_count
            or any(row[0] != code or not (start <= str(row[1]) <= end)
                   or row[2] != "PASS" or row[3] != "VALID" or row[4] is not None
                   for row in batch_rows)):
            continue
        all_consistent = True
        for row in batch_rows:
            trade_date = str(row[1])
            master = conn.execute(
                """SELECT code,trade_date,open,high,low,close,volume,amount
                   FROM daily_quotes WHERE code=? AND trade_date=?""", (code, trade_date),
            ).fetchone()
            if master is None:
                all_consistent = False
                break
            copies = conn.execute(
                """SELECT r.source_record_ref,r.source_row_json,r.ingestion_validation,
                          r.indicator_quality_status,r.indicator_quality_reason,b.source_id
                   FROM quote_ingestion_records r
                   JOIN quote_ingestion_batches b ON b.batch_id=r.batch_id
                   WHERE r.code=? AND r.trade_date=?""",
                (code, trade_date),
            ).fetchall()
            refs: set[str] = set()
            payloads: set[str] = set()
            for ref, row_json, validation, quality, reason, source_id in copies:
                if (source_id != "akshare.stock_zh_a_hist_tx"
                    or validation != "PASS" or quality != "VALID" or reason is not None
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
