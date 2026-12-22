"""基金轮动 V2.0 - 使用最新可得价格模拟14:45盘中指标。

本模块只从腾讯接口读取最新行情，不调用快照保存函数；模拟K线仅在内存构造，
不写入 realtime_quotes、daily_quotes 或正式 indicators。
注意：若市场已收盘，行情源数据可能是收盘数据；模拟14:45仅用于功能测试，
不得用于历史回测或声称是真实14:45行情。
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path

from src.DT3.calculate_indicators import INDICATOR_NAMES, IndicatorRecord, load_quote_history
from src.DT3.intraday_indicator_adapter import calculate_simulated_one
from src.DT3.calculate_intraday_indicators import (
    IntradaySnapshot,
    build_simulated_quotes,
)
from src.DT0.dt0_1_db import DB_PATH
from src.DT1.fetch_realtime_quotes import RealtimeQuote, fetch_realtime_quotes, load_etf_codes

EXPECTED_TEST_DB: Path = Path(__file__).resolve().parents[1] / "data" / "test_fund_rotation.db"
KDJ_NAMES: tuple[str, ...] = ("kdj_k", "kdj_d", "kdj_j")


def build_snapshot_from_latest_quote(
    quote: RealtimeQuote,
) -> tuple[str, IntradaySnapshot]:
    """把腾讯最新可得行情映射为明确标记的14:45模拟快照。"""
    source_time: str = quote["quote_time"]
    if len(source_time) != 14 or not source_time.isdigit():
        raise ValueError(f"{quote['code']} 腾讯行情源时间格式错误：{source_time}")
    source_datetime: datetime = datetime.strptime(source_time, "%Y%m%d%H%M%S")
    trade_date: str = source_datetime.strftime("%Y-%m-%d")
    simulated_quote_time: str = source_datetime.strftime("%Y%m%d") + "144500"
    simulated_fetched_at: str = (
        source_datetime.strftime("%Y-%m-%dT14:45:00+08:00")
    )

    snapshot: IntradaySnapshot = {
        "code": quote["code"],
        "quote_time": simulated_quote_time,
        "latest_price": quote["latest_price"],
        "open_price": quote["open_price"],
        "high_price": quote["high_price"],
        "low_price": quote["low_price"],
        "volume_hands": quote["volume_hands"],
        "amount_yuan": quote["amount_yuan"],
        "fetched_at": simulated_fetched_at,
    }
    return trade_date, snapshot


def run_simulation() -> int:
    """获取最新行情并计算10只ETF模拟指标；仅输出，不持久化。"""
    configured_db: Path = DB_PATH.resolve()
    expected_db: Path = EXPECTED_TEST_DB.resolve()
    if configured_db != expected_db:
        raise RuntimeError(
            "安全保护：模拟入口只允许连接Source测试数据库。"
            f"当前数据库={configured_db}；要求数据库={expected_db}"
        )

    codes: list[str] = load_etf_codes()
    quotes, errors = fetch_realtime_quotes(codes)
    if errors:
        for error in errors:
            print(f"[行情获取失败] {error}")
        raise RuntimeError(
            f"腾讯行情未完整返回：成功{len(quotes)}只，失败{len(errors)}项；停止本轮模拟"
        )
    if len(quotes) != len(codes):
        raise RuntimeError(f"行情数量不匹配：ETF配置{len(codes)}只，实际获取{len(quotes)}只")

    snapshots: dict[str, IntradaySnapshot] = {}
    source_times: dict[str, str] = {}
    trade_dates: set[str] = set()
    for quote in quotes:
        trade_date, snapshot = build_snapshot_from_latest_quote(quote)
        snapshots[quote["code"]] = snapshot
        source_times[quote["code"]] = quote["quote_time"]
        trade_dates.add(trade_date)

    if len(trade_dates) != 1:
        raise RuntimeError(f"腾讯行情交易日期不一致：{sorted(trade_dates)}")
    trade_date: str = next(iter(trade_dates))

    histories = load_quote_history(include_invalid_rows=True)
    results: dict[str, list[IndicatorRecord]] = {}
    for code in codes:
        history = histories.get(code)
        snapshot = snapshots.get(code)
        if history is None or snapshot is None:
            raise RuntimeError(f"{code}缺少正式历史行情或模拟行情")
        simulated_quotes = build_simulated_quotes(code, history, snapshot, trade_date)
        records: list[IndicatorRecord] = calculate_simulated_one(code, simulated_quotes, trade_date)
        latest_records: list[IndicatorRecord] = [
            record for record in records if record[1] == trade_date
        ]
        latest_values: dict[str, float] = {
            name: value for _, _, name, value in latest_records
        }
        missing_kdj: list[str] = [name for name in KDJ_NAMES if name not in latest_values]
        if missing_kdj:
            raise RuntimeError(f"{code}模拟KDJ无效，缺少：{','.join(missing_kdj)}")
        if not all(math.isfinite(latest_values[name]) for name in KDJ_NAMES):
            raise RuntimeError(f"{code}模拟KDJ包含非有限数值")
        results[code] = latest_records

    print("=" * 76)
    print("基金轮动 V2.0 - 最新可得价格模拟14:45盘中指标测试")
    print(f"模拟交易日：{trade_date} | 数据模式：SIMULATED_CURRENT_PRICE")
    print("说明：模拟时间固定为14:45；行情源时间保留展示；不是实际14:45历史快照。")
    print("说明：本模块不保存实时快照，不写daily_quotes或正式indicators。")
    print("=" * 76)
    quotes_by_code: dict[str, RealtimeQuote] = {item["code"]: item for item in quotes}
    for code in codes:
        values: dict[str, float] = {
            name: value for _, _, name, value in results[code]
        }
        quote: RealtimeQuote = quotes_by_code[code]
        print(
            f"[成功] {code} | 最新可得价={quote['latest_price']:.4f} "
            f"| 行情源时间={source_times[code]} "
            f"| 模拟KDJ K={values['kdj_k']:.2f} "
            f"D={values['kdj_d']:.2f} J={values['kdj_j']:.2f} "
            f"| 有效指标={len(results[code])}/{len(INDICATOR_NAMES)}"
        )

    print("-" * 76)
    print(f"[完成] {len(results)}/{len(codes)}只ETF计算成功。")
    print("[安全] 本次仅读取测试数据库和腾讯行情；未执行任何数据库写入。")
    print("[提示] 收盘后运行时，最新价可能是当日收盘价，不能用于无未来数据泄漏的回测。")
    return 0


def main() -> int:
    """命令行入口。"""
    try:
        return run_simulation()
    except Exception as exc:
        print(f"[失败] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
