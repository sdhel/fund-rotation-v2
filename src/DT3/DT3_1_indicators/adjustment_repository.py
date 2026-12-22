"""Append-only audit persistence for cash-dividend and share-change factors."""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from typing import Literal, Sequence

from .repository import FORMULA_VERSION


@dataclass(frozen=True, slots=True)
class AdjustmentAuditRecord:
    event_type: Literal["CASH_DIVIDEND", "SHARE_CHANGE"]
    event_date: str
    event_id: str
    raw_value: float
    adjustment_factor: float
    announcement_date: str
    source_ref: str


def save_adjustment_event_batch(
    conn: sqlite3.Connection, code: str, batch_id: str,
    records: Sequence[AdjustmentAuditRecord],
) -> int:
    """Save independently auditable event factors without merging factor types."""
    if not code.strip() or not batch_id.strip():
        raise ValueError("code and batch_id are required")
    if not records:
        return 0
    rows = []
    for item in records:
        if item.event_type not in {"CASH_DIVIDEND", "SHARE_CHANGE"}:
            raise ValueError("unsupported adjustment event type")
        if not item.event_id.strip() or not item.source_ref.strip():
            raise ValueError("event_id and source_ref are required")
        numeric_values = (item.raw_value, item.adjustment_factor)
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            for value in numeric_values
        ):
            raise ValueError("raw value and factor must be finite numeric values")
        if item.raw_value <= 0 or item.adjustment_factor <= 0:
            raise ValueError("raw value and factor must be positive")
        rows.append((
            code, batch_id, item.event_type, item.event_date, item.event_id,
            item.raw_value, item.adjustment_factor, item.announcement_date,
            item.source_ref, FORMULA_VERSION,
        ))
    try:
        conn.execute("BEGIN")
        conn.executemany(
            """INSERT INTO indicator_adjustment_events
            (code,batch_id,event_type,event_date,event_id,raw_value,
             adjustment_factor,announcement_date,source_ref,formula_version)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(rows)
