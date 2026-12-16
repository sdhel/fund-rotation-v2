"""Daily official constituent-weight snapshot collection for CSI Dividend Index (000922).

The collector makes one detail request and at most one file request per run.
It does not enumerate guessed URLs or retry blocked file downloads.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import requests

from .db import connect

INDEX_CODE = "000922"
DETAIL_API_URL = (
    "https://www.csindex.com.cn/csindex-home/indexInfo/index-details-data"
)
WEIGHT_SUM_MIN = 99.95
WEIGHT_SUM_MAX = 100.05
REQUEST_TIMEOUT = (10, 30)


@dataclass(frozen=True, slots=True)
class ParsedWeightFile:
    index_code: str
    weight_date: str
    rows: tuple[tuple[str, str | None, float], ...]
    weight_sum_pct: float
    file_hash: str


@dataclass(frozen=True, slots=True)
class CollectionResult:
    audit_id: str
    status: str
    message: str
    weight_date: str | None = None
    row_count: int = 0


def initialize_index_weight_schema(conn: sqlite3.Connection) -> None:
    """Create append-only file-attempt audit and verified weight detail tables."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS index_weight_file_audit (
            audit_id TEXT PRIMARY KEY,
            index_code TEXT NOT NULL,
            attempt_date TEXT NOT NULL,
            retrieved_at TEXT NOT NULL,
            detail_api_url TEXT NOT NULL,
            source_file_url TEXT,
            http_status INTEGER,
            content_type TEXT,
            file_hash TEXT,
            weight_date TEXT,
            row_count INTEGER NOT NULL DEFAULT 0,
            unique_stock_count INTEGER NOT NULL DEFAULT 0,
            valid_weight_count INTEGER NOT NULL DEFAULT 0,
            weight_sum_pct REAL,
            audit_status TEXT NOT NULL,
            error_message TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_index_weight_audit_date
            ON index_weight_file_audit(index_code, attempt_date, retrieved_at);

        CREATE TABLE IF NOT EXISTS index_constituent_weights (
            index_code TEXT NOT NULL,
            weight_date TEXT NOT NULL,
            stock_code TEXT NOT NULL,
            stock_name TEXT,
            weight_pct REAL NOT NULL CHECK(weight_pct >= 0),
            source_audit_id TEXT NOT NULL
                REFERENCES index_weight_file_audit(audit_id),
            created_at TEXT NOT NULL,
            PRIMARY KEY(index_code, weight_date, stock_code)
        );

        CREATE INDEX IF NOT EXISTS idx_index_weights_date
            ON index_constituent_weights(index_code, weight_date);
        """
    )


def _column_name(columns: list[str], candidates: tuple[str, ...]) -> str:
    for candidate in candidates:
        for column in columns:
            if candidate in column:
                return column
    raise ValueError(f"missing required column; candidates={candidates}")


def _normalize_code(value: Any) -> str:
    if pd.isna(value):
        raise ValueError("empty constituent code")
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    if not text.isdigit():
        raise ValueError(f"invalid constituent code: {value!r}")
    return text.zfill(6)


def _normalize_date(value: Any) -> str:
    if pd.isna(value):
        raise ValueError("empty weight date")
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    if len(text) >= 10 and text[4] in "-/" and text[7] in "-/":
        try:
            return pd.to_datetime(text[:10], errors="raise").strftime("%Y-%m-%d")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid weight date: {value!r}") from exc
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) != 8:
        raise ValueError(f"invalid weight date: {value!r}")
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"


def parse_weight_excel(content: bytes) -> ParsedWeightFile:
    """Parse and validate a downloaded legacy XLS weight file in memory."""
    if not content.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise ValueError("response is not an OLE XLS file")
    frame = pd.read_excel(io.BytesIO(content), engine="xlrd")
    if frame.empty:
        raise ValueError("weight workbook contains no rows")

    columns = [str(column).strip() for column in frame.columns]
    frame.columns = columns
    index_col = _column_name(columns, ("指数代码", "Index Code"))
    date_col = _column_name(columns, ("日期Date", "日期", "Date"))
    code_col = _column_name(columns, ("成份券代码", "Constituent Code"))
    name_col = next(
        (column for column in columns if "成份券名称" in column or "Constituent Name" in column),
        None,
    )
    weight_col = _column_name(columns, ("权重", "Weight"))

    index_values = {
        str(value).strip().removesuffix(".0").zfill(6)
        for value in frame[index_col].dropna().tolist()
    }
    if index_values != {INDEX_CODE}:
        raise ValueError(f"unexpected index code values: {sorted(index_values)}")

    dates = {_normalize_date(value) for value in frame[date_col].dropna().tolist()}
    if len(dates) != 1:
        raise ValueError(f"weight date is missing or inconsistent: {sorted(dates)}")
    weight_date = next(iter(dates))

    rows: list[tuple[str, str | None, float]] = []
    seen: set[str] = set()
    for _, row in frame.iterrows():
        code = _normalize_code(row[code_col])
        if code in seen:
            raise ValueError(f"duplicate constituent code: {code}")
        seen.add(code)
        try:
            weight = float(row[weight_col])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid weight for {code}") from exc
        if not math.isfinite(weight) or weight < 0:
            raise ValueError(f"invalid non-negative finite weight for {code}")
        name = None if name_col is None or pd.isna(row[name_col]) else str(row[name_col]).strip()
        rows.append((code, name, weight))

    if not rows:
        raise ValueError("no valid constituent weights")
    weight_sum = sum(row[2] for row in rows)
    if not WEIGHT_SUM_MIN <= weight_sum <= WEIGHT_SUM_MAX:
        raise ValueError(
            f"weight sum outside tolerance: {weight_sum:.6f}% "
            f"(allowed {WEIGHT_SUM_MIN:.2f}-{WEIGHT_SUM_MAX:.2f}%)"
        )
    return ParsedWeightFile(
        index_code=INDEX_CODE,
        weight_date=weight_date,
        rows=tuple(rows),
        weight_sum_pct=weight_sum,
        file_hash=hashlib.sha256(content).hexdigest(),
    )


def _save_attempt(
    conn: sqlite3.Connection,
    *,
    audit_id: str,
    attempt_date: str,
    retrieved_at: str,
    source_file_url: str | None,
    http_status: int | None,
    content_type: str | None,
    status: str,
    error_message: str | None,
    parsed: ParsedWeightFile | None = None,
) -> None:
    initialize_index_weight_schema(conn)
    conn.execute(
        """INSERT INTO index_weight_file_audit
        (audit_id,index_code,attempt_date,retrieved_at,detail_api_url,
         source_file_url,http_status,content_type,file_hash,weight_date,
         row_count,unique_stock_count,valid_weight_count,weight_sum_pct,
         audit_status,error_message)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            audit_id, INDEX_CODE, attempt_date, retrieved_at, DETAIL_API_URL,
            source_file_url, http_status, content_type,
            parsed.file_hash if parsed else None,
            parsed.weight_date if parsed else None,
            len(parsed.rows) if parsed else 0,
            len({row[0] for row in parsed.rows}) if parsed else 0,
            len(parsed.rows) if parsed else 0,
            parsed.weight_sum_pct if parsed else None,
            status, error_message,
        ),
    )
    if parsed is None:
        conn.commit()
        return

    existing = conn.execute(
        """SELECT file_hash FROM index_weight_file_audit
           WHERE index_code=? AND weight_date=? AND audit_status='SUCCESS'
             AND file_hash IS NOT NULL AND audit_id<>?
           ORDER BY retrieved_at DESC LIMIT 1""",
        (INDEX_CODE, parsed.weight_date, audit_id),
    ).fetchone()
    if existing is not None:
        if str(existing[0]) == parsed.file_hash:
            conn.execute(
                "UPDATE index_weight_file_audit SET audit_status='UNCHANGED' WHERE audit_id=?",
                (audit_id,),
            )
            conn.commit()
            return
        conn.execute(
            "UPDATE index_weight_file_audit SET audit_status='CONFLICT', "
            "error_message=? WHERE audit_id=?",
            ("same weight_date has a different file hash; manual review required", audit_id),
        )
        conn.commit()
        return

    conn.executemany(
        """INSERT INTO index_constituent_weights
        (index_code,weight_date,stock_code,stock_name,weight_pct,source_audit_id,created_at)
        VALUES (?,?,?,?,?,?,?)""",
        [
            (INDEX_CODE, parsed.weight_date, code, name, weight, audit_id, retrieved_at)
            for code, name, weight in parsed.rows
        ],
    )
    conn.commit()


