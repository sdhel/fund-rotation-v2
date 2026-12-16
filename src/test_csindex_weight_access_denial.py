"""单次诊断中证指数权重文件403响应，不进行路径枚举。

只请求官网详情接口一次，再请求其返回的一个权重文件URL一次。
不连接数据库、不写文件、不保存Cookie、不尝试绕过访问控制。
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import requests

INDEX_CODE = "000922"
DETAILS_URL = (
    "https://www.csindex.com.cn/csindex-home/indexInfo/"
    f"index-details-data?fileLang=2&indexCode={INDEX_CODE}"
)
TIMEOUT = 25


def print_response_diagnostics(response: requests.Response) -> None:
    print("HTTP:", response.status_code)
    print("最终URL:", response.url.split("?", 1)[0])
    print("响应主机:", urlparse(response.url).netloc)
    print("Content-Type:", response.headers.get("Content-Type"))
    print("Content-Length:", response.headers.get("Content-Length"))
    print("实际字节数:", len(response.content))
    print("重定向历史:", [item.status_code for item in response.history])
    for key in (
        "Server",
        "Via",
        "Location",
        "X-Cache",
        "X-Cache-Status",
        "CF-Ray",
        "X-Request-ID",
        "X-Security-Info",
    ):
        value = response.headers.get(key)
        if value:
            print(f"{key}:", value[:500])
    print("Set-Cookie存在:", bool(response.headers.get("Set-Cookie")))


def main() -> None:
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
        }
    )

    print("=" * 72)
    print("中证红利权重文件单次403响应诊断")
    print("只请求详情接口及其返回的一个文件URL；不枚举日期、不绕过访问控制")
    print("=" * 72)

    try:
        detail = session.get(DETAILS_URL, timeout=TIMEOUT)
        print("\n--- 官网详情接口 ---")
        print_response_diagnostics(detail)
        detail.raise_for_status()
        payload: dict[str, Any] = detail.json()
    except (requests.RequestException, ValueError) as exc:
        print("详情接口失败:", repr(exc))
        return

    if payload.get("success") is not True:
        print("详情接口success非True，停止。")
        return

    items = (payload.get("data") or {}).get("样本权重") or []
    if not items:
        print("官网详情接口没有返回样本权重文件对象，停止。")
        return

    file_url = items[0].get("filePath")
    if not file_url:
        print("权重文件对象没有filePath，停止。")
        return

    print("\n官网返回文件名:", items[0].get("fileName"))
    print("文件URL主机:", urlparse(file_url).netloc)
    print("文件URL路径:", urlparse(file_url).path)

    try:
        response = session.get(file_url, timeout=TIMEOUT)
    except requests.RequestException as exc:
        print("权重文件请求失败:", repr(exc))
        return

    print("\n--- 单次权重文件请求响应 ---")
    print_response_diagnostics(response)
    print("文件头:", response.content[:16].hex(" "))
    if response.status_code == 200 and response.content.startswith(
        bytes.fromhex("d0 cf 11 e0 a1 b1 1a e1")
    ):
        print("判定：取得OLE XLS文件，可进入后续只读解析。")
        return

    if response.status_code == 403:
        print("判定：访问被拒绝；403不能判断文件是否存在。")
    elif response.status_code == 404:
        print("判定：HTTP 404；仍需结合响应类型确认是否为真实资源缺失。")
    else:
        print("判定：未取得可验证的OLE XLS文件。")

    content_type = response.headers.get("Content-Type", "").lower()
    if "html" in content_type or response.content.lstrip().lower().startswith(
        (b"<!doctype html", b"<html")
    ):
        html = response.text[:30000]
        title_match = re.search(
            r"<title[^>]*>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL
        )
        if title_match:
            title = re.sub(r"\\s+", " ", title_match.group(1)).strip()
            print("HTML标题:", title[:300])
        text = re.sub(r"<script\\b.*?</script>", " ", html, flags=re.I | re.S)
        text = re.sub(r"<style\\b.*?</style>", " ", text, flags=re.I | re.S)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\\s+", " ", text).strip()
        print("HTML正文摘要:", text[:1200] or "(无可提取正文)")
    print("\n诊断结束：不保存响应、不修改数据库、不写文件。")


if __name__ == "__main__":
    main()
