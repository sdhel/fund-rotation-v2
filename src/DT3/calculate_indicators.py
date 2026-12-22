"""基金轮动 V2.0 - ETF技术指标计算与入库模块。

对全部ETF计算统一的原始技术指标。固定收益与科技的不同权重和评分规则
由后续 scoring 模块分别处理，本模块不混用两套评分逻辑。
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterable
from typing import TypeAlias, cast

import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from src.DT0.dt0_1_db import connect

IndicatorRecord: TypeAlias = tuple[str, str, str, float]

# 指标名称保持稳定，供后续评分、报告模块按名称读取。
INDICATOR_NAMES: tuple[str, ...] = (
    "ma5",
    "ma20",
    "ma60",
    "macd_dif",
    "macd_dea",
    "macd_hist",
    "kdj_k",
    "kdj_d",
    "kdj_j",
    "rsi14",
    "return_5d",
    "return_20d",
    "return_60d",
    "volatility_20d",
    "max_drawdown_60d",
    "volume_ratio_5_20",
    "amount_ratio_5_20",
)

_UPSERT_SQL: str = """
INSERT INTO indicators (code, trade_date, indicator_name, indicator_value)
VALUES (?, ?, ?, ?)
ON CONFLICT(code, trade_date, indicator_name)
DO UPDATE SET indicator_value = excluded.indicator_value;
"""


def load_quote_history(*, include_invalid_rows: bool = False) -> dict[str, pd.DataFrame]:
    """读取ETF日线；盘中模拟可保留异常行以识别指标断点。"""
    conn: sqlite3.Connection = connect()
    try:
        where_clause = "" if include_invalid_rows else "WHERE close IS NOT NULL AND close > 0"
        rows = cast(
            list[tuple[str, str, float | None, float | None, float | None, float | None, float | None, float | None]],
            conn.execute(
                f"""
                SELECT code, trade_date, open, high, low, close, volume, amount
                FROM daily_quotes
                {where_clause}
                ORDER BY code, trade_date
                """
            ).fetchall(),
        )
    finally:
        conn.close()

    grouped: dict[str, list[tuple[object, ...]]] = {}
    for row in rows:
        code = str(row[0])
        grouped.setdefault(code, []).append(tuple(row[1:]))

    result: dict[str, pd.DataFrame] = {}
    for code, items in grouped.items():
        frame: pd.DataFrame = pd.DataFrame(
            items,
            columns=("trade_date", "open", "high", "low", "close", "volume", "amount"),
        )
        for column in ("open", "high", "low", "close", "volume", "amount"):
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        if not include_invalid_rows:
            frame = frame.dropna(subset=["close"])
        frame = frame.sort_values("trade_date").reset_index(drop=True)
        result[code] = frame
    return result


def calculate_kdj(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """按标准OHLC RSV及K/D递推平滑计算KDJ，返回K、D、J。"""
    highest_9: pd.Series = high.rolling(window=9, min_periods=9).max()
    lowest_9: pd.Series = low.rolling(window=9, min_periods=9).min()
    price_range: pd.Series = (highest_9 - lowest_9).replace(0.0, math.nan)
    rsv: pd.Series = ((close - lowest_9) / price_range) * 100.0
    k_values: list[float] = [math.nan] * len(rsv)
    d_values: list[float] = [math.nan] * len(rsv)
    previous_k: float = 50.0
    previous_d: float = 50.0
    for index, raw_rsv in enumerate(rsv.tolist()):
        if raw_rsv is None or pd.isna(raw_rsv):
            continue
        current_rsv: float = float(cast(float | int, raw_rsv))
        current_k: float = (2.0 * previous_k + current_rsv) / 3.0
        current_d: float = (2.0 * previous_d + current_k) / 3.0
        k_values[index] = current_k
        d_values[index] = current_d
        previous_k = current_k
        previous_d = current_d
    k_value: pd.Series = pd.Series(k_values, index=rsv.index, dtype="float64")
    d_value: pd.Series = pd.Series(d_values, index=rsv.index, dtype="float64")
    j_value: pd.Series = 3.0 * k_value - 2.0 * d_value
    return k_value, d_value, j_value


def calculate_one(code: str, quotes: pd.DataFrame) -> list[IndicatorRecord]:
    """计算单只ETF全部技术指标，返回可批量入库的长表记录。"""
    if quotes.empty:
        return []

    frame: pd.DataFrame = quotes.copy()
    close: pd.Series = cast(pd.Series, frame["close"]).astype("float64")
    volume: pd.Series = cast(pd.Series, frame["volume"]).astype("float64")
    amount: pd.Series = cast(pd.Series, frame["amount"]).astype("float64")

    frame["ma5"] = close.rolling(window=5, min_periods=5).mean()
    frame["ma20"] = close.rolling(window=20, min_periods=20).mean()
    frame["ma60"] = close.rolling(window=60, min_periods=60).mean()

    ema12: pd.Series = close.ewm(span=12, adjust=False, min_periods=12).mean()
    ema26: pd.Series = close.ewm(span=26, adjust=False, min_periods=26).mean()
    frame["macd_dif"] = ema12 - ema26
    frame["macd_dea"] = frame["macd_dif"].ewm(
        span=9, adjust=False, min_periods=9
    ).mean()
    frame["macd_hist"] = (frame["macd_dif"] - frame["macd_dea"]) * 2.0

    if {"high", "low"}.issubset(frame.columns):
        high: pd.Series = cast(pd.Series, frame["high"]).astype("float64")
        low: pd.Series = cast(pd.Series, frame["low"]).astype("float64")
        k_value, d_value, j_value = calculate_kdj(high, low, close)
        frame["kdj_k"] = k_value
        frame["kdj_d"] = d_value
        frame["kdj_j"] = j_value
    else:
        # 不允许退回close-only算法，避免正式与盘中KDJ口径不一致。
        frame["kdj_k"] = math.nan
        frame["kdj_d"] = math.nan
        frame["kdj_j"] = math.nan

    change: pd.Series = close.diff()
    gains: pd.Series = change.clip(lower=0.0)
    losses: pd.Series = -change.clip(upper=0.0)
    average_gain: pd.Series = gains.ewm(
        alpha=1.0 / 14.0, adjust=False, min_periods=14
    ).mean()
    average_loss: pd.Series = losses.ewm(
        alpha=1.0 / 14.0, adjust=False, min_periods=14
    ).mean()
    relative_strength: pd.Series = average_gain / average_loss.replace(0.0, math.nan)
    frame["rsi14"] = 100.0 - (100.0 / (1.0 + relative_strength))
    frame.loc[(average_loss == 0.0) & (average_gain > 0.0), "rsi14"] = 100.0
    frame.loc[(average_loss == 0.0) & (average_gain == 0.0), "rsi14"] = 50.0

    daily_return: pd.Series = close.pct_change(fill_method=None)
    frame["return_5d"] = close.pct_change(periods=5, fill_method=None)
    frame["return_20d"] = close.pct_change(periods=20, fill_method=None)
    frame["return_60d"] = close.pct_change(periods=60, fill_method=None)
    frame["volatility_20d"] = (
        daily_return.rolling(window=20, min_periods=20).std(ddof=1) * math.sqrt(252.0)
    )

    rolling_peak: pd.Series = close.rolling(window=60, min_periods=1).max()
    drawdown: pd.Series = close / rolling_peak - 1.0
    frame["max_drawdown_60d"] = drawdown.rolling(
        window=60, min_periods=20
    ).min()

    volume_ma5: pd.Series = volume.rolling(window=5, min_periods=5).mean()
    volume_ma20: pd.Series = volume.rolling(window=20, min_periods=20).mean()
    amount_ma5: pd.Series = amount.rolling(window=5, min_periods=5).mean()
    amount_ma20: pd.Series = amount.rolling(window=20, min_periods=20).mean()
    frame["volume_ratio_5_20"] = volume_ma5 / volume_ma20.replace(0.0, math.nan)
    frame["amount_ratio_5_20"] = amount_ma5 / amount_ma20.replace(0.0, math.nan)

    records: list[IndicatorRecord] = []
    for row in frame.itertuples(index=False):
        row_values: dict[str, object] = row._asdict()
        trade_date: str = str(row_values["trade_date"])
        for name in INDICATOR_NAMES:
            raw_value: object = row_values.get(name)
            if raw_value is None or pd.isna(raw_value):
                continue
            value: float = float(cast(float | int, raw_value))
            if math.isfinite(value):
                records.append((code, trade_date, name, value))
    return records


def save_indicators(
    records: Iterable[IndicatorRecord],
    *,
    replace_kdj_for_codes: Iterable[str] = (),
) -> int:
    """以UPSERT方式保存指标；可按代码完整替换KDJ历史序列。"""
    batch: list[IndicatorRecord] = list(records)
    codes_to_replace: set[str] = set(replace_kdj_for_codes)
    if not batch:
        return 0

    conn: sqlite3.Connection = connect()
    try:
        for code in codes_to_replace:
            _ = conn.execute(
                """
                DELETE FROM indicators
                WHERE code = ? AND indicator_name IN ('kdj_k', 'kdj_d', 'kdj_j')
                """,
                (code,),
            )
        _ = conn.executemany(_UPSERT_SQL, batch)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(batch)


def main() -> None:
    """命令行入口：计算全部ETF历史指标并写入SQLite。"""
    print("=" * 65)
    print("基金轮动 V2.0 - 技术指标计算")
    print("指标：MA5/20/60、MACD、KDJ、RSI14、收益率、波动率、回撤、量能")
    print("=" * 65)

    histories: dict[str, pd.DataFrame] = load_quote_history()
    if not histories:
        raise RuntimeError("daily_quotes没有可用行情，请先导入历史行情")

    total_records: int = 0
    successful: int = 0
    for code, quotes in histories.items():
        records: list[IndicatorRecord] = calculate_one(code, quotes)
        if not records:
            print(f"[跳过] {code}：没有可计算的行情数据")
            continue
        saved: int = save_indicators(records, replace_kdj_for_codes=(code,))
        total_records += saved
        successful += 1
        print(
            f"[成功] {code} | 行情 {len(quotes)} 日 | "
            f"指标记录 {saved} 条 | 最新日期 {quotes.iloc[-1]['trade_date']}"
        )

    print("-" * 65)
    print(f"处理ETF：{successful}/{len(histories)}只")
    print(f"写入/更新指标：{total_records}条")
    print("[完成] 技术指标计算结束。")


if __name__ == "__main__":
    main()
