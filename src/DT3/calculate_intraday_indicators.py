"""基金轮动 V2.0 - 14:45盘中模拟技术指标计算模块。

历史部分只读取正式 daily_quotes；当天部分只读取 realtime_quotes 快照，
在内存中构造模拟日K线，并复用 calculate_indicators 的统一指标算法。
本模块不写入 daily_quotes 或正式 indicators。
"""

from __future__ import annotations

import argparse
import math
import sqlite3
from datetime import datetime, time
from typing import TypedDict, cast
from zoneinfo import ZoneInfo

import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from src.DT3.calculate_indicators import INDICATOR_NAMES, IndicatorRecord, load_quote_history
from src.DT3.intraday_indicator_adapter import calculate_simulated_one
from src.DT0.dt0_1_db import connect

SHANGHAI_TZ: ZoneInfo = ZoneInfo("Asia/Shanghai")
EARLIEST_SNAPSHOT_TIME: time = time(14, 44)
LATEST_SNAPSHOT_TIME: time = time(14, 46)


class IntradaySnapshot(TypedDict):
    """用于盘中模拟计算的最新有效行情快照。"""

    code: str
    quote_time: str
    latest_price: float
    open_price: float | None
    high_price: float | None
    low_price: float | None
    volume_hands: float | None
    amount_yuan: float | None
    fetched_at: str


def _normalize_trade_date(value: str) -> str:
    """校验并标准化YYYY-MM-DD交易日期。"""
    parsed: datetime = datetime.strptime(value, "%Y-%m-%d")
    return parsed.strftime("%Y-%m-%d")


def _snapshot_from_row(row: tuple[object, ...]) -> IntradaySnapshot:
    """将数据库行转换为强类型盘中快照。"""
    return {
        "code": str(row[0]),
        "quote_time": str(row[1]),
        "latest_price": float(cast(float, row[2])),
        "open_price": float(cast(float, row[3])) if row[3] is not None else None,
        "high_price": float(cast(float, row[4])) if row[4] is not None else None,
        "low_price": float(cast(float, row[5])) if row[5] is not None else None,
        "volume_hands": float(cast(float, row[6])) if row[6] is not None else None,
        "amount_yuan": float(cast(float, row[7])) if row[7] is not None else None,
        "fetched_at": str(row[8]),
    }


def select_latest_valid_snapshot(
    candidates: list[IntradaySnapshot],
    trade_date: str,
) -> IntradaySnapshot | None:
    """按行情源时间倒序选择14:44—14:46窗口内最新且完整有效的快照。"""
    ordered: list[IntradaySnapshot] = sorted(
        candidates, key=lambda item: item["quote_time"], reverse=True
    )
    for snapshot in ordered:
        try:
            validate_snapshot(snapshot, trade_date)
        except (ValueError, TypeError, OverflowError):
            continue
        return snapshot
    return None


def load_intraday_snapshots(trade_date: str) -> dict[str, IntradaySnapshot]:
    """筛选14:44—14:46候选快照，并为每只ETF选择最新的有效一条。"""
    normalized_date: str = _normalize_trade_date(trade_date)
    compact_date: str = normalized_date.replace("-", "")
    conn: sqlite3.Connection = connect()
    try:
        rows = cast(
            list[tuple[object, ...]],
            conn.execute(
                """
                SELECT code, quote_time, latest_price, open_price, high_price,
                       low_price, volume_hands, amount_yuan, fetched_at
                FROM realtime_quotes
                WHERE substr(quote_time, 1, 8) = ?
                  AND substr(quote_time, 9, 6) BETWEEN '144400' AND '144600'
                ORDER BY code, quote_time DESC
                """,
                (compact_date,),
            ).fetchall(),
        )
    finally:
        conn.close()

    candidates_by_code: dict[str, list[IntradaySnapshot]] = {}
    for row in rows:
        snapshot: IntradaySnapshot = _snapshot_from_row(row)
        candidates_by_code.setdefault(snapshot["code"], []).append(snapshot)

    snapshots: dict[str, IntradaySnapshot] = {}
    for code, candidates in candidates_by_code.items():
        selected: IntradaySnapshot | None = select_latest_valid_snapshot(
            candidates, normalized_date
        )
        if selected is not None:
            snapshots[code] = selected
    return snapshots


