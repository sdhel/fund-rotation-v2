"""Database-enforced INDEX technical-indicator entry point.

The caller supplies only the run identity and an explicit parameter object.
OHLC bars and source references are loaded from actual quote dates and verified
against the database audit trail; no caller-provided bars or flags enter.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from datetime import date
from typing import Sequence

from src.DT1.DT1_0.index_quote_audit import SOURCE_ID
from src.DT3.DT3_1_indicators.dt3_1_1_core import OHLCBar
from src.DT3.DT3_1_indicators.dt3_1_3_repository import (
    IndicatorRun,
    save_indicator_batch,
)
from src.DT3.DT3_1_indicators.dt3_1_7_runner import (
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
        left_number = float(left)
        right_number = float(right)
        return math.isfinite(left_number) and math.isfinite(right_number) and left_number == right_number
    except (TypeError, ValueError, OverflowError):
        return False


def _verified_index_source_ref(
    conn: sqlite3.Connection,
    *,
    index_code: str,
    trade_date: str,
    quote_row: Sequence[object],
    expected_source_symbol: str,
) -> str | None:
    """Verify every audit copy, its batch, its hash, and the master quote row."""
    audits = conn.execute(
        """SELECT r.batch_id,r.source_record_ref,r.source_row_json,
                  r.ingestion_validation,r.quality_status,r.quality_reason,
                  b.source_id,b.source_symbol,b.ingestion_status,b.quality_status,
                  b.index_code,b.requested_start,b.requested_end,
                  b.persisted_record_count,b.raw_row_count,b.rejected_record_count,
                  (SELECT COUNT(*) FROM index_quote_ingestion_records x WHERE x.batch_id=b.batch_id),
                  (SELECT COUNT(*) FROM index_quote_ingestion_rejections z WHERE z.batch_id=b.batch_id)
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
        row_reason, source_id, source_symbol, ingestion_status, batch_quality_status,
        batch_index_code, requested_start, requested_end, persisted_count,
        raw_count, rejected_count, actual_audit_count, actual_rejection_count,
    ) in audits:
        if ingestion_validation != "PASS" or row_status != "VALID" or row_reason is not None:
            return None
        if ingestion_status not in _ALLOWED_BATCH_STATUSES or batch_quality_status != "VALID":
            return None
        if (
            type(persisted_count) is not int
            or type(raw_count) is not int
            or type(rejected_count) is not int
            or type(actual_audit_count) is not int
            or persisted_count != actual_audit_count
            or rejected_count != actual_rejection_count
            or rejected_count != 0
            or raw_count != persisted_count + rejected_count
        ):
            return None
        if (
            source_id != SOURCE_ID
            or source_symbol != expected_source_symbol
            or batch_index_code != index_code
        ):
            return None
        compact_date = trade_date.replace("-", "")
        if not (
            isinstance(requested_start, str)
            and isinstance(requested_end, str)
            and requested_start <= compact_date <= requested_end
        ):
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
        if not isinstance(payload, dict):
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

    bars: list[OHLCBar] = []
    source_refs: dict[date, str] = {}

    # No synthetic gaps are created: only dates with stored index quotes are bars.
    for quote in rows:
        trade_date = str(quote[1])
        session = date.fromisoformat(trade_date)
        source_ref = None
        if quote[8] == "VALID" and quote[9] is None:
            source_ref = _verified_index_source_ref(
                conn,
                index_code=index_code,
                trade_date=trade_date,
                quote_row=quote,
                expected_source_symbol=source_symbol,
            )
        bars.append(OHLCBar(
            session=session,
            open=quote[2],
            high=quote[3],
            low=quote[4],
            close=quote[5],
            volume=None,
            amount=None,
            source_ok=source_ref is not None,
            is_exchange_session=True,
        ))
        if source_ref is not None:
            source_refs[session] = source_ref

    unverified_dates = [bar.session.isoformat() for bar in bars if not bar.source_ok]
    if unverified_dates:
        raise ValueError(
            "index quote history contains rows without source and quality verification (batch quality not fully verified): "
            + ",".join(unverified_dates[:10])
        )

    final_bar = bars[-1]
    if final_bar.session.isoformat() != as_of_date:
        raise ValueError("latest quote date is not represented in the quote series")
    if not final_bar.source_ok:
        raise ValueError("as_of_date index quote has not passed source and quality verification")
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
        """SELECT source_id,source_symbol,enabled
           FROM index_master WHERE index_code=?""",
        (run.code,),
    ).fetchone()
    if master is None:
        raise ValueError(f"index is not registered in index_master: {run.code}")
    source_id, source_symbol, enabled = master
    if int(enabled) != 1:
        raise ValueError(f"index is disabled: {run.code}")
    if source_id != SOURCE_ID or not isinstance(source_symbol, str) or not source_symbol:
        raise ValueError("index source configuration is not supported or incomplete")

    bars, source_refs = _load_verified_index_bars(
        conn,
        index_code=run.code,
        as_of_date=run.as_of_date,
        source_symbol=source_symbol,
    )
    observations = _calculate_index_technical_batch_unchecked(IndexTechnicalInput(
        run=run,
        bars=bars,
        source_refs=source_refs,
        input_price_basis="unadjusted-index-price",
        config=config,
    ))
    return save_indicator_batch(conn, run, observations)
