"""Quality-segmented indicator calculation for simulated intraday ETF bars."""
from __future__ import annotations

import math
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from src.DT3.calculate_indicators import IndicatorRecord, calculate_one


def _valid_etf_row(row: pd.Series) -> bool:
    if "source_ok" in row.index and row.get("source_ok") is not True:
        return False
    values: dict[str, object] = {name: row.get(name) for name in
        ("open", "high", "low", "close", "volume", "amount")}
    numbers: dict[str, float] = {}
    for name, value in values.items():
        if value is None or pd.isna(value) or isinstance(value, bool):
            return False
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(number):
            return False
        if name in {"open", "high", "low", "close"} and number <= 0:
            return False
        if name in {"volume", "amount"} and number <= 0:
            return False
        numbers[name] = number
    if numbers["high"] < max(numbers["open"], numbers["low"], numbers["close"]):
        return False
    if numbers["low"] > min(numbers["open"], numbers["high"], numbers["close"]):
        return False
    return True


def calculate_simulated_one(
    code: str, quotes: pd.DataFrame, trade_date: str,
) -> list[IndicatorRecord]:
    """Calculate only the latest uninterrupted valid segment; never bridge bad rows."""
    if quotes.empty:
        raise ValueError(f"{code}没有可用于盘中模拟的行情")
    if "trade_date" not in quotes.columns:
        raise ValueError(f"{code}行情缺少trade_date字段")
    ordered = quotes.sort_values("trade_date").reset_index(drop=True)
    target_positions = [
        i for i, value in enumerate(ordered["trade_date"].astype(str))
        if value == trade_date
    ]
    if len(target_positions) != 1 or target_positions[0] != len(ordered) - 1:
        raise ValueError(f"{code}模拟交易日必须是唯一且位于行情序列末尾")
    target_index = target_positions[0]
    if not _valid_etf_row(ordered.iloc[target_index]):
        raise ValueError(f"{code}模拟行情质量无效，拒绝计算")
    last_invalid = -1
    for i in range(target_index):
        if not _valid_etf_row(ordered.iloc[i]):
            last_invalid = i
    segment = ordered.iloc[last_invalid + 1: target_index + 1].copy()
    if segment.empty:
        raise ValueError(f"{code}异常行情后没有有效连续数据")
    return calculate_one(code, segment)