def validate_snapshot(snapshot: IntradaySnapshot, trade_date: str) -> None:
    """校验快照日期、14:45时段及模拟OHLC完整性。"""
    expected_date: str = _normalize_trade_date(trade_date).replace("-", "")
    quote_time: str = snapshot["quote_time"]
    if len(quote_time) != 14 or not quote_time.isdigit():
        raise ValueError(f"{snapshot['code']} 行情时间格式错误：{quote_time}")
    parsed_time: datetime = datetime.strptime(quote_time, "%Y%m%d%H%M%S")
    if parsed_time.strftime("%Y%m%d") != expected_date:
        raise ValueError(f"{snapshot['code']} 快照日期与目标交易日不一致")
    if not EARLIEST_SNAPSHOT_TIME <= parsed_time.time() <= LATEST_SNAPSHOT_TIME:
        raise ValueError(
            f"{snapshot['code']} 快照时间{parsed_time.strftime('%H:%M:%S')}不在14:44-14:46有效窗口"
        )
    try:
        fetched_at: datetime = datetime.fromisoformat(snapshot["fetched_at"])
    except ValueError as exc:
        raise ValueError(f"{snapshot['code']} 本地采集时间格式错误") from exc
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=SHANGHAI_TZ)
    source_time: datetime = parsed_time.replace(tzinfo=SHANGHAI_TZ)
    snapshot_age_seconds: float = (
        fetched_at.astimezone(SHANGHAI_TZ) - source_time
    ).total_seconds()
    if snapshot_age_seconds < -60.0 or snapshot_age_seconds > 180.0:
        raise ValueError(
            f"{snapshot['code']} 实时快照已过期或时间异常："
            f"采集时间与行情时间相差{snapshot_age_seconds:.0f}秒"
        )

    open_price: float | None = snapshot["open_price"]
    high_price: float | None = snapshot["high_price"]
    low_price: float | None = snapshot["low_price"]
    latest_price: float = snapshot["latest_price"]
    values: tuple[float | None, ...] = (open_price, high_price, low_price, latest_price)
    if any(value is None or not math.isfinite(value) or value <= 0 for value in values):
        raise ValueError(f"{snapshot['code']} 模拟K线OHLC存在缺失、非有限或非正数")
    assert open_price is not None and high_price is not None and low_price is not None
    if high_price < max(open_price, low_price, latest_price):
        raise ValueError(f"{snapshot['code']} 模拟K线最高价小于开盘价/最低价/最新价")
    if low_price > min(open_price, high_price, latest_price):
        raise ValueError(f"{snapshot['code']} 模拟K线最低价大于开盘价/最高价/最新价")


def build_simulated_quotes(
    code: str,
    history: pd.DataFrame,
    snapshot: IntradaySnapshot,
    trade_date: str,
) -> pd.DataFrame:
    """将14:45模拟OHLCV追加到历史正式日线末尾，不写入数据库。"""
    normalized_date: str = _normalize_trade_date(trade_date)
    validate_snapshot(snapshot, normalized_date)
    if snapshot["code"] != code:
        raise ValueError(f"行情代码不匹配：请求{code}，快照为{snapshot['code']}")

    historical: pd.DataFrame = history.loc[
        history["trade_date"].astype(str) < normalized_date
    ].copy()
    if historical.empty:
        raise ValueError(f"{code} 没有目标交易日前的正式历史日线")
    if not {"high", "low", "close"}.issubset(historical.columns):
        raise ValueError(f"{code} 历史正式日线缺少High/Low/Close字段")

    simulated_row: dict[str, object] = {
        "trade_date": normalized_date,
        "open": snapshot["open_price"],
        "high": snapshot["high_price"],
        "low": snapshot["low_price"],
        "close": snapshot["latest_price"],
        "volume": snapshot["volume_hands"],
        "amount": snapshot["amount_yuan"],
        "source_ok": True,
    }
    return pd.concat(
        [historical, pd.DataFrame([simulated_row])],
        ignore_index=True,
    )


