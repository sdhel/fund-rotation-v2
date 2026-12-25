"""Read-only assessment and controlled review of historical index quote batches."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.DT0.dt0_1_db import DEFAULT_DB_PATH

REPORT_VERSION = "index-quote-batch-review-v1"
REVIEWABLE_BATCH_STATES = {"PENDING_CALENDAR", "PENDING_REVIEW"}
ACCEPTED_INGESTION_STATES = {"SUCCESS", "PARTIAL"}
PRICE_FIELDS = ("open", "high", "low", "close")


def _db_path(*, apply: bool) -> Path:
    raw = os.environ.get("FUND_ROTATION_DB_PATH")
    if not raw:
        raise RuntimeError("FUND_ROTATION_DB_PATH must be explicitly set")
    path = Path(raw).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"database file does not exist: {path}")
    if apply and path == DEFAULT_DB_PATH.resolve():
        raise RuntimeError("refusing to write to the default formal database")
    return path


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def _connect_writable(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.as_posix()}?mode=rw"
    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _canonical_json(payload: object) -> str:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _same_number(left: object, right: object) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    try:
        a, b = float(left), float(right)
        return math.isfinite(a) and math.isfinite(b) and a == b
    except (TypeError, ValueError, OverflowError):
        return left is None and right is None


def _normalized_date(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if len(candidate) == 8 and candidate.isascii() and candidate.isdigit():
        return f"{candidate[:4]}-{candidate[4:6]}-{candidate[6:]}"
    if len(candidate) >= 10:
        candidate = candidate[:10]
    try:
        return datetime.strptime(candidate, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def _ohlc_status(payload: dict[str, Any]) -> tuple[str, str | None]:
    values: dict[str, float] = {}
    for field in PRICE_FIELDS:
        value = payload.get(field)
        if value is None:
            return "INVALID", f"MISSING_{field.upper()}"
        if isinstance(value, bool):
            return "INVALID", f"INVALID_TYPE_{field.upper()}"
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return "INVALID", f"NON_NUMERIC_{field.upper()}"
        if not math.isfinite(number):
            return "INVALID", f"NON_FINITE_{field.upper()}"
        if number <= 0:
            return "INVALID", f"NON_POSITIVE_{field.upper()}"
        values[field] = number
    if values["high"] < max(values["open"], values["low"], values["close"]):
        return "INVALID", "INVALID_OHLC_HIGH"
    if values["low"] > min(values["open"], values["high"], values["close"]):
        return "INVALID", "INVALID_OHLC_LOW"
    return "VALID", None


def _read_raw_source_row(payload: dict[str, Any]) -> tuple[str, str | None]:
    raw_text = payload.get("source_row_json")
    if not isinstance(raw_text, str):
        return "PENDING_REVIEW", "RAW_SOURCE_ROW_MISSING"
    try:
        raw = json.loads(raw_text)
    except (TypeError, json.JSONDecodeError):
        return "PENDING_REVIEW", "RAW_SOURCE_ROW_UNPARSEABLE"
    if not isinstance(raw, dict):
        return "PENDING_REVIEW", "RAW_SOURCE_ROW_NOT_OBJECT"
    raw_date = _normalized_date(raw.get("date"))
    if raw_date is None:
        return "PENDING_REVIEW", "RAW_SOURCE_DATE_UNVERIFIABLE"
    if raw_date != payload.get("trade_date"):
        return "INVALID", "RAW_SOURCE_DATE_MISMATCH"
    for field in PRICE_FIELDS:
        if field not in raw or raw[field] is None:
            return "PENDING_REVIEW", f"RAW_SOURCE_{field.upper()}_MISSING"
        if not _same_number(raw[field], payload.get(field)):
            return "INVALID", f"RAW_SOURCE_{field.upper()}_MISMATCH"
    return "VALID", None


def _batch_row(conn: sqlite3.Connection, batch_id: str) -> sqlite3.Row:
    row = conn.execute(
        """SELECT b.*,m.source_symbol AS master_source_symbol,
                  m.source_id AS master_source_id
           FROM index_quote_ingestion_batches b
           JOIN index_master m ON m.index_code=b.index_code
           WHERE b.batch_id=?""",
        (batch_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"index batch not found or index master missing: {batch_id}")
    return row


def list_batches(conn: sqlite3.Connection) -> dict[str, object]:
    rows = conn.execute(
        """SELECT b.batch_id,b.index_code,b.requested_start,b.requested_end,b.fetched_at,
                  b.ingestion_status,b.quality_status,b.raw_row_count,
                  b.persisted_record_count,b.rejected_record_count,
                  (SELECT COUNT(*) FROM index_quote_ingestion_records r
                   WHERE r.batch_id=b.batch_id) AS actual_audit_count,
                  (SELECT COUNT(*) FROM index_quote_ingestion_rejections x
                   WHERE x.batch_id=b.batch_id) AS actual_rejection_count
           FROM index_quote_ingestion_batches b
           ORDER BY b.index_code,b.fetched_at,b.batch_id"""
    ).fetchall()
    return {
        "report_version": REPORT_VERSION,
        "batch_count": len(rows),
        "batches": [dict(row) for row in rows],
    }


def build_batch_report(conn: sqlite3.Connection, batch_id: str) -> dict[str, object]:
    batch = _batch_row(conn, batch_id)
    audits = conn.execute(
        """SELECT batch_id,index_code,trade_date,source_record_ref,source_row_json,
                  ingestion_validation,quality_status,quality_reason,created_at
           FROM index_quote_ingestion_records
           WHERE batch_id=?
           ORDER BY index_code,trade_date""",
        (batch_id,),
    ).fetchall()
    rejections = conn.execute(
        """SELECT source_row_index,source_row_json,rejection_reason
           FROM index_quote_ingestion_rejections
           WHERE batch_id=? ORDER BY source_row_index""",
        (batch_id,),
    ).fetchall()

    actual_audit_count = len(audits)
    actual_rejection_count = len(rejections)
    raw_count = int(batch["raw_row_count"])
    persisted_count = int(batch["persisted_record_count"])
    rejected_count = int(batch["rejected_record_count"])
    batch_issues: list[str] = []
    batch_hard_failures: list[str] = []

    if batch["source_id"] != batch["master_source_id"]:
        batch_hard_failures.append("BATCH_SOURCE_ID_MISMATCH")
    if batch["source_symbol"] != batch["master_source_symbol"]:
        batch_hard_failures.append("BATCH_SOURCE_SYMBOL_MISMATCH")
    start = str(batch["requested_start"])
    end = str(batch["requested_end"])
    if (
        len(start) != 8 or not start.isdigit()
        or len(end) != 8 or not end.isdigit()
        or start > end
    ):
        batch_hard_failures.append("INVALID_REQUESTED_DATE_RANGE")
    if persisted_count != actual_audit_count:
        batch_hard_failures.append("PERSISTED_RECORD_COUNT_MISMATCH")
    if rejected_count != actual_rejection_count:
        batch_hard_failures.append("REJECTED_RECORD_COUNT_MISMATCH")
    if raw_count < actual_audit_count + actual_rejection_count:
        batch_hard_failures.append("RAW_ROW_COUNT_SMALLER_THAN_AUDIT_PLUS_REJECTIONS")
    elif raw_count > actual_audit_count + actual_rejection_count:
        batch_issues.append("RAW_ROW_COUNT_HAS_UNEXPLAINED_REMAINDER")
    if actual_rejection_count:
        batch_issues.append("BATCH_HAS_REJECTED_SOURCE_ROWS")
    if batch["ingestion_status"] not in ACCEPTED_INGESTION_STATES:
        batch_issues.append("INGESTION_STATUS_NOT_COMPLETE")
    if actual_audit_count == 0:
        batch_issues.append("BATCH_HAS_NO_AUDIT_ROWS")

    record_reports: list[dict[str, object]] = []
    row_statuses: dict[str, tuple[str, str | None]] = {}
    all_copy_checks: list[dict[str, object]] = []
    for audit in audits:
        code = str(audit["index_code"])
        trade_date = str(audit["trade_date"])
        record_key = f"{code}|{trade_date}"
        hard: list[str] = []
        pending: list[str] = []
        proposed_status = "VALID"
        try:
            payload = json.loads(str(audit["source_row_json"]))
        except (TypeError, json.JSONDecodeError):
            payload = None
        if not isinstance(payload, dict):
            hard.append("NORMALIZED_SOURCE_JSON_INVALID")
        else:
            if code != batch["index_code"] or payload.get("index_code") != code or payload.get("trade_date") != trade_date:
                hard.append("NORMALIZED_IDENTITY_MISMATCH")
            compact_date = trade_date.replace("-", "")
            if not (start <= compact_date <= end):
                hard.append("AUDIT_DATE_OUTSIDE_BATCH_RANGE")
            digest = _sha256(str(audit["source_row_json"]))
            if audit["source_record_ref"] != f"sha256:{digest}":
                hard.append("SOURCE_SHA256_MISMATCH")
            ohlc_status, ohlc_reason = _ohlc_status(payload)
            if ohlc_status == "INVALID":
                hard.append(ohlc_reason or "INVALID_OHLC")
            raw_status, raw_reason = _read_raw_source_row(payload)
            if raw_status == "INVALID":
                hard.append(raw_reason or "RAW_SOURCE_MISMATCH")
            elif raw_status == "PENDING_REVIEW":
                pending.append(raw_reason or "RAW_SOURCE_UNVERIFIABLE")
            if (
                payload.get("open") != payload.get("open")
                or payload.get("high") != payload.get("high")
                or payload.get("low") != payload.get("low")
                or payload.get("close") != payload.get("close")
            ):
                hard.append("NON_FINITE_NORMALIZED_OHLC")
        if audit["ingestion_validation"] != "PASS":
            hard.append("INGESTION_VALIDATION_NOT_PASS")
        if audit["quality_status"] == "INVALID":
            hard.append("CURRENT_AUDIT_ROW_INVALID")
        elif audit["quality_status"] not in {"PENDING_CALENDAR", "PENDING_REVIEW", "VALID"}:
            hard.append("CURRENT_AUDIT_ROW_HAS_UNKNOWN_QUALITY_STATUS")
        if audit["quality_reason"] and audit["quality_status"] == "INVALID":
            hard.append(f"CURRENT_AUDIT_REASON:{audit['quality_reason']}")

        quote = conn.execute(
            """SELECT open,high,low,close,source_batch_id,source_record_ref,
                      quality_status,quality_reason
               FROM daily_index_quotes WHERE index_code=? AND trade_date=?""",
            (code, trade_date),
        ).fetchone()
        if quote is None:
            hard.append("DAILY_INDEX_QUOTE_MISSING")
        else:
            if payload is not None and isinstance(payload, dict):
                for field, offset in zip(PRICE_FIELDS, range(4)):
                    if not _same_number(payload.get(field), quote[offset]):
                        hard.append(f"MAIN_QUOTE_{field.upper()}_MISMATCH")
            if quote[5] != audit["source_record_ref"]:
                hard.append("MAIN_QUOTE_SOURCE_REF_MISMATCH")
            if quote[6] == "INVALID":
                hard.append("MAIN_QUOTE_INVALID")
            if quote[7] and quote[6] == "INVALID":
                hard.append(f"MAIN_QUOTE_REASON:{quote[7]}")

        copies = conn.execute(
            """SELECT r.batch_id,r.source_record_ref,r.source_row_json,
                      b.source_id,b.source_symbol,b.requested_start,b.requested_end,
                      b.index_code
               FROM index_quote_ingestion_records r
               JOIN index_quote_ingestion_batches b ON b.batch_id=r.batch_id
               WHERE r.index_code=? AND r.trade_date=?
               ORDER BY r.batch_id""",
            (code, trade_date),
        ).fetchall()
        copy_refs = {str(copy["source_record_ref"]) for copy in copies}
        copy_json = {str(copy["source_row_json"]) for copy in copies}
        if not copies:
            hard.append("CROSS_BATCH_AUDIT_COPY_MISSING")
        if len(copy_refs) > 1 or len(copy_json) > 1:
            hard.append("CROSS_BATCH_AUDIT_COPY_CONFLICT")
        if quote is not None:
            if str(quote[4]) not in {str(copy["batch_id"]) for copy in copies}:
                hard.append("MAIN_QUOTE_SOURCE_BATCH_NOT_FOUND")
            else:
                main_copy = next(
                    (copy for copy in copies if str(copy["batch_id"]) == str(quote[4])),
                    None,
                )
                if main_copy is None or str(main_copy["source_record_ref"]) != str(quote[5]):
                    hard.append("MAIN_QUOTE_SOURCE_BATCH_REF_MISMATCH")

        for copy in copies:
            compact_date = trade_date.replace("-", "")
            if (
                copy["index_code"] != code
                or copy["source_id"] != batch["master_source_id"]
                or copy["source_symbol"] != batch["master_source_symbol"]
                or not (
                    isinstance(copy["requested_start"], str)
                    and isinstance(copy["requested_end"], str)
                    and copy["requested_start"] <= compact_date <= copy["requested_end"]
                )
            ):
                hard.append(f"CROSS_BATCH_METADATA_MISMATCH:{copy['batch_id']}")
        all_copy_checks.append({
            "index_code": code,
            "trade_date": trade_date,
            "copy_count": len(copies),
            "copies": [
                {
                    "batch_id": str(copy["batch_id"]),
                    "source_record_ref": str(copy["source_record_ref"]),
                    "source_row_json_sha256": _sha256(str(copy["source_row_json"])),
                    "source_id": str(copy["source_id"]),
                    "source_symbol": str(copy["source_symbol"]),
                    "requested_start": str(copy["requested_start"]),
                    "requested_end": str(copy["requested_end"]),
                }
                for copy in copies
            ],
            "all_copies_identical": len(copy_refs) <= 1 and len(copy_json) <= 1,
        })

        if hard:
            proposed_status = "INVALID"
        elif pending:
            proposed_status = "PENDING_REVIEW"
        row_statuses[record_key] = (
            proposed_status,
            ";".join(sorted(set(hard + pending))) if hard or pending else None,
        )
        record_reports.append({
            "batch_id": batch_id,
            "index_code": code,
            "trade_date": trade_date,
            "source_record_ref": audit["source_record_ref"],
            "source_row_json_sha256": _sha256(str(audit["source_row_json"])),
            "current_quality_status": audit["quality_status"],
            "main_quote": None if quote is None else {
                "source_batch_id": str(quote[4]),
                "source_record_ref": str(quote[5]),
                "quality_status": str(quote[6]),
                "quality_reason": quote[7],
            },
            "proposed_quality_status": proposed_status,
            "reasons": sorted(set(hard + pending)),
            "hash_basis": "canonical IndexQuoteRecord JSON UTF-8 bytes; not raw HTTP response bytes",
        })

    rejection_reports: list[dict[str, object]] = []
    for rejection in rejections:
        raw: object = None
        reason = str(rejection["rejection_reason"] or "")
        if not reason:
            batch_hard_failures.append(
                f"REJECTION_REASON_MISSING:{rejection['source_row_index']}"
            )
        try:
            raw = json.loads(str(rejection["source_row_json"]))
            if not isinstance(raw, dict):
                raise ValueError("not object")
        except (TypeError, ValueError, json.JSONDecodeError):
            batch_issues.append(
                f"REJECTION_SOURCE_JSON_UNPARSEABLE:{rejection['source_row_index']}"
            )
        rejection_reports.append({
            "source_row_index": int(rejection["source_row_index"]),
            "rejection_reason": reason,
            "source_row_json_sha256": _sha256(str(rejection["source_row_json"])),
            "source_json_parseable": isinstance(raw, dict),
        })

    if batch_hard_failures or any(status == "INVALID" for status, _ in row_statuses.values()):
        batch_status = "INVALID"
    elif batch_issues or any(status != "VALID" for status, _ in row_statuses.values()):
        batch_status = "PENDING_REVIEW"
    else:
        batch_status = "VALID"

    if batch_status == "INVALID":
        source_audit_status = "FAIL"
    elif batch_status == "PENDING_REVIEW":
        source_audit_status = "PENDING_REVIEW"
    else:
        source_audit_status = "PASS"

    payload = {
        "report_version": REPORT_VERSION,
        "batch": {
            "batch_id": batch_id,
            "index_code": batch["index_code"],
            "source_id": batch["source_id"],
            "source_symbol": batch["source_symbol"],
            "requested_start": batch["requested_start"],
            "requested_end": batch["requested_end"],
            "ingestion_status": batch["ingestion_status"],
            "current_quality_status": batch["quality_status"],
        },
        "counts": {
            "raw_row_count": raw_count,
            "persisted_record_count": persisted_count,
            "actual_audit_record_count": actual_audit_count,
            "rejected_record_count": rejected_count,
            "actual_rejection_count": actual_rejection_count,
            "main_quote_rows_for_batch": int(conn.execute(
                "SELECT COUNT(*) FROM daily_index_quotes WHERE source_batch_id=?",
                (batch_id,),
            ).fetchone()[0]),
            "audited_unique_dates": len({str(row["trade_date"]) for row in audits}),
        },
        "count_issues": sorted(set(batch_hard_failures + batch_issues)),
        "records": record_reports,
        "rejections": rejection_reports,
        "cross_batch_copy_checks": all_copy_checks,
        "proposed_batch_quality_status": batch_status,
        "source_audit_status": source_audit_status,
        "write_allowed": batch["quality_status"] in REVIEWABLE_BATCH_STATES,
    }
    canonical = _canonical_json(payload)
    return {**payload, "report_sha256": _sha256(canonical)}


def build_batch_summary(report: dict[str, object]) -> dict[str, object]:
    """Return a compact display projection without changing the full report or its SHA."""
    records = report.get("records", [])
    rejections = report.get("rejections", [])
    copy_checks = report.get("cross_batch_copy_checks", [])
    if not isinstance(records, list) or not isinstance(rejections, list) or not isinstance(copy_checks, list):
        raise ValueError("invalid batch report structure")

    record_status_counts = {"VALID": 0, "INVALID": 0, "PENDING_REVIEW": 0}
    reason_counts: dict[str, int] = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("invalid record report entry")
        status = str(record.get("proposed_quality_status", "UNKNOWN"))
        record_status_counts[status] = record_status_counts.get(status, 0) + 1
        reasons = record.get("reasons", [])
        if isinstance(reasons, list):
            for reason in reasons:
                key = str(reason)
                reason_counts[key] = reason_counts.get(key, 0) + 1

    dates_with_multiple_copies = 0
    dates_with_conflicts = 0
    total_copies_checked = 0
    for check in copy_checks:
        if not isinstance(check, dict):
            raise ValueError("invalid cross-batch copy check entry")
        copy_count = int(check.get("copy_count", 0))
        total_copies_checked += copy_count
        if copy_count > 1:
            dates_with_multiple_copies += 1
        if check.get("all_copies_identical") is not True:
            dates_with_conflicts += 1

    batch = report.get("batch")
    counts = report.get("counts")
    if not isinstance(batch, dict) or not isinstance(counts, dict):
        raise ValueError("invalid batch report metadata")
    count_issues = report.get("count_issues", [])
    return {
        "report_version": report.get("report_version"),
        "batch": dict(batch),
        "counts": dict(counts),
        "record_quality_counts": record_status_counts,
        "cross_batch_copy_summary": {
            "dates_checked": len(copy_checks),
            "total_copies_checked": total_copies_checked,
            "dates_with_multiple_copies": dates_with_multiple_copies,
            "dates_with_conflicts": dates_with_conflicts,
        },
        "rejection_summary": {
            "rejection_count": len(rejections),
            "reason_codes": sorted({
                str(item.get("rejection_reason") or "REJECTION_REASON_MISSING")
                for item in rejections if isinstance(item, dict)
            }),
        },
        "count_issues": list(count_issues) if isinstance(count_issues, list) else [],
        "record_reason_counts": dict(sorted(reason_counts.items())),
        "proposed_batch_quality_status": report.get("proposed_batch_quality_status"),
        "source_audit_status": report.get("source_audit_status"),
        "write_allowed": report.get("write_allowed"),
        "report_sha256": report.get("report_sha256"),
    }



def apply_batch_report(
    conn: sqlite3.Connection,
    *,
    batch_id: str,
    expected_report_sha256: str,
) -> dict[str, object]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        batch = _batch_row(conn, batch_id)
        if batch["quality_status"] not in REVIEWABLE_BATCH_STATES:
            raise RuntimeError(
                f"batch state is not reviewable: {batch['quality_status']}"
            )
        report = build_batch_report(conn, batch_id)
        if report["report_sha256"] != expected_report_sha256:
            raise RuntimeError("review report SHA-256 mismatch; database changed or report is stale")
        resulting_status = str(report["proposed_batch_quality_status"])
        source_audit_status = str(report["source_audit_status"])
        previous_status = str(batch["quality_status"])
        report_json = _canonical_json(report)
        review_id = str(uuid.uuid4())
        reviewed_at = datetime.now(timezone.utc).isoformat()

        updated_batches = conn.execute(
            """UPDATE index_quote_ingestion_batches
               SET quality_status=? WHERE batch_id=? AND quality_status=?""",
            (resulting_status, batch_id, previous_status),
        ).rowcount
        if updated_batches != 1:
            raise RuntimeError("batch status update count mismatch")

        updated_records = 0
        updated_quotes = 0
        for record in report["records"]:
            key = f"{record['index_code']}|{record['trade_date']}"
            status, reason = _row_status_from_report(record)
            updated_records += conn.execute(
                """UPDATE index_quote_ingestion_records
                   SET quality_status=?,quality_reason=?
                   WHERE batch_id=? AND index_code=? AND trade_date=?""",
                (status, reason, batch_id, record["index_code"], record["trade_date"]),
            ).rowcount
            updated_quotes += conn.execute(
                """UPDATE daily_index_quotes
                   SET quality_status=?,quality_reason=?
                   WHERE index_code=? AND trade_date=? AND source_batch_id=?""",
                (status, reason, record["index_code"], record["trade_date"], batch_id),
            ).rowcount

        expected_records = len(report["records"])
        if updated_records != expected_records:
            raise RuntimeError(
                f"audit row update count mismatch: expected={expected_records}, actual={updated_records}"
            )
        conn.execute(
            """INSERT INTO index_quote_batch_reviews
               (review_id,batch_id,reviewed_at,previous_batch_quality_status,
                resulting_batch_quality_status,source_audit_status,report_sha256,
                report_json,operator_confirmation)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                review_id,batch_id,reviewed_at,previous_status,resulting_status,
                source_audit_status,expected_report_sha256,report_json,
                "explicit --confirm supplied",
            ),
        )
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("foreign-key check failed during batch review")
        conn.commit()
        return {
            "review_id": review_id,
            "batch_id": batch_id,
            "previous_quality_status": previous_status,
            "resulting_quality_status": resulting_status,
            "source_audit_status": source_audit_status,
            "updated_audit_records": updated_records,
            "updated_main_quote_rows": updated_quotes,
            "review_log_rows_added": 1,
            "report_sha256": expected_report_sha256,
        }
    except Exception:
        conn.rollback()
        raise


