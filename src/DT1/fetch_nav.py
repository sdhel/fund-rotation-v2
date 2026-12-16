"""腾讯财经 ETF 最新净值采集模块。

说明：
1. 从 etf_master 读取 ETF 基础代码。
2. 使用腾讯 qt.gtimg.cn 行情接口获取数据。
3. 解析最新公布单位净值、IOPV 和行情时间。
4. 当前版本只查询和显示，不写入 daily_nav。
"""

import argparse
import re
import time
from typing import TypedDict, cast

import requests

from .acquisition import is_rate_limit_error, validate_sleep
from src.DT0.dt0_1_db import connect

TX_URL: str = "https://qt.gtimg.cn/q="
DEFAULT_SLEEP: float = 2.0


class TencentNav(TypedDict):
    """腾讯接口返回的 ETF 净值信息。"""

    code: str
    name: str
    latest_price: float
    previous_close: float
    iopv: float | None
    published_nav: float | None
    currency: str
    quote_time: str


def normalize_code(code: str) -> str:
    """将六位 ETF 代码转换为腾讯市场代码。"""
    value = code.strip()

    if len(value) != 6 or not value.isdigit():
        raise ValueError(f"ETF代码格式错误：{code}")

    if value.startswith(("5", "6")):
        return f"sh{value}"

    if value.startswith(("0", "1", "2", "3")):
        return f"sz{value}"

    raise ValueError(f"暂不支持的ETF代码：{code}")


def parse_float(value: str) -> float | None:
    """将接口字段转换为浮点数。"""
    text = value.strip()

    if not text:
        return None

    try:
        result = float(text)
    except ValueError:
        return None

    if result <= 0:
        return None

    return result


def parse_tencent_line(line: str, code: str) -> TencentNav:
    """解析腾讯接口返回的一只ETF行情数据。"""
    match = re.search(r'="(.*)";?$', line.strip())

    if match is None:
        raise ValueError(f"{code} 腾讯接口返回格式错误")

    fields = match.group(1).split("~")

    if len(fields) <= 82:
        raise ValueError(f"{code} 腾讯接口字段数量不足")

    if fields[2] != code:
        raise ValueError(f"{code} 返回代码不匹配")

    latest_price = parse_float(fields[3])
    previous_close = parse_float(fields[4])

    if latest_price is None or previous_close is None:
        raise ValueError(f"{code} 最新价格或昨收价格无效")

    quote_time = fields[30].strip()

    if not re.fullmatch(r"\d{14}", quote_time):
        raise ValueError(f"{code} 行情时间格式错误：{quote_time}")

    iopv = parse_float(fields[78])
    published_nav = parse_float(fields[81])
    currency = fields[82].strip()

    return {
        "code": code,
        "name": fields[1].strip(),
        "latest_price": latest_price,
        "previous_close": previous_close,
        "iopv": iopv,
        "published_nav": published_nav,
        "currency": currency,
        "quote_time": quote_time,
    }


def fetch_nav(codes: list[str]) -> list[TencentNav]:
    """批量获取腾讯 ETF 最新净值信息。"""
    if not codes:
        raise ValueError("ETF代码列表不能为空")

    market_codes = [normalize_code(code) for code in codes]
    url = TX_URL + ",".join(market_codes)

    response = requests.get(
        url,
        timeout=15,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()
    response.encoding = "gbk"

    lines = response.text.strip().splitlines()
    results: list[TencentNav] = []

    for code in codes:
        market_code = normalize_code(code)
        prefix = f"v_{market_code}="

        matched_line = next(
            (line for line in lines if line.startswith(prefix)),
            None,
        )

        if matched_line is None:
            raise ValueError(f"{code} 腾讯接口没有返回数据")

        results.append(parse_tencent_line(matched_line, code))

    return results


def load_etf_codes() -> list[str]:
    """从ETF基础资料表读取全部ETF代码。"""
    conn = connect()

    try:
        rows = cast(
            list[tuple[object, ...]],
            conn.execute("SELECT code FROM etf_master ORDER BY category, code").fetchall(),
        )
    finally:
        conn.close()

    codes: list[str] = [str(row[0]) for row in rows]

    if not codes:
        raise RuntimeError("etf_master 中没有ETF，请先初始化ETF基础资料")

    return codes


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="基金轮动 V2.0 腾讯ETF最新净值采集")

    _ = parser.add_argument(
        "--codes",
        nargs="+",
        default=None,
        help="指定ETF代码，例如510720 159547 159201",
    )

    _ = parser.add_argument(
        "--sleep",
        type=float,
        default=DEFAULT_SLEEP,
        help="请求间隔秒数，默认2秒",
    )

    args = parser.parse_args()

    codes = cast(list[str] | None, args.codes)
    sleep_seconds = cast(float, args.sleep)

    try:
        sleep_seconds = validate_sleep(sleep_seconds)
    except ValueError as exc:
        parser.error(str(exc))

    target_codes = codes if codes is not None else load_etf_codes()

    print("=" * 55)
    print("基金轮动 V2.0 - 腾讯ETF最新净值采集")
    print("=" * 55)

    success = 0
    failed = 0

    for index, code in enumerate(target_codes):
        if index > 0:
            time.sleep(sleep_seconds)

        try:
            records = fetch_nav([code])

            for item in records:
                print(f"[成功] {item['code']} | {item['name']}")
                print(f"  最新交易价：{item['latest_price']}")
                print(f"  IOPV：{item['iopv']}")
                print(f"  最新公布单位净值：{item['published_nav']}")
                print(f"  货币：{item['currency']}")
                print(f"  行情时间：{item['quote_time']}")

            success += 1

        except Exception as exc:
            failed += 1
            print(f"[失败] {code}：{type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 腾讯行情接口触发限流，已停止后续请求。")
                print("[限流] 请等待5~10分钟后再重跑；等待期间不要重复调用接口。")
                break

    print("=" * 55)
    print(f"成功：{success}只")
    print(f"失败：{failed}只")
    print("[提示] 当前版本只查询，不写入 daily_nav。")
    print("采集结束。")


if __name__ == "__main__":
    main()
