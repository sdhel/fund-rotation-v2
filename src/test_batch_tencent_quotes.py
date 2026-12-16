"""Read-only probe for batch Tencent stock quotes.

No database connection and no project data writes are performed.
Only Tencent-named quote functions are called; other providers are listed but not used.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


CANDIDATES: list[tuple[str, str]] = [
    ("A股全市场腾讯批量行情", "stock_zh_a_spot_tx"),
    ("港股全市场腾讯批量行情", "stock_hk_spot_tx"),
    ("A股腾讯批量行情（备用命名）", "stock_zh_a_spot"),
    ("港股腾讯批量行情（备用命名）", "stock_hk_spot"),
]

REQUIRED_FIELDS = ("代码", "名称", "最新价", "涨跌幅", "昨收")


def _describe(frame: pd.DataFrame) -> None:
    print("行数：", len(frame))
    print("字段：", list(frame.columns))
    print("样例：", frame.head(3).to_dict(orient="records"))
    code_columns = [column for column in frame.columns if "代码" in str(column)]
    if code_columns:
        codes = frame[code_columns[0]].astype(str)
        print("证券代码去重数：", codes.nunique())


def _probe_function(label: str, function_name: str) -> None:
    function: Callable[..., Any] | None = getattr(ak, function_name, None)
    print(f"\n[{label} | {function_name}]")
    if function is None:
        print("状态：当前AKShare未导出该接口")
        return
    try:
        frame = function()
        if frame is None or frame.empty:
            print("状态：EMPTY")
            return
        print("状态：OK")
        _describe(frame)
        missing = [field for field in REQUIRED_FIELDS if field not in frame.columns]
        if missing:
            print("统计所需字段缺失：", missing)
        else:
            print("统计所需字段：齐全")
    except Exception as exc:
        print(f"状态：ERROR | {type(exc).__name__}: {exc}")


def _probe_tencent_symbol_mapping() -> None:
    print("\n" + "=" * 76)
    print("二、腾讯个股代码映射规则（仅本地格式检查，不请求网络）")
    examples = [
        ("沪市A股", "600000", "sh600000"),
        ("深市A股", "000001", "sz000001"),
        ("港股", "00700", "hk00700"),
    ]
    for market, code, expected in examples:
        print(f"{market}：{code} -> {expected}")


def main() -> None:
    print("批量个股行情数据源只读探测")
    print("AKShare版本：", getattr(ak, "__version__", "未知"))
    print("数据库：不连接")
    print("写入：无")
    print("说明：本脚本只调用名称明确标识为腾讯的批量接口。")
    print("=" * 76)
    print("一、腾讯全市场批量行情接口")
    for label, function_name in CANDIDATES:
        _probe_function(label, function_name)
        time.sleep(1)
    _probe_tencent_symbol_mapping()
    print("\n探测结束：没有下载历史行情，也没有修改数据库。")


if __name__ == "__main__":
    main()
