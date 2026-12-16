"""Read-only validation of Tencent A-share full-market spot quotes vs index members.

No database connection, no downloads of per-stock history, and no writes.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


INDICES: list[tuple[str, str]] = [
    ("沪深300", "000300"),
    ("中证红利", "000922"),
    ("科创50", "000688"),
    ("创业板指", "399006"),
]


def _clean_code(value: Any, exchange: Any = None) -> str | None:
    if pd.isna(value):
        return None
    raw = str(value).strip().lower()
    if not raw:
        return None
    raw = raw.replace(".sh", "").replace(".sz", "")
    if raw.startswith(("sh", "sz")):
        return raw
    if raw.endswith(".0"):
        raw = raw[:-2]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return None
    digits = digits.zfill(6)
    market = str(exchange or "").lower()
    if "上海" in market or "sse" in market or digits.startswith(("5", "6", "9")):
        return "sh" + digits
    if "深圳" in market or "szse" in market or digits.startswith(("0", "1", "2", "3")):
        return "sz" + digits
    return None


def _get_members(symbol: str) -> tuple[pd.DataFrame, str]:
    csindex: Callable[..., Any] | None = getattr(ak, "index_stock_cons_csindex", None)
    sina: Callable[..., Any] | None = getattr(ak, "index_stock_cons_sina", None)
    if csindex is not None:
        try:
            frame = csindex(symbol=symbol)
            if frame is not None and not frame.empty and "成分券代码" in frame.columns:
                return frame, "中证指数"
        except Exception as exc:
            print(f"  中证指数接口失败：{type(exc).__name__}: {exc}")
    if sina is not None:
        try:
            frame = sina(symbol=symbol)
            if frame is not None and not frame.empty:
                code_col = "code" if "code" in frame.columns else "品种代码"
                if code_col in frame.columns:
                    return frame, "新浪"
        except Exception as exc:
            print(f"  新浪接口失败：{type(exc).__name__}: {exc}")
    return pd.DataFrame(), "无可用名单"


def _member_codes(frame: pd.DataFrame) -> list[str]:
    codes: list[str] = []
    for _, row in frame.iterrows():
        if "成分券代码" in frame.columns:
            code = _clean_code(row.get("成分券代码"), row.get("交易所"))
        else:
            raw = row.get("code", row.get("品种代码"))
            code = _clean_code(raw)
        if code:
            codes.append(code)
    return list(dict.fromkeys(codes))


def _validate_quote_field(quotes: pd.DataFrame) -> pd.Series:
    raw = quotes["zdf"].astype(str).str.strip()
    raw = raw.replace({"": None, "None": None, "nan": None, "--": None, "-": None})
    return pd.to_numeric(raw, errors="coerce")


def _probe_hk_candidates() -> None:
    print("\n" + "=" * 76)
    print("二、恒生科技成分股接口候选（只列出当前AKShare可用函数名，不调用）")
    names = [
        name for name in dir(ak)
        if ("hk" in name.lower() or "index" in name.lower())
        and ("cons" in name.lower() or "component" in name.lower())
    ]
    for name in sorted(names):
        print(name)
    if not names:
        print("未发现名称明显匹配的接口。")


def main() -> None:
    print("A股指数成分名单与腾讯全市场行情匹配验证")
    print("AKShare版本：", getattr(ak, "__version__", "未知"))
    print("数据库：不连接；写入：无；个股历史行情：不下载")
    print("=" * 76)

    batch_func: Callable[..., Any] | None = getattr(ak, "stock_zh_a_spot_tx", None)
    if batch_func is None:
        print("错误：当前AKShare未导出 stock_zh_a_spot_tx")
        return
    try:
        quotes = batch_func()
    except Exception as exc:
        print(f"腾讯全市场行情获取失败：{type(exc).__name__}: {exc}")
        return
    if quotes is None or quotes.empty:
        print("腾讯全市场行情为空")
        return
    if "code" not in quotes.columns or "zdf" not in quotes.columns:
        print("行情缺少必要字段 code/zdf；实际字段：", list(quotes.columns))
        return

    quotes = quotes.copy()
    quotes["normalized_code"] = quotes["code"].map(_clean_code)
    quotes["change_pct"] = _validate_quote_field(quotes)
    valid = quotes.dropna(subset=["normalized_code"])
    print("腾讯批量行情总行数：", len(quotes))
    print("有效证券代码数：", valid["normalized_code"].nunique())
    print("重复代码行数：", int(valid["normalized_code"].duplicated(keep=False).sum()))
    print("zdf可解析行数：", int(quotes["change_pct"].notna().sum()))
    print("zdf空值/异常行数：", int(quotes["change_pct"].isna().sum()))
    print("zdf正/负/零：",
          int((quotes["change_pct"] > 0).sum()),
          int((quotes["change_pct"] < 0).sum()),
          int((quotes["change_pct"] == 0).sum()))
    print("zdf异常样例：",
          quotes.loc[quotes["change_pct"].isna(), ["code", "name", "zdf"]].head(10).to_dict("records"))

    quote_map = valid.drop_duplicates("normalized_code", keep="last").set_index("normalized_code")
    print("\n" + "=" * 76)
    print("一、四个A股指数成分股匹配")
    for name, symbol in INDICES:
        print(f"\n[{name} | {symbol}]")
        members, source = _get_members(symbol)
        if members.empty:
            print("成分名单：不可用")
            continue
        codes = _member_codes(members)
        matched = [code for code in codes if code in quote_map.index]
        missing = [code for code in codes if code not in quote_map.index]
        subset = quote_map.loc[matched] if matched else pd.DataFrame()
        if not subset.empty:
            values = subset["change_pct"]
            up = int((values > 0).sum())
            down = int((values < 0).sum())
            flat = int((values == 0).sum())
            invalid = int(values.isna().sum())
        else:
            up = down = flat = invalid = 0
        print("名单来源：", source)
        print("名单原始行数：", len(members), "；有效去重成分数：", len(codes))
        print("匹配行情数：", len(matched), "；缺失行情数：", len(missing))
        print("上涨/下跌/平盘：", up, down, flat)
        print("已匹配但涨跌幅空值/异常：", invalid)
        print("缺失代码样例：", missing[:15])
        time.sleep(1)

    _probe_hk_candidates()
    print("\n验证结束：没有写入数据库。")


if __name__ == "__main__":
    main()
