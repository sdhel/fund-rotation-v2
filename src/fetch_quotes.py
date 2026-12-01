import argparse
import time
from datetime import datetime
from collections.abc import Sequence
from typing import TypeAlias, cast

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from .acquisition import is_rate_limit_error, validate_date_range, validate_sleep
from .db import connect

QuoteRecord: TypeAlias = tuple[
    str, str, float, float, float, float, float | None, float | None
]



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
    """从东方财富获取日线行情。"""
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


def fetch_one(code: str, start_date: str, end_date: str) -> list[QuoteRecord]:
    """仅使用腾讯行情源获取单只ETF行情，不自动回退东方财富。

    东方财富接口曾出现出口IP限流。为避免备用源限流影响整批ETF采集，
    腾讯源请求失败时将异常交由 main() 记录，普通异常跳过当前ETF，
    腾讯源自身触发限流时则停止后续请求。
    """
    df = fetch_from_tencent(code, start_date, end_date)

    if df.empty:
        return []


def save_quotes(records: Sequence[QuoteRecord]) -> int:
    """批量写入数据库，重复日期自动更新。"""
    if not records:
        return 0

    conn = connect()

    try:
        _ = conn.executemany(
            """
            INSERT INTO daily_quotes (
                code, trade_date, open, high, low,
                close, volume, amount
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, trade_date) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                amount = excluded.amount
            """, records)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return len(records)


def main() -> None:
    parser = argparse.ArgumentParser(description="基金轮动 V2.0 ETF历史行情采集")

    _ = parser.add_argument("--start", default="20260101", help="开始日期，例如20260101")

    _ = parser.add_argument("--end", default=datetime.now().strftime("%Y%m%d"), help="结束日期，例如20261121")

    _ = parser.add_argument("--sleep", type=float, default=2.0, help="每次请求之间的间隔秒数，默认2秒")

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

    if len(etfs) != 10:
        raise RuntimeError(f"数据库应有10只ETF，当前查询到{len(etfs)}只，请先检查基础资料")

    print("=" * 50)
    print("基金轮动 V2.0 - ETF历史行情采集")
    print(f"采集区间：{start} 至 {end}")
    print("=" * 50)

    total = 0
    success = 0
    failed = 0
    rate_limited = False

    for index, item in enumerate(etfs):
        code = item[0]

        if index > 0:
            time.sleep(sleep_seconds)

        try:
            records = fetch_one(code, start, end)

            count = save_quotes(records)
            total += count
            success += 1

            print(f"[成功] {code}：写入/更新 {count} 条")

        except Exception as exc:
            failed += 1
            print(f"[失败] {code}：{type(exc).__name__}: {exc}")

            if is_rate_limit_error(exc):
                rate_limited = True
                print("[限流] 腾讯行情源触发限流，已停止全部后续请求。")
                print("[限流] 请等待限流解除后再重跑；等待期间不要重复调用腾讯行情接口。")
                break

    print("=" * 50)
    print(f"成功ETF：{success}只")
    print(f"失败ETF：{failed}只")
    print(f"行情记录：{total}条")
    if rate_limited:
        print("[提示] 已写入的数据不受影响，重跑时会按 (code, trade_date) 自动更新。")
    print("行情采集结束。")


if __name__ == "__main__":
    main()
