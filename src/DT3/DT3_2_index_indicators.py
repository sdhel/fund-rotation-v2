"""Database-enforced INDEX technical-indicator entry point.

The caller supplies only the run identity and an explicit parameter object.
OHLC bars, source references, quality decisions, and exchange sessions are
loaded and verified from the database; no caller-provided bars or flags enter.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, timedelta
from typing import Sequence

from src.DT1.DT1_0.index_quote_audit import SOURCE_ID
from src.DT2.DT2_2_trading_calendar.calendar import validate_quote_calendar
from src.DT3.DT3_1_indicators.core import OHLCBar
from src.DT3.DT3_1_indicators.repository import (
    IndicatorRun,
    save_indicator_batch,
)
from src.DT3.DT3_1_indicators.runner import (
    IndexTechnicalConfig,
    IndexTechnicalInput,
    _calculate_index_technical_batch_unchecked,
)

_PRICE_FIELDS = ("open", "high", "low", "close")
_ALLOWED_BATCH_STATUSES = {"SUCCESS", "PARTIAL"}


def _same_number(left: object, right: object) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    try:
        return float(left) == float(right)
    except (TypeError, ValueError, OverflowError):
        return False


def _verified_index_source_ref(
    conn: sqlite3.Connection,
    *,
    index_code: str,
    trade_date: str,
    quote_row: Sequence[object],
    expected_source_symbol: str,
    calendar_version: str,
) -> str | None:
    """Verify every audit copy, its batch, its hash, and the master quote row."""
    audits = conn.execute(
        """SELECT r.batch_id,r.source_record_ref,r.source_row_json,
                  r.ingestion_validation,r.quality_status,r.quality_reason,
                  b.source_id,b.source_symbol,b.ingestion_status,b.quality_status,
                  b.calendar_version
           FROM index_quote_ingestion_records r
           JOIN index_quote_ingestion_batches b ON b.batch_id=r.batch_id
           WHERE r.index_code=? AND r.trade_date=?
           ORDER BY r.created_at,r.batch_id""",
        (index_code, trade_date),
    ).fetchall()
    if not audits:
        return None

    refs: set[str] = set()
    normalized_rows: set[str] = set()
    main_batch_ref: str | None = None
    main_batch_id = str(quote_row[6])
    main_ref = str(quote_row[7])

    for (
        batch_id, source_ref, row_json, ingestion_validation, row_status,
        row_reason, source_id, source_symbol, ingestion_status, batch_quality,
        batch_calendar_version,
    ) in audits:
        if ingestion_validation != "PASS" or row_status != "VALID" or row_reason is not None:
            return None
        if ingestion_status not in _ALLOWED_BATCH_STATUSES:
            return None
        if batch_quality != "CALENDAR_VERIFIED":
            return None
        if batch_calendar_version != calendar_version:
            return None
        if source_id != SOURCE_ID or source_symbol != expected_source_symbol:
            return None
        if not isinstance(source_ref, str) or not source_ref.startswith("sha256:"):
            return None
        if not isinstance(row_json, str):
            return None
        digest = hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        if source_ref != "sha256:" + digest:
            return None
        try:
            payload = json.loads(row_json)
        except (TypeError, json.JSONDecodeError):
            return None
        if payload.get("index_code") != index_code or payload.get("trade_date") != trade_date:
            return None
        for offset, field in enumerate(_PRICE_FIELDS, start=2):
            if not _same_number(payload.get(field), quote_row[offset]):
                return None
        refs.add(source_ref)
        normalized_rows.add(row_json)
        if str(batch_id) == main_batch_id:
            main_batch_ref = str(source_ref)

    # Repeated pulls are accepted only when every stored copy is byte-for-byte
    # identical and the daily master row points to one of those verified copies.
    if len(refs) != 1 or len(normalized_rows) != 1:
        return None
    verified_ref = next(iter(refs))
    if main_batch_ref != main_ref or verified_ref != main_ref:
        return None
    return verified_ref


def _load_verified_index_bars(
    conn: sqlite3.Connection,
    *,
    index_code: str,
    as_of_date: str,
    source_symbol: str,
    calendar_code: str,
) -> tuple[list[OHLCBar], dict[date, str]]:
    rows = conn.execute(
        """SELECT index_code,trade_date,open,high,low,close,source_batch_id,
                  source_record_ref,quality_status,quality_reason
           FROM daily_index_quotes
           WHERE index_code=? AND trade_date<=?
           ORDER BY trade_date""",
        (index_code, as_of_date),
    ).fetchall()
    if not rows:
        raise ValueError(f"no daily_index_quotes found for {index_code} through {as_of_date}")
    if str(rows[-1][1]) != as_of_date:
        raise ValueError("run as_of_date must equal the latest loaded daily index quote date")

    quote_by_date = {str(row[1]): row for row in rows}
    first_date = date.fromisoformat(str(rows[0][1]))
    last_date = date.fromisoformat(str(rows[-1][1]))
    bars: list[OHLCBar] = []
    source_refs: dict[date, str] = {}
    cursor = first_date

    while cursor <= last_date:
        trade_date = cursor.isoformat()
        calendar = validate_quote_calendar(conn, index_code, trade_date)
        calendar_matches = calendar.exchange == calendar_code
        calendar_valid = calendar.status == "VALID" and calendar_matches
        calendar_pending = calendar.status == "PENDING_CALENDAR" or not calendar_matches
        quote = quote_by_date.get(trade_date)

        if quote is None:
            if calendar_valid:
                # A verified exchange session with no stored quote is an
                # explicit invalid gap, not a date to silently skip.
                bars.append(OHLCBar(
                    cursor, None, None, None, None,
                    source_ok=False, is_exchange_session=True,
                ))
            elif calendar_pending:
                # Unknown calendar coverage is also a gap and blocks returns
                # across this date. Known non-trading days are simply omitted.
                bars.append(OHLCBar(
                    cursor, None, None, None, None,
                    source_ok=False, is_exchange_session=False,
                ))
            cursor += timedelta(days=1)
            continue

        source_ref = None
        if quote[8] == "VALID" and quote[9] is None and calendar_valid:
            source_ref = _verified_index_source_ref(
                conn,
                index_code=index_code,
                trade_date=trade_date,
                quote_row=quote,
                expected_source_symbol=source_symbol,
                calendar_version=str(calendar.version_name),
            )
        session_valid = calendar_valid
        bars.append(OHLCBar(
            session=cursor,
            open=quote[2],
            high=quote[3],
            low=quote[4],
            close=quote[5],
            volume=None,
            amount=None,
            source_ok=source_ref is not None,
            is_exchange_session=session_valid,
        ))
        if source_ref is not None:
            source_refs[cursor] = source_ref
        cursor += timedelta(days=1)

    final_bar = bars[-1]
    if final_bar.session.isoformat() != as_of_date:
        raise ValueError("latest quote date is not represented in the verified session series")
    if not final_bar.source_ok or not final_bar.is_exchange_session:
        raise ValueError("as_of_date index quote has not passed source and calendar verification")
    return bars, source_refs


def calculate_and_save_index_technical_batch_from_db(
    conn: sqlite3.Connection,
    run: IndicatorRun,
    config: IndexTechnicalConfig,
) -> int:
    """Calculate and atomically append one INDEX indicator batch from audited DB rows."""
    if run.instrument_type != "INDEX":
        raise ValueError("this database entry accepts INDEX runs only")
    if not run.code.strip():
        raise ValueError("index code is required")
    if not run.run_id.strip() or not run.batch_id.strip():
        raise ValueError("run_id and batch_id are required")

    master = conn.execute(
        """SELECT source_id,source_symbol,calendar_code,enabled
           FROM index_master WHERE index_code=?""",
        (run.code,),
    ).fetchone()
    if master is None:
        raise ValueError(f"index is not registered in index_master: {run.code}")
    source_id, source_symbol, calendar_code, enabled = master
    if int(enabled) != 1:
        raise ValueError(f"index is disabled: {run.code}")
    if source_id != SOURCE_ID or not isinstance(source_symbol, str) or not source_symbol:
        raise ValueError("index source configuration is not supported or incomplete")
    if not isinstance(calendar_code, str) or not calendar_code:
        raise ValueError("index calendar_code is not configured")

    bars, source_refs = _load_verified_index_bars(
        conn,
        index_code=run.code,
        as_of_date=run.as_of_date,
        source_symbol=source_symbol,
        calendar_code=calendar_code,
    )
    observations = _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
        run=run,
        bars=bars,
        source_refs=source_refs,
        input_price_basis="unadjusted-index-price",
        config=config,
    ))
    return save_indicator_batch(conn, run, observations)
