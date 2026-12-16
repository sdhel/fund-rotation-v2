"""Read-only diagnostic for the CSI Index official constituent-file endpoint.

This script probes the official index-details-data endpoint and the documented
000922 constituent XLS URL. It does not connect to SQLite, write files, or
download individual-stock historical quotes.
"""
from __future__ import annotations

import json
from io import BytesIO
from typing import Any
from urllib.parse import urljoin

import pandas as pd
import requests

INDEX_CODE = "000922"
BASE_URL = "https://www.csindex.com.cn/"
DETAIL_API = urljoin(
    BASE_URL,
    "csindex-home/indexInfo/index-details-data",
)
CONS_FILE_URL = (
    "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/"
    f"file/autofile/cons/{INDEX_CODE}cons.xls"
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.csindex.com.cn/",
}


def print_candidate_values(value: Any, path: str = "root") -> None:
    """Print JSON values whose keys may describe files or dates."""
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key).lower()
            child_path = f"{path}.{key}"
            if any(word in key_text for word in (
                "file", "cons", "date", "time", "url", "name", "sample"
            )):
                print(f"{child_path} = {child!r}")
            if isinstance(child, (dict, list)):
                print_candidate_values(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            if isinstance(child, (dict, list)):
                print_candidate_values(child, f"{path}[{index}]")


def probe_detail_api(session: requests.Session) -> None:
    print("\n" + "=" * 72)
    print("一、官方指数详情数据接口")
    print("URL：", DETAIL_API)
    try:
        response = session.get(
            DETAIL_API,
            params={"fileLang": "2", "indexCode": INDEX_CODE},
            headers=HEADERS,
            timeout=30,
        )
        print("请求URL：", response.url)
        print("HTTP状态：", response.status_code)
        print("Content-Type：", response.headers.get("Content-Type"))
        print("响应长度：", len(response.content))
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError:
            print("响应不是JSON，正文前2000字符：")
            print(response.text[:2000])
            return
        print("JSON顶层类型：", type(payload).__name__)
        if isinstance(payload, dict):
            print("JSON顶层键：", list(payload.keys()))
        print("文件/样本/日期相关字段：")
        print_candidate_values(payload)
        print("JSON摘要（前6000字符）：")
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:6000])
    except Exception as exc:
        print("接口请求失败：", type(exc).__name__, str(exc))


def probe_constituent_file(session: requests.Session) -> None:
    print("\n" + "=" * 72)
    print("二、官方000922成分文件URL")
    print("URL：", CONS_FILE_URL)
    try:
        response = session.get(
            CONS_FILE_URL,
            headers=HEADERS,
            timeout=45,
        )
        print("HTTP状态：", response.status_code)
        print("最终URL：", response.url)
        print("Content-Type：", response.headers.get("Content-Type"))
        print("Content-Disposition：", response.headers.get("Content-Disposition"))
        print("响应字节数：", len(response.content))
        response.raise_for_status()

        prefix = response.content[:16]
        print("文件头16字节：", prefix.hex(" "))
        if response.content.startswith(b"<!DOCTYPE") or b"<html" in response.content[:512].lower():
            print("结果：返回HTML，不是可识别的XLS二进制文件。")
            print(response.text[:1000])
            return

        try:
            frame = pd.read_excel(BytesIO(response.content))
            print("Excel解析：成功")
            print("行数：", len(frame))
            print("字段：", list(frame.columns))
            print("前5行：")
            print(frame.head(5).to_string(index=False))
            print("后5行：")
            print(frame.tail(5).to_string(index=False))
        except Exception as exc:
            print("Excel解析失败：", type(exc).__name__, str(exc))
            print("说明：已取得响应字节，但当前环境未能解析其Excel结构。")
    except Exception as exc:
        print("文件请求失败：", type(exc).__name__, str(exc))


def main() -> None:
    print("=" * 72)
    print("中证指数官网000922成分文件入口只读诊断")
    print("不连接数据库、不写文件、不下载个股历史行情")
    print("目标：判断详情接口返回的文件信息，以及当前cons.xls是否可读取")
    print("=" * 72)
    with requests.Session() as session:
        probe_detail_api(session)
        probe_constituent_file(session)
    print("\n诊断结束。当前文件即使可下载，也只能证明当前样本文件可用；")
    print("不能据此认定官网保留了2020年以来的历史版本。")


if __name__ == "__main__":
    main()
