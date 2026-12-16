"""Read-only probe for index constituent history and Tencent constituent-stock quotes.

This script never connects to SQLite and never writes project data.
It checks which constituent sources are available in the installed AKShare version,
then probes Tencent daily history for one A-share and one Hong Kong share.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


A_SHARE_INDICES: list[tuple[str, str]] = [
    ("沪深300", "sh000300"),
    ("中证红利", "sh000922"),
    ("科创50", "sh000688"),
    ("创业板指", "sz399006"),
]


def _date_summary(frame: pd.DataFrame, column: str) -> str:
    if column not in frame.columns or frame.empty:
        return "无"
    values = pd.to_datetime(frame[column], errors="coerce").dropna()
    if values.empty:
        return "无"
    return f"{values.min().date()} 至 {values.max().date()}"


def _probe_history_membership() -> None:
    print("=" * 76)
    print("一、A股指数历史成分股接口探测")
    function: Callable[..., Any] | None = getattr(ak, "index_stock_hist", None)
    if function is None:
        print("当前AKShare未导出 index_stock_hist；历史成分接口不可直接调用。")
        return

    for name, symbol in A_SHARE_INDICES:
        print(f"\n[{name} | {symbol}]")
        try:
            frame = function(symbol=symbol)
            if frame is None or frame.empty:
                print("状态：EMPTY")
                continue
            print("状态：OK")
            print("行数：", len(frame))
            print("字段：", list(frame.columns))
            print("纳入日期范围：", _date_summary(frame, "in_date"))
            print("剔除日期范围：", _date_summary(frame, "out_date"))
            print("样例：", frame.head(3).to_dict(orient="records"))
        except Exception as exc:
            print(f"状态：ERROR | {type(exc).__name__}: {exc}")
        time.sleep(1.5)


def _probe_current_membership() -> None:
    print("\n" + "=" * 76)
    print("二、A股指数当前成分股接口探测")
    csindex_function: Callable[..., Any] | None = getattr(
        ak, "index_stock_cons_csindex", None
    )
    sina_function: Callable[..., Any] | None = getattr(ak, "index_stock_cons", None)

    for name, symbol in A_SHARE_INDICES:
        print(f"\n[{name} | {symbol}]")
        found = False
        if csindex_function is not None:
            code = symbol[-6:]
            try:
                frame = csindex_function(symbol=code)
                if frame is not None and not frame.empty:
                    found = True
                    print(
                        "中证指数当前名单：OK；行数：",
                        len(frame),
                        "；字段：",
                        list(frame.columns),
                    )
            except Exception as exc:
                print(f"中证指数当前名单：ERROR | {type(exc).__name__}: {exc}")
        if sina_function is not None:
            code = symbol[-6:]
            try:
                frame = sina_function(symbol=code)
                if frame is not None and not frame.empty:
                    found = True
                    print(
                        "新浪当前名单：OK；行数：",
                        len(frame),
                        "；字段：",
                        list(frame.columns),
                    )
            except Exception as exc:
                print(f"新浪当前名单：ERROR | {type(exc).__name__}: {exc}")
        if not found:
            print("未取得当前名单。")
        time.sleep(1.5)


def _probe_tencent_stock(symbol: str, label: str) -> None:
    print(f"\n[{label} | 腾讯代码 {symbol}]")
    try:
        frame = ak.index_zh_daily_tx(
            symbol=symbol,
            start_date="20261201",
            end_date="20261216",
        )
        if frame is None or frame.empty:
            print("状态：EMPTY")
            return
        print("状态：OK")
        print("行数：", len(frame))
        print("字段：", list(frame.columns))
        print("日期范围：", _date_summary(frame, "date"))
        print("首行：", frame.head(1).to_dict(orient="records"))
        print("末行：", frame.tail(1).to_dict(orient="records"))
    except Exception as exc:
        print(f"状态：ERROR | {type(exc).__name__}: {exc}")


def main() -> None:
    print("指数成分股数据源只读探测")
    print("数据库：不连接")
    print("写入：无")
    _probe_history_membership()
    _probe_current_membership()
    print("\n" + "=" * 76)
    print("三、腾讯成分股个股日线接口探测")
    _probe_tencent_stock("sh600000", "A股样例：浦发银行")
    time.sleep(1.5)
    _probe_tencent_stock("hk00700", "港股样例：腾讯控股")


if __name__ == "__main__":
    main()