def _row_status_from_report(record: dict[str, object]) -> tuple[str, str | None]:
    status = str(record["proposed_quality_status"])
    reasons = record.get("reasons")
    reason = ";".join(str(value) for value in reasons) if reasons else None
    return status, reason


def main() -> None:
    parser = argparse.ArgumentParser(description="指数历史行情批次只读复核与受控状态写入")
    parser.add_argument("--list", action="store_true", help="只读列出所有指数行情批次")
    parser.add_argument("--batch-id", help="只读生成单个批次的复核报告；配合--apply时执行写入")
    parser.add_argument("--apply", action="store_true", help="应用单批次复核报告，必须同时提供--batch-id")
    parser.add_argument("--report-sha256", help="apply时必须提供只读报告SHA-256")
    parser.add_argument("--confirm", action="store_true", help="明确确认单批次状态写入")
    parser.add_argument(
        "--full-report", action="store_true",
        help="输出完整逐条JSON报告；仅与只读--batch-id组合",
    )
    args = parser.parse_args()

    try:
        if args.list and (
            args.apply or args.batch_id or args.report_sha256 or args.confirm or args.full_report
        ):
            raise ValueError("--list cannot be combined with review, full-report or apply arguments")
        if args.full_report and (args.apply or not args.batch_id):
            raise ValueError("--full-report requires read-only --batch-id and cannot be combined with --apply")
        if not args.apply and (args.report_sha256 or args.confirm):
            raise ValueError("--report-sha256 and --confirm are valid only with --apply")
        if not args.list and not args.batch_id:
            raise ValueError("specify --list or --batch-id")
        if args.apply:
            if not args.batch_id or not args.report_sha256 or not args.confirm:
                raise ValueError("--apply requires --batch-id, --report-sha256 and --confirm")
            path = _db_path(apply=True)
            conn = _connect_writable(path)
            try:
                result = apply_batch_report(
                    conn,
                    batch_id=args.batch_id,
                    expected_report_sha256=args.report_sha256,
                )
            finally:
                conn.close()
            print(_canonical_json(result))
            return

        path = _db_path(apply=False)
        conn = _connect_readonly(path)
        try:
            if args.list:
                result = list_batches(conn)
            else:
                full_report = build_batch_report(conn, args.batch_id)
                result = full_report if args.full_report else build_batch_summary(full_report)
        finally:
            conn.close()
        print(_canonical_json(result))
    except Exception as exc:
        print(f"[复核失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
