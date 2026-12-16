import argparse
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from collections.abc import Iterator, Sequence
from typing import TypeAlias, cast

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from .acquisition import is_rate_limit_error, validate_date_range, validate_sleep
from .db import connect
from .quote_audit import (
    QuoteIngestionRecord,
    QuoteIngestionRejection,
    save_quote_ingestion_batch,
)

QuoteRecord: TypeAlias = tuple[
    str, str, float, float, float, float, float | None, float | None
]


@dataclass(frozen=True, slots=True)
class QuoteParseResult:
    records: list[QuoteRecord]
    rejections: list[QuoteIngestionRejection]
    raw_row_count: int


_TX_COLUMN_MAP = {
    "date": "日期",
    "open": "开盘",
    "high": "最高",
    "low": "最低",
    "close": "收盘",
    "volume": "成交量",
    "amount": "成交额",
}


def to_tx_symbol(code: str) -> str:
    """把 6 位 ETF 代码转换成腾讯源需要的 sh/sz 前缀格式。"""
    if len(code) != 6 or not code.isdigit():
        raise ValueError(f"ETF代码格式错误：{code}")
    prefix = "sh" if code.startswith(("5", "6")) else "sz"
    return f"{prefix}{code}"


def fetch_from_tencent(code: str, start_date: str, end_date: str) -> pd.DataFrame:
    """从腾讯财经获取日线行情，并统一列名为中文。"""
    df = ak.stock_zh_a_hist_tx(
        symbol=to_tx_symbol(code),
        start_date=start_date,
        end_date=end_date,
        adjust="",
    )
    return df.rename(columns=_TX_COLUMN_MAP)


def fetch_from_eastmoney(code: str, start_date: str, end_date: str) -> pd.DataFrame:
    """从东方财富获取日线行情。保留为备用来源，不参与本采集入口。"""
    return ak.fund_etf_hist_em(
        symbol=code,
        period="daily",
        start_date=start_date,
        end_date=end_date,
        adjust="",
    )


def to_float(value: object) -> float | None:
    """将行情数值安全转换为float，缺失值返回None。"""
    if value is None or bool(pd.isna(value)):  # pyright: ignore[reportUnknownMemberType]
        return None
    return float(cast(str | float | int, value))


def _json_safe(value: object) -> object:
    """Convert pandas/numpy scalar values into strict JSON-compatible values."""
    if value is None:
        return None
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "isoformat"):
        return cast(object, value.isoformat())  # type: ignore[union-attr]
    if hasattr(value, "item"):
        return cast(object, value.item())  # type: ignore[union-attr]
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _source_row_json(code: str, row: pd.Series) -> str:
    import json

    payload = {
        "code": code,
        "source_row": {
            str(key): _json_safe(value) for key, value in row.to_dict().items()
        },
    }
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    )


def parse_tencent_frame(
    code: str,
    df: pd.DataFrame,
    start_date: str,
    end_date: str,
) -> QuoteParseResult:
    """Preserve each returned DataFrame row as accepted quote or explicit rejection."""
    required = ["日期", "开盘", "最高", "最低", "收盘", "成交量", "成交额"]
    missing = [column for column in required if column not in df.columns]
    if missing and not df.empty:
        raise ValueError(f"腾讯行情字段缺失：{missing}")

    start = pd.to_datetime(start_date, format="%Y%m%d")
    end = pd.to_datetime(end_date, format="%Y%m%d")
    records: list[QuoteRecord] = []
    rejections: list[QuoteIngestionRejection] = []

    for row_index, (_, row) in enumerate(df.iterrows()):
        row_json = _source_row_json(code, row)
        raw_date = row["日期"]
        if raw_date is None or bool(pd.isna(raw_date)):
            rejections.append(QuoteIngestionRejection(
                row_index, row_json, "MISSING_TRADE_DATE"
            ))
            continue

        trade_date = pd.to_datetime(str(raw_date), errors="coerce")
        if pd.isna(trade_date):
            rejections.append(QuoteIngestionRejection(
                row_index, row_json, "UNPARSEABLE_TRADE_DATE"
            ))
            continue
        if trade_date < start or trade_date > end:
            rejections.append(QuoteIngestionRejection(
                row_index, row_json, "OUTSIDE_REQUESTED_DATE_RANGE"
            ))
            continue

        open_price = to_float(row["开盘"])
        high_price = to_float(row["最高"])
        low_price = to_float(row["最低"])
        close_price = to_float(row["收盘"])
        if any(value is None for value in (
            open_price, high_price, low_price, close_price
        )):
            rejections.append(QuoteIngestionRejection(
                row_index, row_json, "MISSING_OR_NON_NUMERIC_OHLC"
            ))
            continue

        volume = to_float(row["成交量"])
        amount = to_float(row["成交额"])
        records.append((
            code,
            trade_date.strftime("%Y-%m-%d"),
            cast(float, open_price),
            cast(float, high_price),
            cast(float, low_price),
            cast(float, close_price),
            volume,
            amount,
        ))

    return QuoteParseResult(records, rejections, len(df))


