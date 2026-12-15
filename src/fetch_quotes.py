import argparse
import json
import time
from dataclasses import dataclass
from datetime import datetime
from collections.abc import Sequence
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


def main() -> None:
    parser = argparse.ArgumentParser(description="基金轮动 V2.0 ETF历史行情采集")
    _ = parser.add_argument("--start", default="20260101", help="开始日期，例如20260101")
    _ = parser.add_argument(
        "--end", default=datetime.now().strftime("%Y%m%d"),
        help="结束日期，例如20261214",
    )
    _ = parser.add_argument(
        "--sleep", type=float, default=2.0,
        help="每次请求之间的间隔秒数，默认2秒",
    )
    _ = parser.add_argument(
        "--code", help="只采集指定ETF，例如159742；省略时采集数据库全部ETF",
    )
    args = parser.parse_args()

    try:
        start, end = validate_date_range(cast(str, args.start), cast(str, args.end))
        sleep_seconds = validate_sleep(cast(float, args.sleep))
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

    print("=" * 50)
    print("基金轮动 V2.0 - ETF历史行情采集")
    print(f"采集标的：{', '.join(selected_codes)}")
    print(f"采集区间：{start} 至 {end}")
    print("=" * 50)

    total = 0
    success = 0
    no_data = 0
    date_missing = 0
    failed = 0
    rate_limited = False
    single_day = start == end

    for index, code in enumerate(selected_codes):
        if index > 0:
            time.sleep(sleep_seconds)

        try:
            result = fetch_one_result(code, start, end)
            target_date = datetime.strptime(end, "%Y%m%d").strftime("%Y-%m-%d")
            target_missing = single_day and target_date not in {
                record[1] for record in result.records
            }
            if target_missing and result.raw_row_count > 0:
                note = f"Requested trade date {target_date} was not returned as an accepted quote."
            elif result.raw_row_count == 0:
                note = "Source returned an empty DataFrame."
            else:
                note = "Tencent/AKShare DataFrame parsed; exchange calendar remains unverified."

            if result.records and result.rejections:
                status = "PARTIAL"
            elif result.records:
                status = "SUCCESS"
            elif result.rejections:
                status = "PARTIAL"
            else:
                status = "EMPTY"

            _, count = save_quotes(
                result.records,
                start,
                end,
                rejections=result.rejections,
                raw_row_count=result.raw_row_count,
                ingestion_status=status,
                note=note,
            )
            total += count
            if status == "EMPTY":
                no_data += 1
                print(f"[无数据] {code}：腾讯源返回空结果；已保存空批次审计。")
            elif target_missing:
                date_missing += 1
                print(f"[日期缺失] {code}：请求日期 {target_date} 未返回有效记录；已保存审计。")
            else:
                success += 1
                print(
                    f"[成功] {code}：保存 {count} 条，拒绝 {len(result.rejections)} 条；"
                    "交易所日历状态仍为待核验。"
                )

        except Exception as exc:
            failed += 1
            print(f"[失败] {code}：{type(exc).__name__}: {exc}")
            try:
                save_quotes(
                    [],
                    start,
                    end,
                    ingestion_status="FAILED",
                    note="Source request or parsing failed; no quote rows were persisted.",
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                )
                print("[审计] 已保存失败请求批次。")
            except Exception as audit_exc:
                print(
                    f"[审计失败] {code}：{type(audit_exc).__name__}: {audit_exc}"
                )
            if is_rate_limit_error(exc):
                rate_limited = True
                print("[限流] 腾讯行情源触发限流，已停止全部后续请求。")
                print("[限流] 请等待限流解除后再重跑；等待期间不要重复调用腾讯行情接口。")
                break

    print("=" * 50)
    print(f"成功ETF：{success}只")
    print(f"无数据ETF：{no_data}只")
    print(f"目标日期缺失ETF：{date_missing}只")
    print(f"失败ETF：{failed}只")
    print(f"行情记录：{total}条")
    if rate_limited:
        print("[提示] 已写入的数据不受影响；重跑会新增审计批次并更新行情主表。")
    if success == 0:
        print("[警告] 本次没有ETF成功获取有效行情，请检查数据源返回和目标日期。")
    print("行情采集结束。")


if __name__ == "__main__":
    main()
