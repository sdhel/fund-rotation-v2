"""基金轮动 V2.0 - 最新可得价格敏感性与数据库零写入验收。

仅允许连接 Source 测试数据库。通过腾讯接口获取最新可得价格，
分别计算基准、-1%、+1%三个独立场景，并对八张业务表做前后内容指纹核对。
本模块不调用任何数据库写入函数。
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import subprocess
from pathlib import Path
from typing import TypedDict, cast

import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from src.DT3.calculate_indicators import INDICATOR_NAMES, IndicatorRecord, load_quote_history
from src.DT3.intraday_indicator_adapter import calculate_simulated_one
from src.DT3.calculate_intraday_indicators import IntradaySnapshot, build_simulated_quotes
from src.DT0.dt0_1_db import DB_PATH
from src.DT1.fetch_realtime_quotes import RealtimeQuote, fetch_realtime_quotes, load_etf_codes
from src.DT3.simulate_intraday_prices import build_snapshot_from_latest_quote

EXPECTED_TEST_DB: Path = Path(__file__).resolve().parents[1] / "data" / "test_fund_rotation.db"
BUSINESS_TABLES: tuple[str, ...] = (
    "daily_quotes",
    "realtime_quotes",
    "indicators",
    "daily_nav",
    "distributions",
    "scores",
    "portfolio_positions",
    "etf_master",
)
SCENARIOS: tuple[tuple[str, float], ...] = (
    ("BASELINE", 0.0),
    ("DOWN_1_PERCENT", -0.01),
    ("UP_1_PERCENT", 0.01),
)


class TableFingerprint(TypedDict):
    row_count: int
    sha256: str


DatabaseFingerprint = dict[str, TableFingerprint]
IndicatorValues = dict[str, float]


def assert_source_test_database() -> Path:
    """在任何业务读取前，强制确认数据库路径是Source测试库。"""
    configured: Path = DB_PATH.resolve()
    expected: Path = EXPECTED_TEST_DB.resolve()
    if configured != expected:
        raise RuntimeError(
            "安全保护：A/B测试只允许连接Source测试数据库。"
            f"当前数据库={configured}；要求数据库={expected}"
        )
    if not expected.is_file():
        raise RuntimeError(f"Source测试数据库不存在：{expected}")
    return expected


def database_fingerprint(database_path: Path) -> DatabaseFingerprint:
    """只读计算八张业务表的行数及全内容SHA-256指纹。"""
    uri: str = f"{database_path.as_uri()}?mode=ro"
    conn: sqlite3.Connection = sqlite3.connect(uri, uri=True)
    result: DatabaseFingerprint = {}
    try:
        for table in BUSINESS_TABLES:
            columns = [
                str(row[1])
                for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            ]
            if not columns:
                raise RuntimeError(f"数据库缺少业务表或表结构为空：{table}")
            quoted_columns: str = ", ".join(f'"{column}"' for column in columns)
            rows = conn.execute(
                f'SELECT {quoted_columns} FROM "{table}" ORDER BY {quoted_columns}'
            )
            digest = hashlib.sha256()
            count = 0
            for row in rows:
                payload: bytes = json.dumps(
                    row, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                ).encode("utf-8")
                digest.update(len(payload).to_bytes(8, byteorder="big"))
                digest.update(payload)
                count += 1
            result[table] = {"row_count": count, "sha256": digest.hexdigest()}
    finally:
        conn.close()
    return result


def adjust_snapshot_price(
    snapshot: IntradaySnapshot,
    change_ratio: float,
) -> IntradaySnapshot:
    """独立调整模拟收盘价，并扩展High/Low以保持OHLC合法。"""
    if not math.isfinite(change_ratio) or change_ratio not in (-0.01, 0.0, 0.01):
        raise ValueError(f"不支持的价格变化比例：{change_ratio}")
    adjusted: IntradaySnapshot = dict(snapshot)
    open_price: float | None = adjusted["open_price"]
    high_price: float | None = adjusted["high_price"]
    low_price: float | None = adjusted["low_price"]
    if open_price is None or high_price is None or low_price is None:
        raise ValueError(f"{snapshot['code']} OHLC不完整，不能构造价格敏感性场景")
    close_price: float = snapshot["latest_price"] * (1.0 + change_ratio)
    if not math.isfinite(close_price) or close_price <= 0:
        raise ValueError(f"{snapshot['code']} 模拟收盘价无效")
    adjusted["latest_price"] = close_price
    adjusted["high_price"] = max(high_price, open_price, close_price)
    adjusted["low_price"] = min(low_price, open_price, close_price)
    return adjusted


def calculate_scenario(
    code: str,
    history: pd.DataFrame,
    snapshot: IntradaySnapshot,
    trade_date: str,
) -> IndicatorValues:
    """从同一份正式历史行情独立计算一个场景的17项指标。"""
    simulated_quotes: pd.DataFrame = build_simulated_quotes(
        code, history, snapshot, trade_date
    )
    records: list[IndicatorRecord] = calculate_simulated_one(code, simulated_quotes, trade_date)
    values: IndicatorValues = {
        name: value
        for _, record_date, name, value in records
        if record_date == trade_date
    }
    unexpected: set[str] = set(values) - set(INDICATOR_NAMES)
    if unexpected:
        raise RuntimeError(f"{code}产生未定义指标：{sorted(unexpected)}")
    if any(not math.isfinite(value) for value in values.values()):
        raise RuntimeError(f"{code}指标出现非有限数值")
    return values


def run_tests() -> int:
    """执行价格敏感性测试A及数据库零写入测试B。"""
    database_path: Path = assert_source_test_database()
    before: DatabaseFingerprint = database_fingerprint(database_path)
    test_error: Exception | None = None
    try:
        codes: list[str] = load_etf_codes()
        quotes, errors = fetch_realtime_quotes(codes)
        if errors:
            raise RuntimeError(
                "腾讯行情不完整，停止A/B测试：" + "；".join(errors)
            )
        quotes_by_code: dict[str, RealtimeQuote] = {
            quote["code"]: quote for quote in quotes
        }
        if set(quotes_by_code) != set(codes):
            raise RuntimeError("腾讯行情代码集合与ETF配置不一致")
        trade_dates: set[str] = {
            quote["quote_time"][:8] for quote in quotes
        }
        if len(trade_dates) != 1:
            raise RuntimeError(f"腾讯行情源日期不一致：{sorted(trade_dates)}")
        trade_date: str = (
            next(iter(trade_dates))[:4]
            + "-"
            + next(iter(trade_dates))[4:6]
            + "-"
            + next(iter(trade_dates))[6:8]
        )
        histories: dict[str, pd.DataFrame] = load_quote_history(include_invalid_rows=True)
        if set(codes) - set(histories):
            raise RuntimeError(
                f"正式历史行情缺失：{sorted(set(codes) - set(histories))}"
            )

        print("=" * 78)
        print("基金轮动 V2.0 - 测试A价格敏感性 + 测试B数据库零写入")
        git_result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[1],
            check=True, capture_output=True, text=True,
        )
        print(f"代码版本：{git_result.stdout.strip()}")
        print(f"数据库：{database_path}")
        print(f"模拟交易日：{trade_date} | 数据模式：SIMULATED_CURRENT_PRICE")
        print("注意：行情源时间可能晚于14:45；只用于功能敏感性测试，不用于回测或实盘信号。")
        print("=" * 78)

        all_scenarios_passed = True
        for code in codes:
            quote: RealtimeQuote = quotes_by_code[code]
            source_trade_date, base_snapshot = build_snapshot_from_latest_quote(quote)
            if source_trade_date != trade_date:
                raise RuntimeError(f"{code}行情源交易日与批次日期不一致")
            history: pd.DataFrame = histories[code]
            scenario_values: dict[str, IndicatorValues] = {}
            scenario_snapshots: dict[str, IntradaySnapshot] = {}
            for label, change_ratio in SCENARIOS:
                scenario_snapshot: IntradaySnapshot = adjust_snapshot_price(
                    base_snapshot, change_ratio
                )
                scenario_snapshots[label] = scenario_snapshot
                scenario_values[label] = calculate_scenario(
                    code, history, scenario_snapshot, trade_date
                )

            baseline: IndicatorValues = scenario_values["BASELINE"]
            down: IndicatorValues = scenario_values["DOWN_1_PERCENT"]
            up: IndicatorValues = scenario_values["UP_1_PERCENT"]
            changed_down: list[str] = [
                name for name in baseline.keys() & down.keys()
                if not math.isclose(baseline[name], down[name], rel_tol=1e-12, abs_tol=1e-12)
            ]
            changed_up: list[str] = [
                name for name in baseline.keys() & up.keys()
                if not math.isclose(baseline[name], up[name], rel_tol=1e-12, abs_tol=1e-12)
            ]
            if not changed_down or not changed_up:
                all_scenarios_passed = False
                raise RuntimeError(f"{code}价格变化未驱动指标重新计算")
            for ratio_name in ("volume_ratio_5_20", "amount_ratio_5_20"):
                baseline_ratio: float | None = baseline.get(ratio_name)
                for label in ("DOWN_1_PERCENT", "UP_1_PERCENT"):
                    scenario_ratio: float | None = scenario_values[label].get(ratio_name)
                    if baseline_ratio is not None and scenario_ratio is not None:
                        if not math.isclose(
                            baseline_ratio, scenario_ratio, rel_tol=1e-12, abs_tol=1e-12
                        ):
                            raise RuntimeError(
                                f"{code} {ratio_name}在成交量额不变时发生变化"
                            )
            print(
                f"[A通过] {code} | 行情源时间={quote['quote_time']} "
                f"| 基准价={quote['latest_price']:.6f} "
                f"| -1%价={scenario_snapshots['DOWN_1_PERCENT']['latest_price']:.6f} "
                f"| +1%价={scenario_snapshots['UP_1_PERCENT']['latest_price']:.6f} "
                f"| 指标数={len(baseline)}/{len(INDICATOR_NAMES)} "
                f"| 下调变化指标={len(changed_down)} 上调变化指标={len(changed_up)}"
            )
        if not all_scenarios_passed:
            raise RuntimeError("测试A未通过")

    except Exception as exc:
        test_error = exc
    finally:
        after: DatabaseFingerprint = database_fingerprint(database_path)

    changed_tables: list[str] = [
        table for table in BUSINESS_TABLES if before[table] != after[table]
    ]
    print("-" * 78)
    for table in BUSINESS_TABLES:
        status: str = "一致" if before[table] == after[table] else "发生变化"
        print(
            f"[B{'通过' if status == '一致' else '失败'}] {table} "
            f"| 行数={before[table]['row_count']} "
            f"| 前后内容指纹={status}"
        )
    if changed_tables:
        print(f"[失败] 数据库业务表发生变化：{', '.join(changed_tables)}")
    else:
        print("[B通过] 八张业务表行数及完整内容指纹全部一致，确认零写入。")
    if test_error is not None:
        print(f"[A/B失败] {type(test_error).__name__}: {test_error}")
        return 1
    if changed_tables:
        print("[失败] 数据库零写入验收未通过，停止后续开发。")
        return 1
    print("[完成] 测试A价格敏感性与测试B数据库零写入均通过。")
    return 0


def main() -> int:
    """命令行入口。"""
    try:
        return run_tests()
    except Exception as exc:
        print(f"[安全失败] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
