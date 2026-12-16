"""Read-only probe for dated CSI constituent-file URL candidates.

The official detail API currently exposes the latest cons file without a date
in its path, while the weight file path contains a date directory. This script
tests a small set of date-folder patterns as hypotheses only. It never treats
a successful HTTP response as historical proof until the XLS internal date and
constituent rows are parsed and checked.
"""
from __future__ import annotations

from io import BytesIO
from typing import Any

import pandas as pd
import requests

INDEX_CODE = "000922"
DATES = ("20261214", "20261216")
BASE = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile"
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://www.csindex.com.cn/",
}

URL_TEMPLATES = (
    ("cons-date-folder", f"{BASE}/cons/{{date}}/{INDEX_CODE}cons.xls"),
    ("conslintiao-date-folder", f"{BASE}/conslintiao/{{date}}/{INDEX_CODE}cons.xls"),
    ("cons-date-query", f"{BASE}/cons/{INDEX_CODE}cons.xls?{{date}}"),
    ("conslintiao-date-query", f"{BASE}/conslintiao/{INDEX_CODE}cons.xls?{{date}}"),
)


def inspect_response(label: str, url: str, session: requests.Session) -> None:
    print("\n---", label, "---")
    print("URL:", url)
    try:
        response = session.get(url, headers=HEADERS, timeout=30)
        print("HTTP:", response.status_code)
        print("Content-Type:", response.headers.get("Content-Type"))
        print("Bytes:", len(response.content))
        if response.status_code != 200:
            return
        if not (
            response.content.startswith(bytes.fromhex("d0cf11e0a1b11ae1"))
            or response.content.startswith(b"PK")
        ):
            print("响应不是常见Excel文件头；正文摘要:", response.text[:300])
            return
        try:
            frame = pd.read_excel(BytesIO(response.content))
        except Exception as exc:
            print("Excel解析失败:", type(exc).__name__, str(exc))
            return
        date_col = next((c for c in frame.columns if "日期" in str(c)), None)
        code_col = next((c for c in frame.columns if "成份券代码" in str(c)), None)
        print("Excel行数:", len(frame))
        print("字段:", list(frame.columns))
        if date_col:
            dates = sorted({
                str(v).strip() for v in frame[date_col].dropna().tolist()
            })
            print("文件内部日期:", dates[:10], "(distinct:", len(dates), ")")
        if code_col:
            codes = frame[code_col].astype(str).str.strip()
            print("成分代码数:", codes.nunique(), "重复代码数:", int(codes.duplicated().sum()))
        print("首3行:")
        print(frame.head(3).to_string(index=False))
    except Exception as exc:
        print("请求失败:", type(exc).__name__, str(exc))


def main() -> None:
    print("=" * 72)
    print("中证红利官方历史成分文件日期路径候选探测")
    print("只读网络测试；不连接数据库、不写文件、不下载个股行情")
    print("注意：以下URL均为待验证路径假设，不代表官网确认支持历史查询")
    print("=" * 72)
    with requests.Session() as session:
        for date in DATES:
            for label, template in URL_TEMPLATES:
                inspect_response(f"{label} / {date}", template.format(date=date), session)
    print("\n结束：必须结合HTTP状态、Excel文件头和内部日期判断，不以HTTP 200单独判定成功。")


if __name__ == "__main__":
    main()