def collect_latest_weight_snapshot(
    conn: sqlite3.Connection,
    *,
    attempt_date: str | None = None,
    session: requests.Session | None = None,
) -> CollectionResult:
    """Attempt one official 000922 weight download; blocked responses are not retried."""
    now = datetime.now(timezone.utc)
    attempt_date = attempt_date or now.date().isoformat()
    retrieved_at = now.isoformat()
    audit_id = str(uuid.uuid4())
    http = session or requests.Session()
    source_url: str | None = None
    status_code: int | None = None
    content_type: str | None = None

    try:
        detail = http.get(
            DETAIL_API_URL,
            params={"fileLang": "2", "indexCode": INDEX_CODE},
            headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"},
            timeout=REQUEST_TIMEOUT,
        )
        status_code = detail.status_code
        content_type = detail.headers.get("Content-Type", "")
        detail.raise_for_status()
        payload = detail.json()
        weight_items = payload.get("data", {}).get("样本权重", [])
        if not weight_items or not isinstance(weight_items, list):
            raise ValueError("official detail response has no data.样本权重 item")
        source_url = weight_items[0].get("filePath")
        if not isinstance(source_url, str) or not source_url.startswith("https://"):
            raise ValueError("official detail response has invalid weight file URL")

        response = http.get(
            source_url,
            headers={
                "Accept": "application/vnd.ms-excel,application/octet-stream,*/*",
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://www.csindex.com.cn/",
            },
            timeout=REQUEST_TIMEOUT,
        )
        status_code = response.status_code
        content_type = response.headers.get("Content-Type", "")
        if status_code in (403, 405):
            _save_attempt(
                conn, audit_id=audit_id, attempt_date=attempt_date,
                retrieved_at=retrieved_at, source_file_url=source_url,
                http_status=status_code, content_type=content_type,
                status="BLOCKED", error_message="official file server denied access; no retry attempted",
            )
            return CollectionResult(audit_id, "BLOCKED", "官方文件服务器拒绝访问，本轮停止且未重试。")
        response.raise_for_status()
        parsed = parse_weight_excel(response.content)
        _save_attempt(
            conn, audit_id=audit_id, attempt_date=attempt_date,
            retrieved_at=retrieved_at, source_file_url=source_url,
            http_status=status_code, content_type=content_type,
            status="SUCCESS", error_message=None, parsed=parsed,
        )
        return CollectionResult(
            audit_id, "SUCCESS", "权重文件已通过结构和基础质量检查。",
            parsed.weight_date, len(parsed.rows),
        )
    except requests.RequestException as exc:
        _save_attempt(
            conn, audit_id=audit_id, attempt_date=attempt_date,
            retrieved_at=retrieved_at, source_file_url=source_url,
            http_status=status_code, content_type=content_type,
            status="HTTP_ERROR", error_message=str(exc),
        )
        return CollectionResult(audit_id, "HTTP_ERROR", str(exc))
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        _save_attempt(
            conn, audit_id=audit_id, attempt_date=attempt_date,
            retrieved_at=retrieved_at, source_file_url=source_url,
            http_status=status_code, content_type=content_type,
            status="PARSE_ERROR", error_message=str(exc),
        )
        return CollectionResult(audit_id, "PARSE_ERROR", str(exc))


def main() -> None:
    """Run one audited official-weight collection attempt using configured DB."""
    conn = connect()
    try:
        initialize_index_weight_schema(conn)
        result = collect_latest_weight_snapshot(conn)
        print(
            json.dumps(
                {
                    "audit_id": result.audit_id,
                    "status": result.status,
                    "message": result.message,
                    "weight_date": result.weight_date,
                    "row_count": result.row_count,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