def calculate_intraday_indicators(
    trade_date: str,
    codes: list[str] | None = None,
) -> dict[str, list[IndicatorRecord]]:
    """计算指定交易日14:45盘中模拟指标；仅返回结果，不写入正式指标表。"""
    normalized_date: str = _normalize_trade_date(trade_date)
    histories: dict[str, pd.DataFrame] = load_quote_history(include_invalid_rows=True)
    snapshots: dict[str, IntradaySnapshot] = load_intraday_snapshots(normalized_date)
    selected_codes: list[str] = codes if codes is not None else sorted(histories)
    if not selected_codes:
        raise RuntimeError("没有可计算的ETF代码")

    results: dict[str, list[IndicatorRecord]] = {}
    errors: list[str] = []
    for code in selected_codes:
        history: pd.DataFrame | None = histories.get(code)
        snapshot: IntradaySnapshot | None = snapshots.get(code)
        if history is None:
            errors.append(f"{code}：daily_quotes没有历史行情")
            continue
        if snapshot is None:
            errors.append(f"{code}：realtime_quotes没有{normalized_date}的实时快照")
            continue
        try:
            simulated_quotes: pd.DataFrame = build_simulated_quotes(
                code, history, snapshot, normalized_date
            )
            all_records: list[IndicatorRecord] = calculate_simulated_one(code, simulated_quotes, normalized_date)
            latest_records: list[IndicatorRecord] = [
                record for record in all_records if record[1] == normalized_date
            ]
            if not latest_records:
                raise ValueError("模拟交易日没有生成有效指标记录")
            results[code] = latest_records
        except (ValueError, KeyError) as exc:
            errors.append(f"{code}：{exc}")

    for error in errors:
        print(f"[数据不完整] {error}")
    if errors:
        raise RuntimeError(
            f"盘中模拟指标未完整计算：成功{len(results)}只，异常{len(errors)}项；为避免不完整输入进入评分，本轮不返回部分结果"
        )
    return results


def main() -> int:
    """命令行入口；默认使用北京时间当日，可通过参数指定历史测试日期。"""
    parser = argparse.ArgumentParser(description="基金轮动V2.0 14:45盘中模拟指标计算")
    _ = parser.add_argument("--trade-date", default=None, help="交易日期YYYY-MM-DD，默认北京时间当天")
    _ = parser.add_argument("--codes", nargs="+", default=None, help="指定ETF代码")
    args = parser.parse_args()

    trade_date: str = cast(
        str,
        args.trade_date
        if args.trade_date is not None
        else datetime.now(SHANGHAI_TZ).strftime("%Y-%m-%d"),
    )
    codes: list[str] | None = cast(list[str] | None, args.codes)
    try:
        results: dict[str, list[IndicatorRecord]] = calculate_intraday_indicators(
            trade_date, codes
        )
    except (ValueError, RuntimeError) as exc:
        print(f"[失败] {exc}")
        return 1

    print("=" * 65)
    print(f"基金轮动 V2.0 - {trade_date} 14:45盘中模拟指标")
    print("数据模式：simulated；仅使用历史正式OHLC + 14:45模拟OHLC")
    print("说明：不写入daily_quotes或正式indicators。")
    print("=" * 65)
    for code, records in sorted(results.items()):
        values: dict[str, float] = {
            name: value for _, _, name, value in records
        }
        k_value: str = f"{values['kdj_k']:.2f}" if "kdj_k" in values else "N/A"
        d_value: str = f"{values['kdj_d']:.2f}" if "kdj_d" in values else "N/A"
        j_value: str = f"{values['kdj_j']:.2f}" if "kdj_j" in values else "N/A"
        print(
            f"[成功] {code} | KDJ K={k_value} D={d_value} J={j_value} "
            f"| 有效指标 {len(records)}/{len(INDICATOR_NAMES)}"
        )
    if not results:
        return 1
    print(f"[完成] 成功计算{len(results)}只ETF；结果尚未持久化，等待评分表设计接入。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
