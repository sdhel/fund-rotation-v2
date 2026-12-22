"""Append-only provenance and historical-coverage audit for ETF corporate actions."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from typing import Literal

EventType = Literal["CASH_DIVIDEND", "SHARE_CHANGE"]
CoverageStatus = Literal["COMPLETE", "PARTIAL", "FAILED", "CONFLICT"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS indicator_adjustment_event_sources (
    source_snapshot_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('CASH_DIVIDEND','SHARE_CHANGE')),
    event_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_document_id TEXT,
    source_url TEXT,
    source_sha256 TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    CHECK (length(source_sha256) = 64),
    CHECK (source_document_id IS NOT NULL OR source_url IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_adjustment_event_sources_event
    ON indicator_adjustment_event_sources(code,event_type,event_id);
CREATE TABLE IF NOT EXISTS indicator_adjustment_coverage (
    coverage_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('CASH_DIVIDEND','SHARE_CHANGE')),
    source_id TEXT NOT NULL,
    covered_start TEXT NOT NULL,
    covered_end TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('COMPLETE','PARTIAL','FAILED','CONFLICT')),
    source_supports_complete_history INTEGER NOT NULL CHECK (source_supports_complete_history IN (0,1)),
    evidence_json TEXT NOT NULL,
    evidence_sha256 TEXT NOT NULL,
    queried_at TEXT NOT NULL,
    CHECK (length(evidence_sha256) = 64),
    CHECK (covered_start <= covered_end)
);
CREATE INDEX IF NOT EXISTS idx_adjustment_coverage_lookup
    ON indicator_adjustment_coverage(code,event_type,source_id,covered_start,covered_end);
CREATE TRIGGER IF NOT EXISTS trg_adjustment_event_sources_no_update
BEFORE UPDATE ON indicator_adjustment_event_sources
BEGIN SELECT RAISE(ABORT, 'adjustment source snapshots are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_adjustment_event_sources_no_delete
BEFORE DELETE ON indicator_adjustment_event_sources
BEGIN SELECT RAISE(ABORT, 'adjustment source snapshots are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_adjustment_coverage_no_update
BEFORE UPDATE ON indicator_adjustment_coverage
BEGIN SELECT RAISE(ABORT, 'adjustment coverage records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_adjustment_coverage_no_delete
BEFORE DELETE ON indicator_adjustment_coverage
BEGIN SELECT RAISE(ABORT, 'adjustment coverage records are append-only'); END;
"""


def initialize_adjustment_provenance_schema(conn: sqlite3.Connection) -> None:
    """Create additive append-only source and coverage audit tables."""
    conn.executescript(SCHEMA)


def _valid_date(value: str, field: str) -> None:
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be an ISO YYYY-MM-DD date") from None


def _sha256(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def save_event_source_snapshot(
    conn: sqlite3.Connection, *, source_snapshot_id: str, code: str,
    event_type: EventType, event_id: str, source_id: str,
    raw_payload: str, source_sha256: str, captured_at: str,
    source_document_id: str | None = None, source_url: str | None = None,
) -> None:
    """Persist an immutable raw source snapshot after verifying its content hash."""
    required = (source_snapshot_id, code, event_id, source_id, raw_payload, captured_at)
    if any(not isinstance(value, str) or not value.strip() for value in required):
        raise ValueError("snapshot identifiers, source, payload, and captured_at are required")
    if event_type not in {"CASH_DIVIDEND", "SHARE_CHANGE"}:
        raise ValueError("unsupported adjustment event type")
    if not (source_document_id and source_document_id.strip()) and not (
        source_url and source_url.strip()
    ):
        raise ValueError("source_document_id or source_url is required")
    if source_sha256 != _sha256(raw_payload):
        raise ValueError("source_sha256 does not match raw_payload")
    conn.execute(
        """INSERT INTO indicator_adjustment_event_sources
        (source_snapshot_id,code,event_type,event_id,source_id,source_document_id,
         source_url,source_sha256,raw_payload,captured_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (source_snapshot_id,code,event_type,event_id,source_id,source_document_id,
         source_url,source_sha256,raw_payload,captured_at),
    )


def save_adjustment_coverage(
    conn: sqlite3.Connection, *, coverage_id: str, code: str,
    event_type: EventType, source_id: str, covered_start: str, covered_end: str,
    status: CoverageStatus, source_supports_complete_history: bool,
    evidence_json: str, evidence_sha256: str, queried_at: str,
) -> None:
    """Persist an immutable coverage claim and its evidence snapshot.

    COMPLETE is recorded only when the source explicitly claims full-history
    support and a hash-verified JSON evidence object is supplied. This records
    evidence; it does not independently certify the provider's claim.
    """
    required = (coverage_id, code, source_id, evidence_json, queried_at)
    if any(not isinstance(value, str) or not value.strip() for value in required):
        raise ValueError("coverage identifiers, evidence, and queried_at are required")
    if event_type not in {"CASH_DIVIDEND", "SHARE_CHANGE"}:
        raise ValueError("unsupported adjustment event type")
    if status not in {"COMPLETE", "PARTIAL", "FAILED", "CONFLICT"}:
        raise ValueError("unsupported coverage status")
    _valid_date(covered_start, "covered_start")
    _valid_date(covered_end, "covered_end")
    if covered_start > covered_end:
        raise ValueError("covered_start must not be after covered_end")
    try:
        evidence = json.loads(evidence_json)
    except json.JSONDecodeError:
        raise ValueError("evidence_json must be valid JSON") from None
    if not isinstance(evidence, dict):
        raise ValueError("evidence_json must be a JSON object")
    if evidence_sha256 != _sha256(evidence_json):
        raise ValueError("evidence_sha256 does not match evidence_json")
    if status == "COMPLETE" and (
        source_supports_complete_history is not True or not evidence
    ):
        raise ValueError("COMPLETE coverage requires explicit provider capability and evidence")
    if type(source_supports_complete_history) is not bool:
        raise ValueError("source_supports_complete_history must be boolean")
    conn.execute(
        """INSERT INTO indicator_adjustment_coverage
        (coverage_id,code,event_type,source_id,covered_start,covered_end,status,
         source_supports_complete_history,evidence_json,evidence_sha256,queried_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (coverage_id,code,event_type,source_id,covered_start,covered_end,status,
         int(source_supports_complete_history),evidence_json,evidence_sha256,queried_at),
    )


def has_complete_adjustment_coverage(
    conn: sqlite3.Connection, *, code: str, event_type: EventType,
    source_id: str, required_start: str, required_end: str,
) -> bool:
    """Return true only for one COMPLETE record covering the entire requested range."""
    _valid_date(required_start, "required_start")
    _valid_date(required_end, "required_end")
    if required_start > required_end:
        raise ValueError("required_start must not be after required_end")
    rows = conn.execute(
        """SELECT covered_start,covered_end,status,source_supports_complete_history,
                  evidence_json,evidence_sha256
           FROM indicator_adjustment_coverage
           WHERE code=? AND event_type=? AND source_id=?""",
        (code,event_type,source_id),
    ).fetchall()
    for start,end,status,provider_complete,evidence_json,evidence_sha in rows:
        if (
            status == "COMPLETE" and provider_complete == 1
            and start <= required_start and end >= required_end
            and isinstance(evidence_json,str) and evidence_sha == _sha256(evidence_json)
        ):
            try:
                payload=json.loads(evidence_json)
            except json.JSONDecodeError:
                continue
            if isinstance(payload,dict) and payload:
                return True
    return False
