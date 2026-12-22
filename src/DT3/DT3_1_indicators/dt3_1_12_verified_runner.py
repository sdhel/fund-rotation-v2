"""Database-enforced provenance and quote-quality gate for ETF indicators."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from datetime import date
from typing import Mapping

from src.DT1.DT1_3_quote_audit import SOURCE_ID
from .dt3_1_1_core import OHLCBar
from .dt3_1_3_repository import IndicatorObservation, IndicatorRun
from .dt3_1_7_runner import FormalTechnicalConfig, TechnicalInput, _calculate_etf_technical_batch_unchecked


_QUOTE_FIELDS = ("open", "high", "low", "close", "volume", "amount")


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


def _verified_source_ref(
    conn: sqlite3.Connection, code: str, trade_date: str,
    quote_row: tuple[object, ...],
) -> str | None:
    """Return one source ref only when every audit copy agrees and is currently valid."""
    audits = conn.execute(
        """SELECT r.source_record_ref,r.source_row_json,r.ingestion_validation,
                  r.indicator_quality_status,r.indicator_quality_reason,
                  b.source_id,b.ingestion_status,b.requested_start,b.requested_end,
                  b.persisted_record_count,b.raw_row_count,b.rejected_record_count,
                  (SELECT COUNT(*) FROM quote_ingestion_records x WHERE x.batch_id=b.batch_id)
           FROM quote_ingestion_records r
           JOIN quote_ingestion_batches b ON b.batch_id=r.batch_id
           WHERE r.code=? AND r.trade_date=?
           ORDER BY r.created_at,r.batch_id""",
        (code, trade_date),
    ).fetchall()
    if not audits:
        return None

    refs: set[str] = set()
    normalized_rows: set[str] = set()
    for (
        ref, row_json, ingestion, quality, reason, source_id,
        batch_status, requested_start, requested_end, persisted_count,
        raw_count, rejected_count, actual_audit_count,
    ) in audits:
        if ingestion != "PASS" or quality != "VALID" or reason is not None:
            return None
        if source_id != SOURCE_ID:
            return None
        if batch_status not in {"SUCCESS", "PARTIAL"}:
            return None
        if (
            type(persisted_count) is not int
            or type(raw_count) is not int
            or type(rejected_count) is not int
            or type(actual_audit_count) is not int
            or persisted_count != actual_audit_count
            or raw_count < persisted_count + rejected_count
        ):
            return None
        compact_date = trade_date.replace("-", "")
        if not (
            isinstance(requested_start, str)
            and isinstance(requested_end, str)
            and requested_start <= compact_date <= requested_end
        ):
            return None
        if not isinstance(ref, str) or not ref.startswith("sha256:"):
            return None
        if not isinstance(row_json, str):
            return None
        digest = hashlib.sha256(row_json.encode("utf-8")).hexdigest()
        if ref != "sha256:" + digest:
            return None
        try:
            payload = json.loads(row_json)
        except (TypeError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        if payload.get("code") != code or payload.get("trade_date") != trade_date:
            return None
        for index, field in enumerate(_QUOTE_FIELDS, start=2):
            if not _same_number(payload.get(field), quote_row[index]):
                return None
        refs.add(ref)
        normalized_rows.add(row_json)

    # Repeated pulls may create multiple audit rows, but they must describe
    # precisely the same normalized source row and all pass current validation.
    if len(refs) != 1 or len(normalized_rows) != 1:
        return None
    return next(iter(refs))


def calculate_etf_technical_batch_from_db(
    conn: sqlite3.Connection,
    run: IndicatorRun,
    config: FormalTechnicalConfig,
    input_price_basis: str = "cash-dividend-adjusted",
) -> list[IndicatorObservation]:
    """Load actual quote dates from SQLite and enforce provenance/quality checks.

    Dates without stored quotes create no bars. Existing rows with invalid or
    inconsistent provenance remain blocked. The caller cannot forge bars or refs.
    """
    if run.instrument_type != "ETF":
        raise ValueError("this database gate currently accepts ETF inputs only")
    if run.code.strip() == "":
        raise ValueError("ETF code is required")
    rows = conn.execute(
        """SELECT code,trade_date,open,high,low,close,volume,amount
           FROM daily_quotes
           WHERE code=? AND trade_date<=?
           ORDER BY trade_date""",
        (run.code, run.as_of_date),
    ).fetchall()
    if not rows:
        raise ValueError(f"no daily_quotes found for {run.code} through {run.as_of_date}")

    bars: list[OHLCBar] = []
    refs: dict[date, str] = {}
    for row in rows:
        code, trade_date, *values = row
        session = date.fromisoformat(str(trade_date))
        source_ref = _verified_source_ref(conn, str(code), str(trade_date), tuple(row))
        # A stored quote date is a project trading date; provenance gates validity.
        is_exchange_session = True
        bars.append(OHLCBar(
            session=session,
            open=values[0], high=values[1], low=values[2], close=values[3],
            volume=values[4], amount=values[5],
            source_ok=source_ref is not None,
            is_exchange_session=is_exchange_session,
        ))
        if source_ref is not None:
            refs[session] = source_ref

    if run.as_of_date != bars[-1].session.isoformat():
        raise ValueError("run as_of_date must equal the latest loaded daily quote date")
    if not any(bar.source_ok for bar in bars):
        raise ValueError("no valid ETF trading sessions after source and quality verification")

    # This database adapter currently loads raw daily_quotes. It does not yet
    # load and apply the complete, independently verified cash-dividend and
    # share-change event history. A caller-supplied basis label is not proof
    # that the prices were adjusted, so do not emit adjusted-basis indicators.
    raise NotImplementedError(
        "ETF V3.2 adjustment pipeline is not wired into the database runner; "
        "verified cash-dividend and share-change adjustments are required "
        "before formal ETF indicators can be calculated"
    )
