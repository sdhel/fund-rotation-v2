"""Read-only connectivity probe for the five planned market indices.

This script calls AKShare providers and prints returned coverage/columns.
It does not connect to SQLite or write project data.
"""
from __future__ import annotations

import time
from collections.abc import Callable

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


def _probe(name: str, fetch: Callable[[], pd.DataFrame]) -> None:
    print("=" * 72)
    print(name)
    try:
        frame = fetch()
        if frame is None or frame.empty:
            print("状态：EMPTY")
            return
        print("状态：OK")
        print("行数：", len(frame))
        print("字段：", list(frame.columns))
        date_column = next(
            (column for column in ("date", "日期", "交易日期") if column in frame.columns),
            None,
        )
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
    probes: list[tuple[str, Callable[[], pd.DataFrame]]] = [
        (
            "沪深300 | CSI 000300 | AKShare index_zh_daily_em(csi000300)",
            lambda: ak.index_zh_daily_em(
                symbol="csi000300", start_date="20200101", end_date="20261216"
            ),
        ),
        (
            "中证红利 | CSI 000922 | AKShare index_zh_daily_em(csi000922)",
            lambda: ak.index_zh_daily_em(
                symbol="csi000922", start_date="20200101", end_date="20261216"
            ),
        ),
        (
            "恒生科技 | HSTECH | AKShare index_hk_daily_sina",
            lambda: ak.index_hk_daily_sina(symbol="HSTECH"),
        ),
        (
            "科创50 | SSE 000688 | AKShare index_zh_daily_em(sh000688)",
            lambda: ak.index_zh_daily_em(
                symbol="sh000688", start_date="20200101", end_date="20261216"
            ),
        ),
        (
            "创业板指 | SZSE 399006 | AKShare index_zh_daily_em(sz399006)",
            lambda: ak.index_zh_daily_em(
                symbol="sz399006", start_date="20200101", end_date="20261216"
            ),
        ),
    ]
    for index, (name, fetch) in enumerate(probes):
        _probe(name, fetch)
        if index < len(probes) - 1:
            time.sleep(2.0)


if __name__ == "__main__":
    main()
