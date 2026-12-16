"""Read-only test of Hong Kong batch spot sources against official HSTECH constituents.

The constituent codes below are from Hang Seng Indexes' 2026-11-20 review
announcement, effective 2026-12-07 (50 constituents).
No database access, no writes, and no per-stock historical downloads.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


# Hang Seng TECH Index 50 constituents effective 2026-12-07.
HSTECH_CODES = [
    "00020", "00100", "00148", "00241", "00285", "00300", "00522", "00700", "01024",
    "00981", "01211", "01347", "01698", "01729", "01810", "01888", "02018",
    "02382", "02475", "02476", "02513", "02525", "02577", "02706", "03308",
    "03317", "03690", "03750", "03896", "06082", "06618", "06809", "06869",
    "09618", "09626", "09660", "09678", "09698", "09868", "09880", "09888",
    "09903", "09961", "09988", "09999", "06690", "09863", "09866",
    "02015", "00992",
]

BATCH_FUNCTIONS = [
    "stock_hk_spot_sina",
    "stock_hk_spot_em",
    "stock_hk_main_board_spot_em",
    "stock_hk_famous_spot_em",
]


def _normalize_code(value: Any) -> str | None:
    if pd.isna(value):
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith(".0"):
        raw = raw[:-2]
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits.zfill(5) if digits else None


def _find_column(columns: list[Any], candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        if candidate in columns:
            return candidate
    return None


def _probe(name: str) -> None:
    print(f"\n[{name}]")
    function: Callable[..., Any] | None = getattr(ak, name, None)
    if function is None:
        print("状态：当前AKShare未导出")
        return
    try:
        frame = function()
        if frame is None or frame.empty:
            print("状态：EMPTY")
            return
        print("状态：OK")
        print("全市场行数：", len(frame))
        print("字段：", list(frame.columns))
        code_col = _find_column(
            list(frame.columns),
            ("代码", "股票代码", "证券代码", "symbol", "code", "品种代码"),
        )
        pct_col = _find_column(
            list(frame.columns),
            ("涨跌幅", "涨跌幅(%)", "涨跌幅（%）", "change_percent", "pct_chg", "zdf"),
        )
        if code_col is None:
            print("无法识别代码字段，不能计算成分匹配率。")
            print("样例：", frame.head(3).to_dict(orient="records"))
            return
        codes = frame[code_col].map(_normalize_code)
        quote_codes = set(codes.dropna())
        members = set(HSTECH_CODES)
        matched = sorted(members & quote_codes)
        missing = sorted(members - quote_codes)
        print("代码字段：", code_col)
        print("全市场有效代码数：", len(quote_codes))
        print("恒生科技成分数：", len(members))
        print("匹配数/缺失数：", len(matched), "/", len(missing))
        print("缺失代码：", missing)
        if pct_col:
            print("涨跌幅字段：", pct_col)
            numeric = pd.to_numeric(frame[pct_col], errors="coerce")
            work = pd.DataFrame({"code": codes, "pct": numeric}).dropna(subset=["code"])
            work = work.drop_duplicates("code", keep="last").set_index("code")
            matched_frame = work.reindex(matched)
            values = matched_frame["pct"]
            print("匹配成分上涨/下跌/平盘/涨跌幅无效：",
                  int((values > 0).sum()),
                  int((values < 0).sum()),
                  int((values == 0).sum()),
                  int(values.isna().sum()))
        else:
            print("未识别涨跌幅字段；需要根据字段列表适配。")
        print("样例：", frame.head(2).to_dict(orient="records"))
    except Exception as exc:
        print(f"状态：ERROR | {type(exc).__name__}: {exc}")


def main() -> None:
    print("恒生科技成分股与港股批量行情匹配探测")
    print("AKShare版本：", getattr(ak, "__version__", "未知"))
    print("官方名单：恒生指数公司2026-11-20公告，2026-12-07生效")
    print("成分代码数：", len(set(HSTECH_CODES)))
    if len(set(HSTECH_CODES)) != 50:
        raise ValueError(f"HSTECH官方成分名单数量错误：期望50只，实际{len(set(HSTECH_CODES))}只")
    print("数据库：不连接；写入：无；历史行情：不下载")
    print("=" * 76)
    for name in BATCH_FUNCTIONS:
        _probe(name)
        time.sleep(1.5)
    print("\n探测结束。")


if __name__ == "__main__":
    main()
