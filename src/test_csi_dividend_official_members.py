"""Read-only cross-check: Sina latest CSI Dividend constituents vs CSIndex official API.

No database connection, no file writes, and no stock history downloads.
"""
from __future__ import annotations

from io import StringIO
from typing import Any, Callable

import akshare as ak
import pandas as pd
import requests

INDEX_CODE = "000922"
SINA_URL = (
    "https://vip.stock.finance.sina.com.cn/corp/go.php/"
    f"vII_NewestComponent/indexid/{INDEX_CODE}.phtml"
)


def normalize_code(value: Any) -> str | None:
    if pd.isna(value):
        return None
    raw = str(value).strip().lower()
    raw = raw.replace(".sh", "").replace(".sz", "")
    if raw.endswith(".0"):
        raw = raw[:-2]
    if raw.startswith(("sh", "sz")):
        raw = raw[2:]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits or len(digits) > 6:
        return None
    return digits.zfill(6)


def get_sina_codes() -> tuple[set[str], pd.DataFrame]:
    response = requests.get(
        SINA_URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=30,
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "gb18030"
    tables = pd.read_html(StringIO(response.text), header=None)

    for table in tables:
        for row_index in range(len(table)):
            values = [
                "".join(str(v).replace("\\xa0", " ").split())
                if not pd.isna(v) else ""
                for v in table.iloc[row_index].tolist()
            ]
            required = {"品种代码", "品种名称", "纳入日期"}
            if not required.issubset(set(values)):
                continue
            positions = [values.index(name) for name in
                         ("品种代码", "品种名称", "纳入日期")]
            data = table.iloc[row_index + 1:, positions].copy()
            data.columns = ["code", "name", "entry_date"]
            data = data.dropna(subset=["code"])
            data["code"] = data["code"].map(normalize_code)
            data = data.dropna(subset=["code"])
            return set(data["code"]), data.reset_index(drop=True)
    raise RuntimeError("新浪页面未找到最新成分表")


def get_official_codes() -> tuple[set[str], pd.DataFrame, str]:
    func: Callable[..., Any] | None = getattr(
        ak, "index_stock_cons_csindex", None
    )
    if func is None:
        raise RuntimeError("当前AKShare未提供 index_stock_cons_csindex")
    frame = func(symbol=INDEX_CODE)
    if frame is None or frame.empty:
        raise RuntimeError("中证指数官方成分接口返回空数据")
    code_col = next(
        (c for c in ("成分券代码", "证券代码", "代码", "品种代码")
         if c in frame.columns),
        None,
    )
    if code_col is None:
        raise RuntimeError(
            "官方接口未识别代码列；实际字段：" + repr(list(frame.columns))
        )
    data = frame.copy()
    data["normalized_code"] = data[code_col].map(normalize_code)
    data = data.dropna(subset=["normalized_code"])
    return set(data["normalized_code"]), data.reset_index(drop=True), code_col


def main() -> None:
    print("=" * 72)
    print("中证红利（000922）当前成分名单交叉核对")
    print("新浪最新成分页面 vs AKShare中证指数官方成分接口")
    print("只读测试：不连接数据库、不写文件、不下载个股历史行情")
    print("AKShare版本：", getattr(ak, "__version__", "unknown"))
    print("=" * 72)

    sina_codes, sina_frame = get_sina_codes()
    print("\n新浪页面记录数：", len(sina_frame))
    print("新浪不同代码数：", len(sina_codes))

    official_codes, official_frame, code_col = get_official_codes()
    print("\n中证指数接口原始记录数：", len(official_frame))
    print("官方代码字段：", code_col)
    print("官方不同代码数：", len(official_codes))

    same = sina_codes & official_codes
    only_sina = sorted(sina_codes - official_codes)
    only_official = sorted(official_codes - sina_codes)

    print("\n===== 集合比对 =====")
    print("双方一致代码数：", len(same))
    print("仅新浪有：", len(only_sina), only_sina)
    print("仅官方有：", len(only_official), only_official)
    print("代码集合完全一致：", sina_codes == official_codes)

    if sina_codes == official_codes and len(sina_codes) == 100:
        print("\n最终结论：PASS（100只代码完全一致）")
    else:
        print("\n最终结论：需复核（两来源名单存在差异或数量不为100）")

    print("\n说明：官方接口数据为本次运行时返回的当前名单；本测试不证明历史成分覆盖。")


if __name__ == "__main__":
    main()
