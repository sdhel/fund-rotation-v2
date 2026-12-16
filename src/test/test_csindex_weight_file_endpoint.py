"""只读探测中证红利官方样本权重文件及日期归档路径。

不连接数据库、不写本地文件；XLS仅在内存中解析。
"""
from __future__ import annotations

from io import BytesIO
from typing import Any

import pandas as pd
import requests

INDEX_CODE = "000922"
BASE = (
    "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/"
    "file/autofile"
)
DETAILS_URL = (
    "https://www.csindex.com.cn/csindex-home/indexInfo/"
    f"index-details-data?fileLang=2&indexCode={INDEX_CODE}"
)
# 这些日期是已知调样/权重数据日期线索，用于探测路径，不代表官网确认存在归档。
CANDIDATE_DATES = (
    "20261214",
    "20260930",
    "20251212",
    "20241216",
    "20221209",
    "20201214",
)
TIMEOUT = 25


def inspect_xls(label: str, url: str, session: requests.Session) -> None:
    print(f"\n--- {label} ---")
    print("URL:", url)
    try:
        response = session.get(url, timeout=TIMEOUT)
    except requests.RequestException as exc:
        print("请求失败:", repr(exc))
        return

    print("HTTP:", response.status_code)
    print("Content-Type:", response.headers.get("Content-Type"))
    print("Bytes:", len(response.content))
    print("文件头:", response.content[:8].hex(" "))

    if response.status_code != 200:
        return
    if not response.content.startswith(bytes.fromhex("d0 cf 11 e0 a1 b1 1a e1")):
        print("非OLE XLS文件，跳过解析。")
        return

    try:
        frame = pd.read_excel(BytesIO(response.content))
    except Exception as exc:  # noqa: BLE001 - diagnostic script
        print("Excel解析失败:", repr(exc))
        return

    print("行数:", len(frame))
    print("字段:", list(frame.columns))
    date_col = next((c for c in frame.columns if "日期" in str(c)), None)
    # 必须选“成份券代码”，不能误选“指数代码 Index Code”（该列100行都为922）。
    code_col = next((c for c in frame.columns if "成份券代码" in str(c)), None)
    weight_col = next((c for c in frame.columns if "权重" in str(c)), None)
    if date_col:
        dates = sorted(frame[date_col].dropna().astype(str).str.replace(r"\.0$", "", regex=True).unique())
        print("文件内部日期:", dates[:10], "(distinct:", len(dates), ")")
    if code_col:
        raw_codes = pd.to_numeric(frame[code_col], errors="coerce").dropna()
        codes = raw_codes.astype("int64").astype(str).str.zfill(6)
        print("成份券代码字段:", code_col)
        print("非空证券代码数:", len(codes), "不同代码数:", codes.nunique())
        print("重复代码数:", int(codes.duplicated().sum()))
        print("前10个成份券代码:", codes.head(10).tolist())
    if weight_col:
        weights = pd.to_numeric(frame[weight_col], errors="coerce")
        print("权重字段:", weight_col)
        print("有效权重数:", int(weights.notna().sum()))
        print("权重合计:", round(float(weights.sum()), 8))
        print("权重最小/最大:", weights.min(), weights.max())
    print("首3行:")
    print(frame.head(3).to_string(index=False))


def main() -> None:
    print("=" * 72)
    print("中证红利（000922）官方样本权重文件及历史日期路径探测")
    print("只读网络测试；不连接数据库、不写文件、不下载个股历史行情")
    print("日期目录均为待验证假设，必须以XLS内部日期字段为准")
    print("=" * 72)

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": (
                "application/vnd.ms-excel,application/octet-stream,"
                "application/json,text/html,*/*"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": "https://www.csindex.com.cn/",
            "Origin": "https://www.csindex.com.cn",
            "Connection": "keep-alive",
        }
    )

    print("\n--- 官网详情接口 ---")
    try:
        response = session.get(DETAILS_URL, timeout=TIMEOUT)
        print("HTTP:", response.status_code)
        print("Content-Type:", response.headers.get("Content-Type"))
        payload: dict[str, Any] = response.json()
        print("success:", payload.get("success"))
        data = payload.get("data") or {}
        weight_items = data.get("样本权重") or []
        print("样本权重文件对象数:", len(weight_items))
        for item in weight_items:
            print("文件对象:", item)
        if weight_items:
            official_url = weight_items[0].get("filePath")
            if official_url:
                inspect_xls("官网详情接口返回的权重文件", official_url, session)
    except (requests.RequestException, ValueError, TypeError) as exc:
        print("详情接口读取失败:", repr(exc))

    inspect_xls(
        "标准closeweight当前文件路径",
        f"{BASE}/closeweight/{INDEX_CODE}closeweight.xls",
        session,
    )

    for date in CANDIDATE_DATES:
        inspect_xls(
            f"closeweightlintiao日期目录 / {date}",
            f"{BASE}/closeweightlintiao/{date}/{INDEX_CODE}closeweight.xls",
            session,
        )
        inspect_xls(
            f"closeweight日期目录 / {date}",
            f"{BASE}/closeweight/{date}/{INDEX_CODE}closeweight.xls",
            session,
        )

    print("\n结束：只有HTTP成功、OLE XLS文件头和Excel内部日期均符合预期，才可认定该日期权重文件命中。")


if __name__ == "__main__":
    main()