def fetch_one_result(code: str, start_date: str, end_date: str) -> QuoteParseResult:
    """Fetch one ETF and return accepted rows plus explicit parser rejections."""
    df = fetch_from_tencent(code, start_date, end_date)
    return parse_tencent_frame(code, df, start_date, end_date)


def fetch_one(code: str, start_date: str, end_date: str) -> list[QuoteRecord]:
    """Compatibility wrapper returning only accepted normalized quote rows."""
    return fetch_one_result(code, start_date, end_date).records


def save_quotes(
    records: Sequence[QuoteRecord],
    requested_start: str,
    requested_end: str,
    *,
    rejections: Sequence[QuoteIngestionRejection] = (),
    raw_row_count: int | None = None,
    ingestion_status: str | None = None,
    note: str | None = None,
    error_type: str | None = None,
    error_message: str | None = None,
) -> tuple[str, int]:
    """Persist quote rows and request audit in one SQLite transaction."""
    audit_records = [QuoteIngestionRecord(*record) for record in records]
    conn = connect()
    try:
        return save_quote_ingestion_batch(
            conn,
            audit_records,
            requested_start,
            requested_end,
            rejections=rejections,
            raw_row_count=raw_row_count,
            ingestion_status=ingestion_status,
            note=note,
            error_type=error_type,
            error_message=error_message,
        )
    finally:
        conn.close()


def iter_date_chunks(start_date: str, end_date: str, chunk_days: int) -> Iterator[tuple[str, str]]:
    """Yield inclusive, non-overlapping calendar-date chunks."""
    if chunk_days < 1:
        raise ValueError("chunk_days must be at least 1")
    start = date.fromisoformat(f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}")
    end = date.fromisoformat(f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}")
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=chunk_days - 1), end)
        yield cursor.strftime("%Y%m%d"), chunk_end.strftime("%Y%m%d")
        cursor = chunk_end + timedelta(days=1)


