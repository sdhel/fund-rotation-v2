import argparse
import time
from dataclasses import dataclass
from datetime import datetime
from collections.abc import Sequence
from typing import TypeAlias, cast

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from .acquisition import is_rate_limit_error, validate_date_range, validate_sleep
from src.DT0.dt0_1_db import connect
from .quote_backfill import completed_chunk_exists, iter_date_chunks
from .DT1_3_quote_audit import (
    QuoteIngestionRecord,
    QuoteIngestionRejection,
    save_quote_ingestion_batch,
)

QuoteRecord: TypeAlias = tuple[
    str, str, float | None, float | None, float | None, float | None, float | None, float | None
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
    """将行情数值安全转换为有限float；缺失、非数字或非有限值返回None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        if bool(pd.isna(value)):  # pyright: ignore[reportUnknownMemberType]
            return None
        number = float(cast(str | float | int, value))
    except (TypeError, ValueError, OverflowError):
        return None
    import math
    return number if math.isfinite(number) else None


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
    if "日期" not in df.columns and not df.empty:
        raise ValueError("腾讯行情缺少日期字段：日期")

    start = pd.to_datetime(start_date, format="%Y%m%d")
    end = pd.to_datetime(end_date, format="%Y%m%d")
    records: list[QuoteRecord] = []
    rejections: list[QuoteIngestionRejection] = []
    seen_trade_dates: set[str] = set()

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
        normalized_date = trade_date.strftime("%Y-%m-%d")
        if normalized_date in seen_trade_dates:
            rejections.append(QuoteIngestionRejection(
                row_index, row_json, "DUPLICATE_TRADE_DATE"
            ))
            continue
        seen_trade_dates.add(normalized_date)

        # A dated source row is an observed quote even when one or more
        # market fields are missing or malformed. Keep it for INVALID auditing.
        open_price = to_float(row.get("开盘"))
        high_price = to_float(row.get("最高"))
        low_price = to_float(row.get("最低"))
        close_price = to_float(row.get("收盘"))
        volume = to_float(row.get("成交量"))
        amount = to_float(row.get("成交额"))
        records.append((
            code,
            normalized_date,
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
        help="兼容旧命令；安全去重现在默认开启，无需指定此参数",
    )
    _ = parser.add_argument(
        "--force", action="store_true",
        help="强制重新请求所有分段，用于人工复核；新旧数据不一致时不会覆盖行情主表",
    )
    args = parser.parse_args()
    if args.resume and args.force:
        parser.error("--resume与--force不能同时使用")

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
            raise RuntimeError("etf_master没有ETF基础资料，请先执行 python -m src.DT1.seed_etfs")
        selected_codes = available_codes

    print("=" * 60)
    print("基金轮动 V2.0 - ETF历史行情分段采集")
    print(f"采集标的：{', '.join(selected_codes)}")
    print(f"采集区间：{start} 至 {end}")
    print(f"分段长度：{args.chunk_days}个自然日；分段数：{len(chunks)}")
    print(f"安全去重：{'关闭（强制复核）' if args.force else '开启（默认）'}")
    print("数据写入：daily_quotes + quote_ingestion_*审计表")
    print("=" * 60)

    totals = {"saved": 0, "success": 0, "empty": 0, "failed": 0, "skipped": 0, "rejected": 0}
    request_count = 0
    stop_reason: str | None = None

    for code in selected_codes:
        for chunk_start, chunk_end in chunks:
            if not args.force:
                check_conn = connect()
                try:
                    if completed_chunk_exists(check_conn, code, chunk_start, chunk_end):
                        totals["skipped"] += 1
                        print(
                            f"[跳过] {code} {chunk_start}-{chunk_end}："
                            "已有完整、有效且与行情主表一致的采集记录。"
                        )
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
                    "Tencent/AKShare DataFrame parsed; quote quality and source audit "
                    "determine indicator eligibility independently of exchange calendars."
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
    print("注意：安全去重默认开启；--force仅用于人工复核。发现同日数据差异时保留旧行情并将新审计记录标记为INVALID，不自动覆盖。")
    print("采集成功不等于行情质量VALID；仍须通过OHLCV质量检查、来源哈希及主表一致性审计。")


if __name__ == "__main__":
    main()
