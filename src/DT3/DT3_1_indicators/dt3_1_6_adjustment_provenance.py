"""Append-only provenance and historical-coverage audit for ETF corporate actions."""
from __future__ import annotations

import hashlib
import json
import math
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



VERIFIED_EVENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS indicator_adjustment_verified_events (
    verified_event_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('CASH_DIVIDEND','SHARE_CHANGE')),
    event_id TEXT NOT NULL,
    source_snapshot_id TEXT NOT NULL REFERENCES indicator_adjustment_event_sources(source_snapshot_id),
    event_date TEXT NOT NULL,
    announcement_date TEXT NOT NULL,
    normalized_value REAL NOT NULL,
    share_basis TEXT,
    share_basis_before TEXT,
    share_basis_after TEXT,
    calculation_inputs_json TEXT NOT NULL,
    calculation_method TEXT NOT NULL,
    adjustment_factor REAL NOT NULL,
    calculation_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (normalized_value > 0),
    CHECK (adjustment_factor > 0),
    CHECK (length(calculation_sha256) = 64),
    CHECK (event_type != 'CASH_DIVIDEND' OR share_basis IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_adjustment_verified_event_identity
    ON indicator_adjustment_verified_events(code,event_type,event_id);
CREATE TRIGGER IF NOT EXISTS trg_adjustment_verified_events_no_update
BEFORE UPDATE ON indicator_adjustment_verified_events
BEGIN SELECT RAISE(ABORT, 'verified adjustment events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_adjustment_verified_events_no_delete
BEFORE DELETE ON indicator_adjustment_verified_events
BEGIN SELECT RAISE(ABORT, 'verified adjustment events are append-only'); END;
"""


def initialize_adjustment_provenance_schema(conn: sqlite3.Connection) -> None:
    """Create additive append-only source, coverage, and verified-event tables."""
    conn.executescript(SCHEMA)
    conn.executescript(VERIFIED_EVENT_SCHEMA)
    # Additive compatibility migration: historical rows remain NULL and therefore
    # cannot pass the new share-basis-chain gate.
    columns = {
        str(row[1]) for row in conn.execute(
            "PRAGMA table_info(indicator_adjustment_verified_events)"
        ).fetchall()
    }
    for column in ("share_basis_before", "share_basis_after"):
        if column not in columns:
            conn.execute(
                f"ALTER TABLE indicator_adjustment_verified_events ADD COLUMN {column} TEXT"
            )



def verify_previous_close_reference(
    conn: sqlite3.Connection, *, code: str, event_date: str,
    previous_close: float, previous_close_ref: str,
) -> bool:
    """Verify that a dividend's previous close is the latest prior audited ETF bar."""
    try:
        _valid_date(event_date,"event_date")
        if not isinstance(code,str) or not code.strip():
            return False
        if isinstance(previous_close,bool) or not isinstance(previous_close,(int,float)):
            return False
        close=float(previous_close)
        if not math.isfinite(close) or close <= 0:
            return False
        row=conn.execute(
            """SELECT code,trade_date,open,high,low,close,volume,amount
               FROM daily_quotes
               WHERE code=? AND trade_date<?
               ORDER BY trade_date DESC LIMIT 1""",
            (code,event_date),
        ).fetchone()
        if row is None:
            return False
        # Reuse the same source/audit consistency gate as the formal ETF runner.
        from .dt3_1_12_verified_runner import _verified_source_ref
        verified_ref=_verified_source_ref(conn,code,str(row[1]),tuple(row))
        if verified_ref is None or verified_ref != previous_close_ref:
            return False
        quote_close=row[5]
        if isinstance(quote_close,bool) or not isinstance(quote_close,(int,float)):
            return False
        quote_close=float(quote_close)
        return math.isfinite(quote_close) and quote_close == close
    except (sqlite3.Error,TypeError,ValueError,OverflowError):
        return False

def save_verified_adjustment_event(
    conn: sqlite3.Connection, *, verified_event_id: str, code: str,
    event_type: EventType, event_id: str, source_snapshot_id: str,
    event_date: str, announcement_date: str, raw_value: float,
    created_at: str, raw_value_field: str, event_date_field: str,
    announcement_date_field: str, share_basis: str | None = None,
    share_basis_field: str | None = None, previous_close: float | None = None,
    previous_close_ref: str | None = None,
    share_basis_before: str | None = None,
    share_basis_after: str | None = None,
    share_basis_before_field: str | None = None,
    share_basis_after_field: str | None = None,
) -> float:
    """Verify source linkage and calculate the adjustment factor internally.

    CASH_DIVIDEND raw_value is cash per unit on the declared share_basis;
    previous_close must use that same basis. SHARE_CHANGE raw_value is k =
    post-change units / pre-change units, matching core.py's convention.
    SHARE_CHANGE also requires source-backed before/after basis identifiers.
    """
    required = (verified_event_id, code, event_id, source_snapshot_id, created_at)
    if any(not isinstance(value, str) or not value.strip() for value in required):
        raise ValueError("verified event identifiers and created_at are required")
    if event_type not in {"CASH_DIVIDEND", "SHARE_CHANGE"}:
        raise ValueError("unsupported adjustment event type")
    _valid_date(event_date, "event_date")
    _valid_date(announcement_date, "announcement_date")
    if not all(isinstance(field, str) and field.strip() for field in (
        raw_value_field, event_date_field, announcement_date_field
    )):
        raise ValueError("source field names for raw value and event dates are required")
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise ValueError("raw_value must be finite numeric")
    raw = float(raw_value)
    if not math.isfinite(raw) or raw <= 0:
        raise ValueError("raw_value must be finite and positive")
    source = conn.execute(
        """SELECT code,event_type,event_id,source_sha256,raw_payload
           FROM indicator_adjustment_event_sources WHERE source_snapshot_id=?""",
        (source_snapshot_id,),
    ).fetchone()
    if source is None or tuple(source[:3]) != (code, event_type, event_id):
        raise ValueError("verified event must reference a matching source snapshot")
    try:
        raw_source = json.loads(source[4])
    except (TypeError, json.JSONDecodeError):
        raise ValueError("source payload must be JSON with auditable event fields") from None
    if not isinstance(raw_source, dict):
        raise ValueError("source payload must be a JSON object")
    if raw_source.get(raw_value_field) != raw_value:
        raise ValueError("raw_value does not match the linked source field")
    if raw_source.get(event_date_field) != event_date:
        raise ValueError("event_date does not match the linked source field")
    if raw_source.get(announcement_date_field) != announcement_date:
        raise ValueError("announcement_date does not match the linked source field")
    if event_type == "CASH_DIVIDEND":
        if not isinstance(share_basis, str) or not share_basis.strip():
            raise ValueError("cash dividend requires an explicit share_basis")
        if not isinstance(share_basis_field, str) or not share_basis_field.strip():
            raise ValueError("cash dividend requires a source share-basis field")
        if raw_source.get(share_basis_field) != share_basis:
            raise ValueError("share_basis does not match the linked source field")
        if not isinstance(previous_close_ref, str) or not previous_close_ref.strip():
            raise ValueError("cash dividend requires a verified previous-close reference")
        if isinstance(previous_close, bool) or not isinstance(previous_close, (int, float)):
            raise ValueError("cash dividend requires finite previous_close")
        close = float(previous_close)
        if not math.isfinite(close) or close <= raw:
            raise ValueError("previous_close must be finite and exceed cash per unit")
        if not verify_previous_close_reference(
            conn, code=code, event_date=event_date, previous_close=close,
            previous_close_ref=previous_close_ref,
        ):
            raise ValueError("previous_close reference does not match the latest audited prior quote")
        factor = (close - raw) / close
        inputs = {
            "previous_close": close, "cash_per_unit": raw,
            "share_basis": share_basis, "source_sha256": source[3],
            "previous_close_ref": previous_close_ref,
            "raw_value_field": raw_value_field,
            "event_date_field": event_date_field,
            "announcement_date_field": announcement_date_field,
            "share_basis_field": share_basis_field,
        }
        method = "CASH_DIVIDEND_PREVIOUS_CLOSE_V1"
    else:
        if previous_close is not None or share_basis is not None or share_basis_field is not None or previous_close_ref is not None:
            raise ValueError("share change must not supply cash-dividend inputs")
        required_basis = (
            share_basis_before, share_basis_after,
            share_basis_before_field, share_basis_after_field,
        )
        if any(not isinstance(value, str) or not value.strip() for value in required_basis):
            raise ValueError("share change requires source-backed before/after share-basis identifiers")
        if raw_source.get(share_basis_before_field) != share_basis_before:
            raise ValueError("share_basis_before does not match linked source field")
        if raw_source.get(share_basis_after_field) != share_basis_after:
            raise ValueError("share_basis_after does not match linked source field")
        if share_basis_before == share_basis_after:
            raise ValueError("share change before/after basis identifiers must differ")
        factor = 1.0 / raw
        inputs = {
            "k_post_units_over_pre_units": raw,
            "share_basis_before": share_basis_before,
            "share_basis_after": share_basis_after,
            "share_basis_before_field": share_basis_before_field,
            "share_basis_after_field": share_basis_after_field,
            "source_sha256": source[3],
            "raw_value_field": raw_value_field,
            "event_date_field": event_date_field,
            "announcement_date_field": announcement_date_field,
        }
        method = "SHARE_CHANGE_INVERSE_K_V2"
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("computed adjustment factor must be finite and positive")
    inputs_json = json.dumps(inputs, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    calc_hash = _sha256(inputs_json + "|" + method + "|" + repr(factor))
    conn.execute(
        """INSERT INTO indicator_adjustment_verified_events
        (verified_event_id,code,event_type,event_id,source_snapshot_id,event_date,
         announcement_date,normalized_value,share_basis,share_basis_before,share_basis_after,
         calculation_inputs_json,calculation_method,adjustment_factor,calculation_sha256,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (verified_event_id,code,event_type,event_id,source_snapshot_id,event_date,
         announcement_date,raw,share_basis,share_basis_before,share_basis_after,
         inputs_json,method,factor,calc_hash,created_at),
    )
    return factor



def verify_adjustment_calculation(
    conn: sqlite3.Connection, *, verified_event_id: str,
) -> bool:
    """Independently re-verify a persisted event, source payload, factor and hash.

    Returns False for missing rows, malformed/tampered source data, unsupported
    formula versions, mismatched normalized fields, or any calculation mismatch.
    This is an audit check, not a replacement for verifying the quote reference.
    """
    if not isinstance(verified_event_id, str) or not verified_event_id.strip():
        return False
    row = conn.execute(
        """SELECT e.code,e.event_type,e.event_id,e.event_date,e.announcement_date,
                  e.normalized_value,e.share_basis,e.calculation_inputs_json,
                  e.calculation_method,e.adjustment_factor,e.calculation_sha256,
                  e.share_basis_before,e.share_basis_after,
                  s.code,s.event_type,s.event_id,s.source_sha256,s.raw_payload
           FROM indicator_adjustment_verified_events e
           JOIN indicator_adjustment_event_sources s
             ON s.source_snapshot_id=e.source_snapshot_id
           WHERE e.verified_event_id=?""",
        (verified_event_id,),
    ).fetchone()
    if row is None:
        return False
    try:
        (
            code,event_type,event_id,event_date,announcement_date,normalized_value,
            share_basis,inputs_json,method,stored_factor,stored_hash,
            stored_basis_before,stored_basis_after,
            source_code,source_type,source_event_id,source_hash,raw_payload,
        ) = row
        if (code,event_type,event_id) != (source_code,source_type,source_event_id):
            return False
        if not isinstance(raw_payload,str) or source_hash != _sha256(raw_payload):
            return False
        raw_source=json.loads(raw_payload)
        inputs=json.loads(inputs_json)
        if not isinstance(raw_source,dict) or not isinstance(inputs,dict):
            return False
        required_fields=("raw_value_field","event_date_field","announcement_date_field")
        if any(not isinstance(inputs.get(k),str) or not inputs[k].strip() for k in required_fields):
            return False
        raw_value=raw_source.get(inputs["raw_value_field"])
        if isinstance(raw_value,bool) or not isinstance(raw_value,(int,float)):
            return False
        raw=float(raw_value)
        if not math.isfinite(raw) or raw <= 0 or float(normalized_value) != raw:
            return False
        if raw_source.get(inputs["event_date_field"]) != event_date:
            return False
        if raw_source.get(inputs["announcement_date_field"]) != announcement_date:
            return False
        _valid_date(event_date,"event_date")
        _valid_date(announcement_date,"announcement_date")
        if event_type == "CASH_DIVIDEND":
            if stored_basis_before is not None or stored_basis_after is not None:
                return False
            if method != "CASH_DIVIDEND_PREVIOUS_CLOSE_V1":
                return False
            basis_field=inputs.get("share_basis_field")
            if not isinstance(basis_field,str) or not basis_field.strip():
                return False
            if raw_source.get(basis_field) != share_basis or inputs.get("share_basis") != share_basis:
                return False
            close_value=inputs.get("previous_close")
            if isinstance(close_value,bool) or not isinstance(close_value,(int,float)):
                return False
            close=float(close_value)
            if not math.isfinite(close) or close <= raw:
                return False
            if inputs.get("cash_per_unit") != raw:
                return False
            ref=inputs.get("previous_close_ref")
            if not isinstance(ref,str) or not ref.strip():
                return False
            if not verify_previous_close_reference(
                conn, code=code, event_date=event_date, previous_close=close,
                previous_close_ref=ref,
            ):
                return False
            expected_inputs={
                "previous_close":close,"cash_per_unit":raw,
                "share_basis":share_basis,"source_sha256":source_hash,
                "previous_close_ref":ref,
                "raw_value_field":inputs["raw_value_field"],
                "event_date_field":inputs["event_date_field"],
                "announcement_date_field":inputs["announcement_date_field"],
                "share_basis_field":basis_field,
            }
            expected_factor=(close-raw)/close
        elif event_type == "SHARE_CHANGE":
            if method != "SHARE_CHANGE_INVERSE_K_V2" or share_basis is not None:
                return False
            if any(k in inputs for k in ("previous_close","previous_close_ref","share_basis","share_basis_field","cash_per_unit")):
                return False
            before, after = inputs.get("share_basis_before"), inputs.get("share_basis_after")
            before_field, after_field = inputs.get("share_basis_before_field"), inputs.get("share_basis_after_field")
            if not all(isinstance(v,str) and v.strip() for v in (before,after,before_field,after_field)):
                return False
            if before == after or raw_source.get(before_field) != before or raw_source.get(after_field) != after:
                return False
            if (stored_basis_before, stored_basis_after) != (before, after):
                return False
            if inputs.get("k_post_units_over_pre_units") != raw:
                return False
            expected_inputs={
                "k_post_units_over_pre_units":raw,
                "share_basis_before":before,
                "share_basis_after":after,
                "share_basis_before_field":before_field,
                "share_basis_after_field":after_field,
                "source_sha256":source_hash,
                "raw_value_field":inputs["raw_value_field"],
                "event_date_field":inputs["event_date_field"],
                "announcement_date_field":inputs["announcement_date_field"],
            }
            expected_factor=1.0/raw
        else:
            return False
        if not math.isfinite(expected_factor) or expected_factor <= 0:
            return False
        canonical=json.dumps(expected_inputs,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
        if inputs_json != canonical or float(stored_factor) != expected_factor:
            return False
        expected_hash=_sha256(canonical+"|"+method+"|"+repr(expected_factor))
        return stored_hash == expected_hash
    except (TypeError,ValueError,OverflowError,KeyError,json.JSONDecodeError):
        return False

def find_adjustment_event_conflicts(
    conn: sqlite3.Connection, *, code: str, event_type: EventType,
    source_id: str | None = None,
) -> list[str]:
    """Return source-local event IDs whose normalized business values disagree.

    Raw snapshot hashes and calculation hashes are deliberately excluded:
    distinct source documents or byte representations can normalize to the
    same business event, and calculation hashes include source provenance.
    """
    sql = """SELECT e.event_id,s.source_id,e.event_date,e.announcement_date,
                    e.normalized_value,e.share_basis,e.share_basis_before,
                    e.share_basis_after,e.calculation_method,e.adjustment_factor
             FROM indicator_adjustment_verified_events e
             JOIN indicator_adjustment_event_sources s
               ON s.source_snapshot_id=e.source_snapshot_id
             WHERE e.code=? AND e.event_type=?"""
    params: list[object] = [code, event_type]
    if source_id is not None:
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("source_id must be a non-empty string when supplied")
        sql += " AND s.source_id=?"
        params.append(source_id)
    sql += " ORDER BY s.source_id,e.event_id,e.verified_event_id"
    rows = conn.execute(sql, tuple(params)).fetchall()

    signatures: dict[tuple[str, str], set[tuple[object, ...]]] = {}
    for row in rows:
        event_id, row_source_id = str(row[0]), str(row[1])
        signature = tuple(row[2:])
        signatures.setdefault((row_source_id, event_id), set()).add(signature)
    return sorted({
        event_id
        for (_, event_id), values in signatures.items()
        if len(values) > 1
    })


def _complete_adjustment_coverage_candidates(
    conn: sqlite3.Connection, *, code: str, event_type: EventType,
    source_id: str, required_start: str, required_end: str,
) -> list[tuple[str, dict[str, object]]]:
    """Return deterministic, hash-verified COMPLETE coverage evidence rows."""
    _valid_date(required_start, "required_start")
    _valid_date(required_end, "required_end")
    if required_start > required_end:
        raise ValueError("required_start must not be after required_end")
    rows = conn.execute(
        """SELECT coverage_id,covered_start,covered_end,status,
                  source_supports_complete_history,evidence_json,evidence_sha256
           FROM indicator_adjustment_coverage
           WHERE code=? AND event_type=? AND source_id=?
           ORDER BY coverage_id""",
        (code,event_type,source_id),
    ).fetchall()
    candidates: list[tuple[str, dict[str, object]]] = []
    for coverage_id,start,end,status,provider_complete,evidence_json,evidence_sha in rows:
        if not (
            status == "COMPLETE" and provider_complete == 1
            and start <= required_start and end >= required_end
            and isinstance(evidence_json,str)
            and evidence_sha == _sha256(evidence_json)
        ):
            continue
        try:
            payload = json.loads(evidence_json)
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(payload,dict) and payload:
            candidates.append((str(coverage_id),payload))
    return candidates


def has_complete_adjustment_coverage(
    conn: sqlite3.Connection, *, code: str, event_type: EventType,
    source_id: str, required_start: str, required_end: str,
) -> bool:
    """Return true only when at least one valid COMPLETE record covers the range."""
    return bool(_complete_adjustment_coverage_candidates(
        conn, code=code, event_type=event_type, source_id=source_id,
        required_start=required_start, required_end=required_end,
    ))


def get_complete_adjustment_coverage_evidence(
    conn: sqlite3.Connection, *, code: str, event_type: EventType,
    source_id: str, required_start: str, required_end: str,
) -> dict[str, object] | None:
    """Return deterministic evidence, rejecting conflicting opening share bases."""
    candidates = _complete_adjustment_coverage_candidates(
        conn, code=code, event_type=event_type, source_id=source_id,
        required_start=required_start, required_end=required_end,
    )
    if not candidates:
        return None
    if event_type == "SHARE_CHANGE":
        opening_bases = {
            payload.get("initial_share_basis")
            for _,payload in candidates
            if isinstance(payload.get("initial_share_basis"),str)
            and payload.get("initial_share_basis").strip()
        }
        # Every qualifying proof must explicitly carry the same anchor.
        if len(opening_bases) != 1 or any(
            not isinstance(payload.get("initial_share_basis"),str)
            or not payload.get("initial_share_basis").strip()
            for _,payload in candidates
        ):
            return None
    # Candidate rows are ordered by immutable coverage_id, so identical
    # opening-basis proofs produce a stable result independent of row order.
    return candidates[0][1]

def load_verified_adjustment_events(
    conn: sqlite3.Connection, *, code: str, required_start: str,
    as_of_date: str, dividend_source_id: str, share_change_source_id: str,
):
    """Load only fully audited corporate actions for a bounded historical window.

    Both event classes must have COMPLETE coverage. Every event knowable as of
    the requested date is independently recalculated before it is returned.
    Future announcements are excluded to prevent look-ahead bias. Share-change
    basis identifiers must form one continuous chain; same-day multiple changes
    remain blocked because their execution sequence is not persisted.
    """
    from .dt3_1_1_core import DividendEvent, ShareChangeEvent

    _valid_date(required_start, "required_start")
    _valid_date(as_of_date, "as_of_date")
    if required_start > as_of_date:
        raise ValueError("required_start must not be after as_of_date")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code is required")
    if not isinstance(dividend_source_id, str) or not dividend_source_id.strip():
        raise ValueError("dividend_source_id is required")
    if not isinstance(share_change_source_id, str) or not share_change_source_id.strip():
        raise ValueError("share_change_source_id is required")

    for event_type, source_id in (
        ("CASH_DIVIDEND", dividend_source_id),
        ("SHARE_CHANGE", share_change_source_id),
    ):
        if not has_complete_adjustment_coverage(
            conn, code=code, event_type=event_type, source_id=source_id,
            required_start=required_start, required_end=as_of_date,
        ):
            raise ValueError(
                f"{event_type} history coverage is incomplete for {code}"
            )
        conflicts = find_adjustment_event_conflicts(
            conn, code=code, event_type=event_type, source_id=source_id,
        )
        if conflicts:
            raise ValueError(
                f"{event_type} event conflicts block adjustment: {','.join(conflicts)}"
            )

    share_coverage_evidence = get_complete_adjustment_coverage_evidence(
        conn, code=code, event_type="SHARE_CHANGE",
        source_id=share_change_source_id,
        required_start=required_start, required_end=as_of_date,
    )
    initial_share_basis = (
        share_coverage_evidence.get("initial_share_basis")
        if share_coverage_evidence is not None else None
    )
    if not isinstance(initial_share_basis, str) or not initial_share_basis.strip():
        raise ValueError(
            "SHARE_CHANGE coverage evidence requires initial_share_basis "
            "at required_start"
        )

    rows = conn.execute(
        """SELECT e.verified_event_id,e.event_type,e.event_id,e.event_date,
                  e.announcement_date,e.normalized_value,e.share_basis,
                  e.adjustment_factor,e.calculation_sha256,s.source_id
           FROM indicator_adjustment_verified_events e
           JOIN indicator_adjustment_event_sources s
             ON s.source_snapshot_id=e.source_snapshot_id
           WHERE e.code=? AND e.event_date>=? AND e.event_date<=?
             AND e.announcement_date<=?
             AND ((e.event_type='CASH_DIVIDEND' AND s.source_id=?)
               OR (e.event_type='SHARE_CHANGE' AND s.source_id=?))
           ORDER BY e.event_date,e.event_type,e.event_id,e.verified_event_id""",
        (code, required_start, as_of_date, as_of_date,
         dividend_source_id, share_change_source_id),
    ).fetchall()

    dividends_by_id: dict[str, tuple[object, ...]] = {}
    shares_by_id: dict[str, tuple[object, ...]] = {}
    for row in rows:
        (
            verified_id,event_type,event_id,event_date,announcement_date,
            normalized_value,share_basis,adjustment_factor,calculation_hash,
            source_id,
        ) = row
        expected_source = (
            dividend_source_id if event_type == "CASH_DIVIDEND"
            else share_change_source_id if event_type == "SHARE_CHANGE"
            else None
        )
        if expected_source is None or source_id != expected_source:
            raise ValueError(
                f"{event_type} event source does not match the covered source: {event_id}"
            )
        if not verify_adjustment_calculation(conn, verified_event_id=str(verified_id)):
            raise ValueError(
                f"independent adjustment calculation verification failed: {verified_id}"
            )
        identity = (
            event_date, announcement_date, normalized_value, share_basis,
            adjustment_factor, calculation_hash,
        )
        target = dividends_by_id if event_type == "CASH_DIVIDEND" else shares_by_id
        existing = target.get(str(event_id))
        if existing is not None and existing != identity:
            raise ValueError(f"duplicate event identity has inconsistent values: {event_id}")
        target[str(event_id)] = identity

    dividends = [
        DividendEvent(
            ex_date=date.fromisoformat(str(values[0])),
            cash_per_unit=float(values[2]),
            announcement_date=date.fromisoformat(str(values[1])),
            source_verified=True,
            share_basis=str(values[3]),
        )
        for values in dividends_by_id.values()
    ]
    share_rows = conn.execute(
        """SELECT e.event_id,e.event_date,e.announcement_date,e.normalized_value,
                  e.calculation_inputs_json
           FROM indicator_adjustment_verified_events e
           JOIN indicator_adjustment_event_sources s
             ON s.source_snapshot_id=e.source_snapshot_id
           WHERE e.code=? AND e.event_type='SHARE_CHANGE'
             AND e.event_date>=? AND e.event_date<=? AND e.announcement_date<=?
             AND s.source_id=?
           ORDER BY e.event_date,e.event_id,e.verified_event_id""",
        (code, required_start, as_of_date, as_of_date, share_change_source_id),
    ).fetchall()
    basis_events = []
    seen_basis_event_ids: set[str] = set()
    for event_id,event_date,announcement_date,raw_value,inputs_json in share_rows:
        if str(event_id) in seen_basis_event_ids:
            continue
        seen_basis_event_ids.add(str(event_id))
        inputs = json.loads(inputs_json)
        basis_events.append((
            str(event_id), str(event_date), str(announcement_date),
            float(raw_value), inputs.get("share_basis_before"), inputs.get("share_basis_after"),
        ))

    # The coverage evidence anchors the basis at required_start. Every
    # subsequent share change must continue that state; no event may invent
    # its own opening basis.
    basis_events.sort(key=lambda item: (item[1], item[0]))
    active_basis = initial_share_basis
    for item in basis_events:
        if item[4] != active_basis:
            raise ValueError(
                f"share-basis chain is discontinuous at event {item[0]}"
            )
        active_basis = item[5]

    # Reconstruct the basis active at each ex-date from the anchored state.
    for dividend in dividends:
        active_basis = initial_share_basis
        for item in basis_events:
            if item[1] < dividend.ex_date.isoformat():
                active_basis = item[5]
            else:
                break
        if dividend.share_basis != active_basis:
            raise ValueError(
                f"cash dividend share basis does not match active basis on {dividend.ex_date}"
            )

    shares = [
        ShareChangeEvent(
            effective_date=date.fromisoformat(item[1]),
            k=float(item[3]),
            announcement_date=date.fromisoformat(item[2]),
            source_verified=True,
        )
        for item in basis_events
    ]

    share_dates: set[date] = set()
    for event in shares:
        if event.effective_date in share_dates:
            raise ValueError(
                "multiple same-day share changes lack a persisted verified sequence"
            )
        share_dates.add(event.effective_date)

    return (
        sorted(dividends, key=lambda event: event.ex_date),
        sorted(shares, key=lambda event: event.effective_date),
    )
