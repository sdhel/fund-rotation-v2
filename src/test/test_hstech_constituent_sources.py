"""Read-only probe for Hang Seng TECH constituent sources and Tencent quote coverage.

No database connection, no writes, and no bulk historical downloads.
"""
from __future__ import annotations

import inspect
import time
from collections.abc import Callable
from typing import Any

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


CANDIDATE_SYMBOLS = ["HSTECH", "HSTECH.HK", "HSTECH.HI", "03032"]
HK_SAMPLE_CODES = ["00700", "09988", "03690", "01810", "09868"]


def _try_call(label: str, function: Callable[..., Any], **kwargs: Any) -> None:
    print(f"\n[{label}] 参数：{kwargs}")
    try:
        frame = function(**kwargs)
        if frame is None or frame.empty:
            print("状态：EMPTY")
            return
        print("状态：OK；行数：", len(frame))
        print("字段：", list(frame.columns))
        print("样例：", frame.head(5).to_dict(orient="records"))
    except Exception as exc:
        print(f"状态：ERROR | {type(exc).__name__}: {exc}")


def _probe_index_constituent_functions() -> None:
    print("=" * 76)
    print("一、指数成分接口对恒生科技代码的支持情况")
    for name in ["index_stock_cons_sina", "index_stock_cons", "index_stock_cons_csindex"]:
        function = getattr(ak, name, None)
        print(f"\n接口：{name}")
        if function is None:
            print("当前AKShare未导出")
            continue
        try:
            print("函数签名：", inspect.signature(function))
        except (TypeError, ValueError):
            pass
        for symbol in CANDIDATE_SYMBOLS:
            _try_call(name, function, symbol=symbol)
            time.sleep(0.8)


def _probe_hk_full_market_candidates() -> None:
    print("\n" + "=" * 76)
    print("二、港股全市场批量行情候选接口")
    names = [
        name for name in dir(ak)
        if name.startswith("stock_hk_")
        and ("spot" in name.lower() or "quote" in name.lower())
    ]
    for name in sorted(names):
        function = getattr(ak, name, None)
        if function is None:
            continue
        print(f"\n候选接口：{name}")
        try:
            print("函数签名：", inspect.signature(function))
        except (TypeError, ValueError):
            pass
    if not names:
        print("没有发现港股spot/quote候选接口。")


def _probe_tencent_hk_quotes() -> None:
    print("\n" + "=" * 76)
    print("三、腾讯港股个股行情可用性（少量样例）")
    function = getattr(ak, "index_zh_daily_tx", None)
    if function is None:
        print("当前AKShare未导出 index_zh_daily_tx")
        return
    for code in HK_SAMPLE_CODES:
        symbol = "hk" + code
        print(f"\n[腾讯 {symbol}]")
        try:
            frame = function(
                symbol=symbol,
                start_date="20261201",
                end_date="20261216",
            )
            if frame is None or frame.empty:
                print("状态：EMPTY")
            else:
                print("状态：OK；行数：", len(frame))
                print("字段：", list(frame.columns))
                print("日期范围：",
                      pd.to_datetime(frame["date"], errors="coerce").min(),
                      "至",
                      pd.to_datetime(frame["date"], errors="coerce").max())
                print("最新记录：", frame.tail(1).to_dict(orient="records"))
        except Exception as exc:
            print(f"状态：ERROR | {type(exc).__name__}: {exc}")
        time.sleep(1.2)


def main() -> None:
    print("恒生科技成分股与腾讯港股行情只读探测")
    print("AKShare版本：", getattr(ak, "__version__", "未知"))
    print("数据库：不连接；写入：无；大规模历史下载：无")
    _probe_index_constituent_functions()
    _probe_hk_full_market_candidates()
    _probe_tencent_hk_quotes()
    print("\n探测结束。")


if __name__ == "__main__":
    main()
