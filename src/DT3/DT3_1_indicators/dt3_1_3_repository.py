"""Append-only audit repository for V3.2 indicator calculation batches."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Sequence

from .dt3_1_1_core import Result

FORMULA_VERSION = "FR-V2-INDICATORS-001-V3.2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS indicator_runs (
    run_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    code TEXT NOT NULL,
    instrument_type TEXT NOT NULL CHECK (instrument_type IN ('ETF', 'INDEX')),
    as_of_date TEXT NOT NULL,
    formula_version TEXT NOT NULL,
    config_json TEXT NOT NULL,
    source_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_indicator_runs_batch
    ON indicator_runs(batch_id, code, as_of_date);
CREATE TABLE IF NOT EXISTS indicator_results_v32 (
    code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    indicator_name TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES indicator_runs(run_id),
    value REAL,
    status TEXT NOT NULL,
    reason TEXT,
    params_json TEXT NOT NULL,
    input_price_basis TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    sample_start TEXT,
    sample_end TEXT,
    sample_count INTEGER NOT NULL,
    unit TEXT NOT NULL DEFAULT 'raw',
    formula_version TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    PRIMARY KEY (code, trade_date, indicator_name, batch_id)
);
CREATE INDEX IF NOT EXISTS idx_indicator_results_v32_run
    ON indicator_results_v32(run_id, indicator_name);
CREATE TABLE IF NOT EXISTS indicator_adjustment_events (
    code TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('CASH_DIVIDEND', 'SHARE_CHANGE')),
    event_date TEXT NOT NULL,
    event_id TEXT NOT NULL,
    raw_value REAL NOT NULL,
    adjustment_factor REAL NOT NULL,
    announcement_date TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    formula_version TEXT NOT NULL,
    PRIMARY KEY (code, batch_id, event_type, event_id)
);
"""


@dataclass(frozen=True, slots=True)
class IndicatorRun:
    run_id: str
    batch_id: str
    code: str
    instrument_type: str
    as_of_date: str
    config: Mapping[str, object]
    sources: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class IndicatorObservation:
    trade_date: str
    indicator_name: str
    result: Result
    params: Mapping[str, object]
    input_price_basis: str
    source_ref: str
    sample_start: str | None
    sample_end: str | None
    unit: str = "raw"


def initialize_indicator_schema(conn: sqlite3.Connection) -> None:
    """Create only additive V3.2 tables; never alter or delete legacy tables."""
    conn.executescript(SCHEMA)
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(indicator_results_v32)")}
    if "unit" not in columns:
        conn.execute("ALTER TABLE indicator_results_v32 ADD COLUMN unit TEXT NOT NULL DEFAULT 'raw'")
    conn.commit()


def save_indicator_batch(
    conn: sqlite3.Connection,
    run: IndicatorRun,
    observations: Sequence[IndicatorObservation],
) -> int:
    """Append one immutable calculation batch; duplicate batch keys are rejected."""
    if run.instrument_type not in {"ETF", "INDEX"}:
        raise ValueError("instrument_type must be ETF or INDEX")
    if not run.run_id.strip() or not run.batch_id.strip() or not run.code.strip():
        raise ValueError("run_id, batch_id, and code are required")
    if not observations:
        raise ValueError("an indicator batch must contain at least one observation")
    created_at = datetime.now(timezone.utc).isoformat()
    run_row = (
        run.run_id, run.batch_id, run.code, run.instrument_type, run.as_of_date,
        FORMULA_VERSION,
        json.dumps(dict(run.config), ensure_ascii=False, sort_keys=True, allow_nan=False),
        json.dumps(dict(run.sources), ensure_ascii=False, sort_keys=True, allow_nan=False),
        created_at,
    )
    result_rows = []
    for item in observations:
        if not item.indicator_name or not item.input_price_basis or not item.source_ref:
            raise ValueError("indicator name, price basis, and source reference are required")
        if item.result.value is not None:
            value = float(item.result.value)
            if value != value or value in (float("inf"), float("-inf")):
                raise ValueError("indicator result must be finite")
        else:
            value = None
        result_rows.append((
            run.code, item.trade_date, item.indicator_name, run.batch_id, run.run_id,
            value, item.result.status, item.result.reason,
            json.dumps(dict(item.params), ensure_ascii=False, sort_keys=True, allow_nan=False),
            item.input_price_basis, item.source_ref, item.sample_start, item.sample_end,
            item.result.sample_count, item.unit, FORMULA_VERSION, created_at,
        ))
    try:
        conn.execute("BEGIN")
        conn.execute(
            """INSERT INTO indicator_runs
            (run_id,batch_id,code,instrument_type,as_of_date,formula_version,
             config_json,source_json,created_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            run_row,
        )
        conn.executemany(
            """INSERT INTO indicator_results_v32
            (code,trade_date,indicator_name,batch_id,run_id,value,status,reason,
             params_json,input_price_basis,source_ref,sample_start,sample_end,
             sample_count,unit,formula_version,computed_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            result_rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(result_rows)
