"""Read-only Tencent connectivity probe for the five planned market indices.

This script calls the Tencent index-history endpoint through AKShare.
It does not connect to SQLite or write project data.
"""
from __future__ import annotations

import time
from collections.abc import Callable

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


def _probe(name: str, symbol: str) -> None:
    print("=" * 72)
    print(name)
    try:
        frame = ak.index_zh_daily_tx(
            symbol=symbol,
            start_date="20200101",
            end_date="20261216",
        )
        if frame is None or frame.empty:
            print("状态：EMPTY")
            return
        print("状态：OK")
        print("数据源：腾讯")
        print("行数：", len(frame))
        print("字段：", list(frame.columns))
        date_column = "date" if "date" in frame.columns else None
        if date_column is not None:
            dates = pd.to_datetime(frame[date_column], errors="coerce").dropna()
            if not dates.empty:
                print("最早日期：", dates.min().date())
                print("最晚日期：", dates.max().date())
                print("2020-01-01之后行数：", int((dates >= "2020-01-01").sum()))
        print("首行：", frame.head(1).to_dict(orient="records"))
        print("末行：", frame.tail(1).to_dict(orient="records"))
    except Exception as exc:
        print("状态：ERROR")
        print(f"异常：{type(exc).__name__}: {exc}")


def main() -> None:
    probes: list[tuple[str, str]] = [
        ("沪深300 | 000300 | 腾讯代码 sh000300", "sh000300"),
        ("中证红利 | 000922 | 腾讯代码 sh000922（待接口验证）", "sh000922"),
        ("恒生科技 | HSTECH | 腾讯代码 hkHSTECH（待接口验证）", "hkHSTECH"),
        ("科创50 | 000688 | 腾讯代码 sh000688", "sh000688"),
        ("创业板指 | 399006 | 腾讯代码 sz399006", "sz399006"),
    ]
    for index, (name, symbol) in enumerate(probes):
        _probe(name, symbol)
        if index < len(probes) - 1:
            time.sleep(2.0)


if __name__ == "__main__":
    main()
