"""Database-enforced provenance and official-calendar gate for ETF indicators."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from typing import Mapping

from .core import OHLCBar
from .repository import IndicatorObservation, IndicatorRun
from .runner import FormalTechnicalConfig, TechnicalInput, _calculate_etf_technical_batch_unchecked
from src.DT2.DT2_2_trading_calendar.calendar import CalendarValidation, validate_quote_calendar


_QUOTE_FIELDS = ("open", "high", "low", "close", "volume", "amount")


def _same_number(left: object, right: object) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    try:
        return float(left) == float(right)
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
                  b.calendar_version,b.ingestion_status
           FROM quote_ingestion_records r
           JOIN quote_ingestion_batches b ON b.batch_id=r.batch_id
           WHERE r.code=? AND r.trade_date=?
           ORDER BY r.created_at,r.batch_id""",
        (code, trade_date),
    ).fetchall()
    if not audits:
        return None

    validation = validate_quote_calendar(conn, code, trade_date)
    if validation.status != "VALID" or not validation.version_name:
        return None

    refs: set[str] = set()
    normalized_rows: set[str] = set()
    for ref, row_json, ingestion, quality, reason, calendar_version, batch_status in audits:
        if ingestion != "PASS" or quality != "VALID" or reason is not None:
            return None
        if calendar_version != validation.version_name:
            return None
        if batch_status not in {"SUCCESS", "PARTIAL"}:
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


def _is_exchange_session(calendar: CalendarValidation) -> bool:
    """Only a VALID official-calendar result represents an exchange session."""
    return calendar.status == "VALID"


def calculate_etf_technical_batch_from_db(
    conn: sqlite3.Connection,
    run: IndicatorRun,
    config: FormalTechnicalConfig,
    input_price_basis: str = "cash-dividend-adjusted",
) -> list[IndicatorObservation]:
    """Load quote history from SQLite and enforce provenance/calendar checks.

    Unverified, missing, conflicting, or revoked-calendar dates remain explicit
    invalid gaps. The caller cannot supply/forge bars, quality flags, or source refs.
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
        calendar = validate_quote_calendar(conn, str(code), str(trade_date))
        # Only an explicitly verified exchange-calendar session is a trading day.
        is_exchange_session = _is_exchange_session(calendar)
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
    return _calculate_etf_technical_batch_unchecked(TechnicalInput(
        run=run, bars=bars, source_refs=refs,
        input_price_basis=input_price_basis, config=config,
    ))
