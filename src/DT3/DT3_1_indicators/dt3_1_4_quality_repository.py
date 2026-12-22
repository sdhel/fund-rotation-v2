"""Append-only persistence for daily input-quality decisions."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Literal, Sequence

from .dt3_1_2_quality import BarQuality


@dataclass(frozen=True, slots=True)
class InputQualityRecord:
    code: str
    trade_date: date
    instrument_type: Literal["ETF", "INDEX"]
    quality: BarQuality
    source_ref: str
    calendar_version: str
    quality_rule_version: str = "FR-V2-INDICATORS-001-V3.2"


def initialize_quality_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS indicator_input_quality (
            code TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            instrument_type TEXT NOT NULL CHECK (instrument_type IN ('ETF', 'INDEX')),
            is_valid INTEGER NOT NULL CHECK (is_valid IN (0, 1)),
            invalid_reason TEXT,
            source_ref TEXT NOT NULL,
            calendar_version TEXT NOT NULL,
            quality_rule_version TEXT NOT NULL,
            PRIMARY KEY (code, batch_id, trade_date)
        )"""
    )
    conn.commit()


def save_input_quality_batch(
    conn: sqlite3.Connection, batch_id: str,
    records: Sequence[InputQualityRecord],
) -> int:
    if not batch_id.strip():
        raise ValueError("batch_id is required")
    if not records:
        return 0
    rows = []
    for item in records:
        if not item.code.strip() or not item.source_ref.strip() or not item.calendar_version.strip():
            raise ValueError("code, source_ref, and calendar_version are required")
        if item.quality.session != item.trade_date:
            raise ValueError("quality session date must match the persisted trade date")
        if item.instrument_type not in {"ETF", "INDEX"}:
            raise ValueError("instrument_type must be ETF or INDEX")
        if item.quality.valid and item.quality.reason is not None:
            raise ValueError("valid quality records cannot have an invalid reason")
        if not item.quality.valid and not item.quality.reason:
            raise ValueError("invalid quality records must include a reason")
        rows.append((
            item.code, batch_id, item.trade_date.isoformat(), item.instrument_type,
            int(item.quality.valid), item.quality.reason, item.source_ref,
            item.calendar_version, item.quality_rule_version,
        ))
    try:
        conn.execute("BEGIN")
        conn.executemany(
            """INSERT INTO indicator_input_quality
            (code,batch_id,trade_date,instrument_type,is_valid,invalid_reason,
             source_ref,calendar_version,quality_rule_version)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(rows)