def completed_chunk_exists(
    conn: object, code: str, start_date: str, end_date: str
) -> bool:
    """Skip only a fully returned, rejection-free chunk with complete calendar coverage.

    Calendar coverage is used to establish the expected session dates. The
    function does not change any audit or quote rows.
    """
    import sqlite3

    if not isinstance(conn, sqlite3.Connection):
        raise TypeError("conn must be sqlite3.Connection")
    start = f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:]}"
    end = f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:]}"
    versions = conn.execute(
        """SELECT version_id FROM exchange_calendar_versions
           WHERE exchange='SSE' AND status='VERIFIED'
             AND valid_from<=? AND valid_to>=?""",
        (start, end),
    ).fetchall()
    if len(versions) != 1:
        return False
    version_id = str(versions[0][0])
    expected_dates = {
        str(row[0]) for row in conn.execute(
            """SELECT calendar_date FROM exchange_calendar_days
               WHERE version_id=? AND is_trading_day=1
                 AND calendar_date BETWEEN ? AND ?""",
            (version_id, start, end),
        ).fetchall()
    }
    if not expected_dates:
        return False

    candidates = conn.execute(
        """SELECT batch_id,raw_row_count,persisted_record_count,
                  rejected_record_count,ingestion_status
           FROM quote_ingestion_batches
           WHERE source_id='akshare.stock_zh_a_hist_tx'
             AND requested_start=? AND requested_end=?
             AND ingestion_status='SUCCESS'
           ORDER BY fetched_at DESC""",
        (start_date, end_date),
    ).fetchall()
    for batch_id, raw_count, persisted_count, rejected_count, status in candidates:
        if status != "SUCCESS" or raw_count != len(expected_dates):
            continue
        if persisted_count != len(expected_dates) or rejected_count != 0:
            continue
        rows = conn.execute(
            """SELECT trade_date FROM quote_ingestion_records
               WHERE batch_id=? AND code=?""",
            (batch_id, code),
        ).fetchall()
        returned_dates = {str(row[0]) for row in rows}
        if len(rows) == len(expected_dates) and returned_dates == expected_dates:
            return True
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="基金轮动 V2.0 ETF历史行情分段采集")
    _ = parser.add_argument("--start", default="20260101", help="开始日期，例如20260101")
    _ = parser.add_argument(
        "--end", default=datetime.now().strftime("%Y%m%d"),
        help="结束日期，例如20261216",
    )
    _ = parser.add_argument(
        "--sleep", type=float, default=2.0,
        help="每次请求之间的间隔秒数，默认2秒",
    )
    _ = parser.add_argument(
        "--code", help="只采集指定ETF，例如159742；省略时采集数据库全部ETF",
    )
    _ = parser.add_argument(
        "--chunk-days", type=int, default=31,
        help="每次请求覆盖的自然日天数，默认31天",
    )
    _ = parser.add_argument(
        "--resume", action="store_true",
        help="跳过已有完整成功批次；只在已审核交易日历可确定预期交易日时跳过",
    )
    args = parser.parse_args()

    try:
        start, end = validate_date_range(cast(str, args.start), cast(str, args.end))
        sleep_seconds = validate_sleep(cast(float, args.sleep))
        if args.chunk_days < 1:
            raise ValueError("--chunk-days必须至少为1")
        chunks = list(iter_date_chunks(start, end, args.chunk_days))
    except ValueError as exc:
        parser.error(str(exc))

    conn = connect()
    try:
        etfs = cast(
            list[tuple[str]],
            conn.execute("SELECT code FROM etf_master ORDER BY category, code").fetchall(),
        )
    finally:
        conn.close()

    available_codes = [item[0] for item in etfs]
    if args.code:
        if args.code not in available_codes:
            raise RuntimeError(f"ETF {args.code} 不在 etf_master 中，请先检查基础资料")
        selected_codes = [cast(str, args.code)]
    else:
        if not available_codes:
            raise RuntimeError("etf_master没有ETF基础资料，请先执行 python -m src.seed_etfs")
        selected_codes = available_codes

    print("=" * 60)
    print("基金轮动 V2.0 - ETF历史行情分段采集")
    print(f"采集标的：{', '.join(selected_codes)}")
    print(f"采集区间：{start} 至 {end}")
    print(f"分段长度：{args.chunk_days}个自然日；分段数：{len(chunks)}")
    print(f"断点续采：{'开启' if args.resume else '关闭'}")
    print("数据写入：daily_quotes + quote_ingestion_*审计表")
    print("=" * 60)

    totals = {"saved": 0, "success": 0, "empty": 0, "failed": 0, "skipped": 0, "rejected": 0}
    request_count = 0
    stop_reason: str | None = None

    for code in selected_codes:
        for chunk_start, chunk_end in chunks:
            if args.resume:
                check_conn = connect()
                try:
                    if completed_chunk_exists(check_conn, code, chunk_start, chunk_end):
                        totals["skipped"] += 1
                        print(f"[跳过] {code} {chunk_start}-{chunk_end}：已有完整成功批次。")
                        continue
                finally:
                    check_conn.close()

            if request_count:
                time.sleep(sleep_seconds)
            request_count += 1

            try:
                result = fetch_one_result(code, chunk_start, chunk_end)
                if result.records and result.rejections:
                    status = "PARTIAL"
                elif result.records:
                    status = "SUCCESS"
                elif result.rejections:
                    status = "PARTIAL"
                else:
                    status = "EMPTY"

                note = (
                    "Tencent/AKShare DataFrame parsed; official calendar validation "
                    "must be run separately."
                )
                _, count = save_quotes(
                    result.records,
                    chunk_start,
                    chunk_end,
                    rejections=result.rejections,
                    raw_row_count=result.raw_row_count,
                    ingestion_status=status,
                    note=note,
                )
                totals["saved"] += count
                totals["rejected"] += len(result.rejections)
                if status == "SUCCESS":
                    totals["success"] += 1
                    print(f"[成功] {code} {chunk_start}-{chunk_end}：保存{count}条。")
                elif status == "EMPTY":
                    totals["empty"] += 1
                    print(f"[无数据] {code} {chunk_start}-{chunk_end}：已保存EMPTY批次。")
                else:
                    totals["failed"] += 1
                    print(
                        f"[部分成功] {code} {chunk_start}-{chunk_end}："
                        f"保存{count}条，拒绝{len(result.rejections)}条。"
                    )
            except Exception as exc:
                totals["failed"] += 1
                print(
                    f"[失败] {code} {chunk_start}-{chunk_end}："
                    f"{type(exc).__name__}: {exc}"
                )
                try:
                    save_quotes(
                        [],
                        chunk_start,
                        chunk_end,
                        ingestion_status="FAILED",
                        note="Source request or parsing failed; no quote rows were persisted.",
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                    )
                    print("[审计] 已保存失败批次。")
                except Exception as audit_exc:
                    print(f"[审计失败] {type(audit_exc).__name__}: {audit_exc}")
                if is_rate_limit_error(exc):
                    stop_reason = "检测到腾讯行情源限流，已停止后续请求。"
                    break
        if stop_reason:
            break

    print("=" * 60)
    print(f"成功批次：{totals['success']}")
    print(f"无数据批次：{totals['empty']}")
    print(f"失败/部分成功批次：{totals['failed']}")
    print(f"断点跳过批次：{totals['skipped']}")
    print(f"保存行情行数：{totals['saved']}")
    print(f"拒绝行数：{totals['rejected']}")
    if stop_reason:
        print(f"[停止] {stop_reason}")
    print("注意：采集成功不等于行情质量VALID；采集后仍须单独运行日历核验和来源审计。")


if __name__ == "__main__":
    main()
