"""腾讯ETF盘中实时行情采集模块。

实时快照独立写入 realtime_quotes，不覆盖正式日线 daily_quotes。
成交量单位为手；成交额统一换算为人民币元。
"""

import argparse
import re
import time
from datetime import datetime
from typing import TypedDict, cast

import requests

from .acquisition import is_rate_limit_error, validate_sleep
from .db import connect

TX_URL: str = "https://qt.gtimg.cn/q="
DEFAULT_TIMEOUT: float = 15.0
DEFAULT_SLEEP: float = 2.0
MIN_FIELDS: int = 83


class RealtimeQuote(TypedDict):
    """腾讯实时行情标准化记录。"""

    code: str
    name: str
    quote_time: str
    latest_price: float
    previous_close: float
    open_price: float | None
    high_price: float | None
    low_price: float | None
    change_amount: float | None
    change_percent: float | None
    volume_hands: float | None
    amount_yuan: float | None
    iopv: float | None
    published_nav: float | None
    currency: str
    raw_data: str


def normalize_code(code: str) -> str:
    """将六位ETF代码转换为腾讯市场代码。"""
    value = code.strip()
    if len(value) != 6 or not value.isdigit():
        raise ValueError(f"ETF代码格式错误：{code}")
    if value.startswith(("5", "6")):
        return f"sh{value}"
    if value.startswith(("0", "1", "2", "3")):
        return f"sz{value}"
    raise ValueError(f"暂不支持的ETF代码：{code}")


def _number(
    fields: list[str],
    index: int,
    *,
    positive: bool = False,
    allow_negative: bool = False,
) -> float | None:
    """安全解析可选数值字段；不合法或空值返回None。"""
    if index >= len(fields) or not fields[index].strip():
        return None
    try:
        value = float(fields[index].strip())
    except ValueError:
        return None
    if (value < 0 and not allow_negative) or (positive and value <= 0):
        return None
    return value


def parse_tencent_quote(line: str, expected_code: str) -> RealtimeQuote:
    """解析腾讯 qt.gtimg.cn 实时行情单行响应。"""
    if '="' not in line:
        raise ValueError(f"{expected_code} 腾讯接口返回格式错误")
    response_body = line.split('="', 1)[1]
    if '"' not in response_body:
        raise ValueError(f"{expected_code} 腾讯接口返回格式错误")
    raw_data = response_body.rsplit('"', 1)[0]
    fields = raw_data.split("~")
    if len(fields) < MIN_FIELDS:
        raise ValueError(
            f"{expected_code} 腾讯接口字段不足：{len(fields)}，至少需要{MIN_FIELDS}"
        )
    if fields[2].strip() != expected_code:
        raise ValueError(f"{expected_code} 返回代码不匹配")

    latest_price = _number(fields, 3, positive=True)
    previous_close = _number(fields, 4, positive=True)
    if latest_price is None or previous_close is None:
        raise ValueError(f"{expected_code} 最新价或昨收价无效")

    quote_time = fields[30].strip()
    if not re.fullmatch(r"\d{14}", quote_time):
        raise ValueError(f"{expected_code} 行情时间格式错误：{quote_time}")
    try:
        datetime.strptime(quote_time, "%Y%m%d%H%M%S")
    except ValueError as exc:
        raise ValueError(f"{expected_code} 行情时间不是有效日期时间：{quote_time}") from exc

    amount_wan = _number(fields, 37)
    return {
        "code": expected_code,
        "name": fields[1].strip(),
        "quote_time": quote_time,
        "latest_price": latest_price,
        "previous_close": previous_close,
        "open_price": _number(fields, 5, positive=True),
        "high_price": _number(fields, 33, positive=True),
        "low_price": _number(fields, 34, positive=True),
        "change_amount": _number(fields, 31, allow_negative=True),
        "change_percent": _number(fields, 32, allow_negative=True),
        "volume_hands": _number(fields, 36),
        "amount_yuan": amount_wan * 10000 if amount_wan is not None else None,
        "iopv": _number(fields, 78, positive=True),
        "published_nav": _number(fields, 81, positive=True),
        "currency": fields[82].strip(),
        "raw_data": raw_data,
    }


def load_etf_codes() -> list[str]:
    """从ETF基础资料表读取ETF代码。"""
    conn = connect()
    try:
        rows = cast(
            list[tuple[str, ...]],
            conn.execute("SELECT code FROM etf_master ORDER BY category, code").fetchall(),
        )
    finally:
        conn.close()
    codes = [str(row[0]) for row in rows]
    if not codes:
        raise RuntimeError("etf_master中没有ETF，请先初始化ETF基础资料")
    return codes


def fetch_realtime_quotes(codes: list[str]) -> tuple[list[RealtimeQuote], list[str]]:
    """一次请求批量获取ETF实时行情，返回成功记录和错误信息。"""
    if not codes:
        raise ValueError("ETF代码列表不能为空")

    market_codes = [normalize_code(code) for code in codes]
    response = requests.get(
        TX_URL + ",".join(market_codes),
        timeout=DEFAULT_TIMEOUT,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()
    response.encoding = "gbk"

    lines = response.text.strip().splitlines()
    results: list[RealtimeQuote] = []
    errors: list[str] = []
    for code in codes:
        market_code = normalize_code(code)
        prefix = f"v_{market_code}="
        line = next((item for item in lines if item.startswith(prefix)), None)
        if line is None:
            errors.append(f"{code}：腾讯接口没有返回数据")
            continue
        try:
            results.append(parse_tencent_quote(line, code))
        except ValueError as exc:
            errors.append(f"{code}：{exc}")
    return results, errors


def save_realtime_quotes(records: list[RealtimeQuote]) -> int:
    """以ETF代码和行情时间为唯一键保存实时快照。"""
    if not records:
        return 0

    rows: list[tuple[object, ...]] = [
        (
            item["code"],
            item["quote_time"],
            item["latest_price"],
            item["previous_close"],
            item["open_price"],
            item["high_price"],
            item["low_price"],
            item["change_amount"],
            item["change_percent"],
            item["volume_hands"],
            item["amount_yuan"],
            item["iopv"],
            item["published_nav"],
            item["currency"],
            item["raw_data"],
        )
        for item in records
    ]

    conn = connect()
    try:
        conn.executemany(
            """
            INSERT INTO realtime_quotes (
                code, quote_time, latest_price, previous_close,
                open_price, high_price, low_price, change_amount,
                change_percent, volume_hands, amount_yuan, iopv,
                published_nav, currency, raw_data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, quote_time) DO UPDATE SET
                latest_price=excluded.latest_price,
                previous_close=excluded.previous_close,
                open_price=excluded.open_price,
                high_price=excluded.high_price,
                low_price=excluded.low_price,
                change_amount=excluded.change_amount,
                change_percent=excluded.change_percent,
                volume_hands=excluded.volume_hands,
                amount_yuan=excluded.amount_yuan,
                iopv=excluded.iopv,
                published_nav=excluded.published_nav,
                currency=excluded.currency,
                raw_data=excluded.raw_data,
                fetched_at=CURRENT_TIMESTAMP
            """,
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


def main() -> None:
    """命令行入口；默认采集一轮，可选按间隔持续采集。"""
    parser = argparse.ArgumentParser(description="基金轮动V2.0腾讯ETF盘中实时行情采集")
    _ = parser.add_argument("--codes", nargs="+", default=None, help="指定ETF代码")
    _ = parser.add_argument("--sleep", type=float, default=DEFAULT_SLEEP, help="连续采集间隔秒数")
    _ = parser.add_argument("--iterations", type=int, default=1, help="采集轮数，默认1；0表示持续运行")
    args = parser.parse_args()

    try:
        sleep_seconds = validate_sleep(cast(float, args.sleep))
    except ValueError as exc:
        parser.error(str(exc))
    iterations = cast(int, args.iterations)
    if iterations < 0:
        parser.error("--iterations不能小于0")

    codes = cast(list[str] | None, args.codes)
    target_codes = codes if codes is not None else load_etf_codes()

    print("=" * 60)
    print("基金轮动 V2.0 - 腾讯ETF盘中实时行情采集")
    print(f"ETF数量：{len(target_codes)} | 采集轮数：{'持续' if iterations == 0 else iterations}")
    print("说明：实时快照写入realtime_quotes，不覆盖daily_quotes。")
    print("=" * 60)

    round_number = 0
    success_total = 0
    failure_total = 0
    while iterations == 0 or round_number < iterations:
        if round_number > 0:
            time.sleep(sleep_seconds)
        round_number += 1
        print()\n        print(f"[采集轮次] {round_number}")
        try:
            records, errors = fetch_realtime_quotes(target_codes)
            saved = save_realtime_quotes(records)
            success_total += len(records)
            failure_total += len(errors)
            for item in records:
                print(
                    f"[成功] {item['code']} {item['name']} | "
                    f"最新价={item['latest_price']:.4f} | "
                    f"涨跌幅={item['change_percent']}% | "
                    f"行情时间={item['quote_time']}"
                )
            for error in errors:
                print(f"[失败] {error}")
            print(f"[本轮结果] 成功{len(records)}只，失败{len(errors)}只，写入/更新{saved}条")
        except Exception as exc:
            failure_total += len(target_codes)
            print(f"[采集失败] {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 腾讯接口触发限流，停止连续采集。")
                break
        if iterations == 0:
            print(f"[等待] {sleep_seconds:g}秒后进行下一轮")

    print("=" * 60)
    print(f"累计成功记录：{success_total} | 累计失败数：{failure_total}")
    print("实时行情采集结束。")


if __name__ == "__main__":
    main()
, line.strip())
    if match is None:
        raise ValueError(f"{expected_code} 腾讯接口返回格式错误")

    raw_data = match.group(1)
    fields = raw_data.split("~")
    if len(fields) < MIN_FIELDS:
        raise ValueError(
            f"{expected_code} 腾讯接口字段不足：{len(fields)}，至少需要{MIN_FIELDS}"
        )
    if fields[2].strip() != expected_code:
        raise ValueError(f"{expected_code} 返回代码不匹配")

    latest_price = _number(fields, 3, positive=True)
    previous_close = _number(fields, 4, positive=True)
    if latest_price is None or previous_close is None:
        raise ValueError(f"{expected_code} 最新价或昨收价无效")

    quote_time = fields[30].strip()
    if not re.fullmatch(r"\\d{14}", quote_time):
        raise ValueError(f"{expected_code} 行情时间格式错误：{quote_time}")
    try:
        datetime.strptime(quote_time, "%Y%m%d%H%M%S")
    except ValueError as exc:
        raise ValueError(f"{expected_code} 行情时间不是有效日期时间：{quote_time}") from exc

    amount_wan = _number(fields, 37)
    return {
        "code": expected_code,
        "name": fields[1].strip(),
        "quote_time": quote_time,
        "latest_price": latest_price,
        "previous_close": previous_close,
        "open_price": _number(fields, 5, positive=True),
        "high_price": _number(fields, 33, positive=True),
        "low_price": _number(fields, 34, positive=True),
        "change_amount": _number(fields, 31),
        "change_percent": _number(fields, 32),
        "volume_hands": _number(fields, 36),
        "amount_yuan": amount_wan * 10000 if amount_wan is not None else None,
        "iopv": _number(fields, 78, positive=True),
        "published_nav": _number(fields, 81, positive=True),
        "currency": fields[82].strip(),
        "raw_data": raw_data,
    }


def load_etf_codes() -> list[str]:
    """从ETF基础资料表读取ETF代码。"""
    conn = connect()
    try:
        rows = cast(
            list[tuple[str, ...]],
            conn.execute("SELECT code FROM etf_master ORDER BY category, code").fetchall(),
        )
    finally:
        conn.close()
    codes = [str(row[0]) for row in rows]
    if not codes:
        raise RuntimeError("etf_master中没有ETF，请先初始化ETF基础资料")
    return codes


def fetch_realtime_quotes(codes: list[str]) -> tuple[list[RealtimeQuote], list[str]]:
    """一次请求批量获取ETF实时行情，返回成功记录和错误信息。"""
    if not codes:
        raise ValueError("ETF代码列表不能为空")

    market_codes = [normalize_code(code) for code in codes]
    response = requests.get(
        TX_URL + ",".join(market_codes),
        timeout=DEFAULT_TIMEOUT,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()
    response.encoding = "gbk"

    lines = response.text.strip().splitlines()
    results: list[RealtimeQuote] = []
    errors: list[str] = []
    for code in codes:
        market_code = normalize_code(code)
        prefix = f"v_{market_code}="
        line = next((item for item in lines if item.startswith(prefix)), None)
        if line is None:
            errors.append(f"{code}：腾讯接口没有返回数据")
            continue
        try:
            results.append(parse_tencent_quote(line, code))
        except ValueError as exc:
            errors.append(f"{code}：{exc}")
    return results, errors


def save_realtime_quotes(records: list[RealtimeQuote]) -> int:
    """以ETF代码和行情时间为唯一键保存实时快照。"""
    if not records:
        return 0

    rows: list[tuple[object, ...]] = [
        (
            item["code"],
            item["quote_time"],
            item["latest_price"],
            item["previous_close"],
            item["open_price"],
            item["high_price"],
            item["low_price"],
            item["change_amount"],
            item["change_percent"],
            item["volume_hands"],
            item["amount_yuan"],
            item["iopv"],
            item["published_nav"],
            item["currency"],
            item["raw_data"],
        )
        for item in records
    ]

    conn = connect()
    try:
        conn.executemany(
            """
            INSERT INTO realtime_quotes (
                code, quote_time, latest_price, previous_close,
                open_price, high_price, low_price, change_amount,
                change_percent, volume_hands, amount_yuan, iopv,
                published_nav, currency, raw_data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, quote_time) DO UPDATE SET
                latest_price=excluded.latest_price,
                previous_close=excluded.previous_close,
                open_price=excluded.open_price,
                high_price=excluded.high_price,
                low_price=excluded.low_price,
                change_amount=excluded.change_amount,
                change_percent=excluded.change_percent,
                volume_hands=excluded.volume_hands,
                amount_yuan=excluded.amount_yuan,
                iopv=excluded.iopv,
                published_nav=excluded.published_nav,
                currency=excluded.currency,
                raw_data=excluded.raw_data,
                fetched_at=CURRENT_TIMESTAMP
            """,
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


def main() -> None:
    """命令行入口；默认采集一轮，可选按间隔持续采集。"""
    parser = argparse.ArgumentParser(description="基金轮动V2.0腾讯ETF盘中实时行情采集")
    _ = parser.add_argument("--codes", nargs="+", default=None, help="指定ETF代码")
    _ = parser.add_argument("--sleep", type=float, default=DEFAULT_SLEEP, help="连续采集间隔秒数")
    _ = parser.add_argument("--iterations", type=int, default=1, help="采集轮数，默认1；0表示持续运行")
    args = parser.parse_args()

    try:
        sleep_seconds = validate_sleep(cast(float, args.sleep))
    except ValueError as exc:
        parser.error(str(exc))
    iterations = cast(int, args.iterations)
    if iterations < 0:
        parser.error("--iterations不能小于0")

    codes = cast(list[str] | None, args.codes)
    target_codes = codes if codes is not None else load_etf_codes()

    print("=" * 60)
    print("基金轮动 V2.0 - 腾讯ETF盘中实时行情采集")
    print(f"ETF数量：{len(target_codes)} | 采集轮数：{'持续' if iterations == 0 else iterations}")
    print("说明：实时快照写入realtime_quotes，不覆盖daily_quotes。")
    print("=" * 60)

    round_number = 0
    success_total = 0
    failure_total = 0
    while iterations == 0 or round_number < iterations:
        if round_number > 0:
            time.sleep(sleep_seconds)
        round_number += 1
        print(f"\\n[采集轮次] {round_number}")
        try:
            records, errors = fetch_realtime_quotes(target_codes)
            saved = save_realtime_quotes(records)
            success_total += len(records)
            failure_total += len(errors)
            for item in records:
                print(
                    f"[成功] {item['code']} {item['name']} | "
                    f"最新价={item['latest_price']:.4f} | "
                    f"涨跌幅={item['change_percent']}% | "
                    f"行情时间={item['quote_time']}"
                )
            for error in errors:
                print(f"[失败] {error}")
            print(f"[本轮结果] 成功{len(records)}只，失败{len(errors)}只，写入/更新{saved}条")
        except Exception as exc:
            failure_total += len(target_codes)
            print(f"[采集失败] {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 腾讯接口触发限流，停止连续采集。")
                break
        if iterations == 0:
            print(f"[等待] {sleep_seconds:g}秒后进行下一轮")

    print("=" * 60)
    print(f"累计成功记录：{success_total} | 累计失败数：{failure_total}")
    print("实时行情采集结束。")


if __name__ == "__main__":
    main()
, line.strip())
    if match is None:
        raise ValueError(f"{expected_code} 腾讯接口返回格式错误")

    raw_data = match.group(1)
    fields = raw_data.split("~")
    if len(fields) < MIN_FIELDS:
        raise ValueError(
            f"{expected_code} 腾讯接口字段不足：{len(fields)}，至少需要{MIN_FIELDS}"
        )
    if fields[2].strip() != expected_code:
        raise ValueError(f"{expected_code} 返回代码不匹配")

    latest_price = _number(fields, 3, positive=True)
    previous_close = _number(fields, 4, positive=True)
    if latest_price is None or previous_close is None:
        raise ValueError(f"{expected_code} 最新价或昨收价无效")

    quote_time = fields[30].strip()
    if not re.fullmatch(r"\d{14}", quote_time):
        raise ValueError(f"{expected_code} 行情时间格式错误：{quote_time}")
    try:
        datetime.strptime(quote_time, "%Y%m%d%H%M%S")
    except ValueError as exc:
        raise ValueError(f"{expected_code} 行情时间不是有效日期时间：{quote_time}") from exc

    amount_wan = _number(fields, 37)
    return {
        "code": expected_code,
        "name": fields[1].strip(),
        "quote_time": quote_time,
        "latest_price": latest_price,
        "previous_close": previous_close,
        "open_price": _number(fields, 5, positive=True),
        "high_price": _number(fields, 33, positive=True),
        "low_price": _number(fields, 34, positive=True),
        "change_amount": _number(fields, 31),
        "change_percent": _number(fields, 32),
        "volume_hands": _number(fields, 36),
        "amount_yuan": amount_wan * 10000 if amount_wan is not None else None,
        "iopv": _number(fields, 78, positive=True),
        "published_nav": _number(fields, 81, positive=True),
        "currency": fields[82].strip(),
        "raw_data": raw_data,
    }


def load_etf_codes() -> list[str]:
    """从ETF基础资料表读取ETF代码。"""
    conn = connect()
    try:
        rows = cast(
            list[tuple[str, ...]],
            conn.execute("SELECT code FROM etf_master ORDER BY category, code").fetchall(),
        )
    finally:
        conn.close()
    codes = [str(row[0]) for row in rows]
    if not codes:
        raise RuntimeError("etf_master中没有ETF，请先初始化ETF基础资料")
    return codes


def fetch_realtime_quotes(codes: list[str]) -> tuple[list[RealtimeQuote], list[str]]:
    """一次请求批量获取ETF实时行情，返回成功记录和错误信息。"""
    if not codes:
        raise ValueError("ETF代码列表不能为空")

    market_codes = [normalize_code(code) for code in codes]
    response = requests.get(
        TX_URL + ",".join(market_codes),
        timeout=DEFAULT_TIMEOUT,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()
    response.encoding = "gbk"

    lines = response.text.strip().splitlines()
    results: list[RealtimeQuote] = []
    errors: list[str] = []
    for code in codes:
        market_code = normalize_code(code)
        prefix = f"v_{market_code}="
        line = next((item for item in lines if item.startswith(prefix)), None)
        if line is None:
            errors.append(f"{code}：腾讯接口没有返回数据")
            continue
        try:
            results.append(parse_tencent_quote(line, code))
        except ValueError as exc:
            errors.append(f"{code}：{exc}")
    return results, errors


def save_realtime_quotes(records: list[RealtimeQuote]) -> int:
    """以ETF代码和行情时间为唯一键保存实时快照。"""
    if not records:
        return 0

    rows: list[tuple[object, ...]] = [
        (
            item["code"],
            item["quote_time"],
            item["latest_price"],
            item["previous_close"],
            item["open_price"],
            item["high_price"],
            item["low_price"],
            item["change_amount"],
            item["change_percent"],
            item["volume_hands"],
            item["amount_yuan"],
            item["iopv"],
            item["published_nav"],
            item["currency"],
            item["raw_data"],
        )
        for item in records
    ]

    conn = connect()
    try:
        conn.executemany(
            """
            INSERT INTO realtime_quotes (
                code, quote_time, latest_price, previous_close,
                open_price, high_price, low_price, change_amount,
                change_percent, volume_hands, amount_yuan, iopv,
                published_nav, currency, raw_data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, quote_time) DO UPDATE SET
                latest_price=excluded.latest_price,
                previous_close=excluded.previous_close,
                open_price=excluded.open_price,
                high_price=excluded.high_price,
                low_price=excluded.low_price,
                change_amount=excluded.change_amount,
                change_percent=excluded.change_percent,
                volume_hands=excluded.volume_hands,
                amount_yuan=excluded.amount_yuan,
                iopv=excluded.iopv,
                published_nav=excluded.published_nav,
                currency=excluded.currency,
                raw_data=excluded.raw_data,
                fetched_at=CURRENT_TIMESTAMP
            """,
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


def main() -> None:
    """命令行入口；默认采集一轮，可选按间隔持续采集。"""
    parser = argparse.ArgumentParser(description="基金轮动V2.0腾讯ETF盘中实时行情采集")
    _ = parser.add_argument("--codes", nargs="+", default=None, help="指定ETF代码")
    _ = parser.add_argument("--sleep", type=float, default=DEFAULT_SLEEP, help="连续采集间隔秒数")
    _ = parser.add_argument("--iterations", type=int, default=1, help="采集轮数，默认1；0表示持续运行")
    args = parser.parse_args()

    try:
        sleep_seconds = validate_sleep(cast(float, args.sleep))
    except ValueError as exc:
        parser.error(str(exc))
    iterations = cast(int, args.iterations)
    if iterations < 0:
        parser.error("--iterations不能小于0")

    codes = cast(list[str] | None, args.codes)
    target_codes = codes if codes is not None else load_etf_codes()

    print("=" * 60)
    print("基金轮动 V2.0 - 腾讯ETF盘中实时行情采集")
    print(f"ETF数量：{len(target_codes)} | 采集轮数：{'持续' if iterations == 0 else iterations}")
    print("说明：实时快照写入realtime_quotes，不覆盖daily_quotes。")
    print("=" * 60)

    round_number = 0
    success_total = 0
    failure_total = 0
    while iterations == 0 or round_number < iterations:
        if round_number > 0:
            time.sleep(sleep_seconds)
        round_number += 1
        print(f"\n[采集轮次] {round_number}")
        try:
            records, errors = fetch_realtime_quotes(target_codes)
            saved = save_realtime_quotes(records)
            success_total += len(records)
            failure_total += len(errors)
            for item in records:
                print(
                    f"[成功] {item['code']} {item['name']} | "
                    f"最新价={item['latest_price']:.4f} | "
                    f"涨跌幅={item['change_percent']}% | "
                    f"行情时间={item['quote_time']}"
                )
            for error in errors:
                print(f"[失败] {error}")
            print(f"[本轮结果] 成功{len(records)}只，失败{len(errors)}只，写入/更新{saved}条")
        except Exception as exc:
            failure_total += len(target_codes)
            print(f"[采集失败] {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 腾讯接口触发限流，停止连续采集。")
                break
        if iterations == 0:
            print(f"[等待] {sleep_seconds:g}秒后进行下一轮")

    print("=" * 60)
    print(f"累计成功记录：{success_total} | 累计失败数：{failure_total}")
    print("实时行情采集结束。")


if __name__ == "__main__":
    main()
, line.strip())
    if match is None:
        raise ValueError(f"{expected_code} 腾讯接口返回格式错误")

    raw_data = match.group(1)
    fields = raw_data.split("~")
    if len(fields) < MIN_FIELDS:
        raise ValueError(
            f"{expected_code} 腾讯接口字段不足：{len(fields)}，至少需要{MIN_FIELDS}"
        )
    if fields[2].strip() != expected_code:
        raise ValueError(f"{expected_code} 返回代码不匹配")

    latest_price = _number(fields, 3, positive=True)
    previous_close = _number(fields, 4, positive=True)
    if latest_price is None or previous_close is None:
        raise ValueError(f"{expected_code} 最新价或昨收价无效")

    quote_time = fields[30].strip()
    if not re.fullmatch(r"\\d{14}", quote_time):
        raise ValueError(f"{expected_code} 行情时间格式错误：{quote_time}")
    try:
        datetime.strptime(quote_time, "%Y%m%d%H%M%S")
    except ValueError as exc:
        raise ValueError(f"{expected_code} 行情时间不是有效日期时间：{quote_time}") from exc

    amount_wan = _number(fields, 37)
    return {
        "code": expected_code,
        "name": fields[1].strip(),
        "quote_time": quote_time,
        "latest_price": latest_price,
        "previous_close": previous_close,
        "open_price": _number(fields, 5, positive=True),
        "high_price": _number(fields, 33, positive=True),
        "low_price": _number(fields, 34, positive=True),
        "change_amount": _number(fields, 31),
        "change_percent": _number(fields, 32),
        "volume_hands": _number(fields, 36),
        "amount_yuan": amount_wan * 10000 if amount_wan is not None else None,
        "iopv": _number(fields, 78, positive=True),
        "published_nav": _number(fields, 81, positive=True),
        "currency": fields[82].strip(),
        "raw_data": raw_data,
    }


def load_etf_codes() -> list[str]:
    """从ETF基础资料表读取ETF代码。"""
    conn = connect()
    try:
        rows = cast(
            list[tuple[str, ...]],
            conn.execute("SELECT code FROM etf_master ORDER BY category, code").fetchall(),
        )
    finally:
        conn.close()
    codes = [str(row[0]) for row in rows]
    if not codes:
        raise RuntimeError("etf_master中没有ETF，请先初始化ETF基础资料")
    return codes


def fetch_realtime_quotes(codes: list[str]) -> tuple[list[RealtimeQuote], list[str]]:
    """一次请求批量获取ETF实时行情，返回成功记录和错误信息。"""
    if not codes:
        raise ValueError("ETF代码列表不能为空")

    market_codes = [normalize_code(code) for code in codes]
    response = requests.get(
        TX_URL + ",".join(market_codes),
        timeout=DEFAULT_TIMEOUT,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()
    response.encoding = "gbk"

    lines = response.text.strip().splitlines()
    results: list[RealtimeQuote] = []
    errors: list[str] = []
    for code in codes:
        market_code = normalize_code(code)
        prefix = f"v_{market_code}="
        line = next((item for item in lines if item.startswith(prefix)), None)
        if line is None:
            errors.append(f"{code}：腾讯接口没有返回数据")
            continue
        try:
            results.append(parse_tencent_quote(line, code))
        except ValueError as exc:
            errors.append(f"{code}：{exc}")
    return results, errors


def save_realtime_quotes(records: list[RealtimeQuote]) -> int:
    """以ETF代码和行情时间为唯一键保存实时快照。"""
    if not records:
        return 0

    rows: list[tuple[object, ...]] = [
        (
            item["code"],
            item["quote_time"],
            item["latest_price"],
            item["previous_close"],
            item["open_price"],
            item["high_price"],
            item["low_price"],
            item["change_amount"],
            item["change_percent"],
            item["volume_hands"],
            item["amount_yuan"],
            item["iopv"],
            item["published_nav"],
            item["currency"],
            item["raw_data"],
        )
        for item in records
    ]

    conn = connect()
    try:
        conn.executemany(
            """
            INSERT INTO realtime_quotes (
                code, quote_time, latest_price, previous_close,
                open_price, high_price, low_price, change_amount,
                change_percent, volume_hands, amount_yuan, iopv,
                published_nav, currency, raw_data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code, quote_time) DO UPDATE SET
                latest_price=excluded.latest_price,
                previous_close=excluded.previous_close,
                open_price=excluded.open_price,
                high_price=excluded.high_price,
                low_price=excluded.low_price,
                change_amount=excluded.change_amount,
                change_percent=excluded.change_percent,
                volume_hands=excluded.volume_hands,
                amount_yuan=excluded.amount_yuan,
                iopv=excluded.iopv,
                published_nav=excluded.published_nav,
                currency=excluded.currency,
                raw_data=excluded.raw_data,
                fetched_at=CURRENT_TIMESTAMP
            """,
            rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


def main() -> None:
    """命令行入口；默认采集一轮，可选按间隔持续采集。"""
    parser = argparse.ArgumentParser(description="基金轮动V2.0腾讯ETF盘中实时行情采集")
    _ = parser.add_argument("--codes", nargs="+", default=None, help="指定ETF代码")
    _ = parser.add_argument("--sleep", type=float, default=DEFAULT_SLEEP, help="连续采集间隔秒数")
    _ = parser.add_argument("--iterations", type=int, default=1, help="采集轮数，默认1；0表示持续运行")
    args = parser.parse_args()

    try:
        sleep_seconds = validate_sleep(cast(float, args.sleep))
    except ValueError as exc:
        parser.error(str(exc))
    iterations = cast(int, args.iterations)
    if iterations < 0:
        parser.error("--iterations不能小于0")

    codes = cast(list[str] | None, args.codes)
    target_codes = codes if codes is not None else load_etf_codes()

    print("=" * 60)
    print("基金轮动 V2.0 - 腾讯ETF盘中实时行情采集")
    print(f"ETF数量：{len(target_codes)} | 采集轮数：{'持续' if iterations == 0 else iterations}")
    print("说明：实时快照写入realtime_quotes，不覆盖daily_quotes。")
    print("=" * 60)

    round_number = 0
    success_total = 0
    failure_total = 0
    while iterations == 0 or round_number < iterations:
        if round_number > 0:
            time.sleep(sleep_seconds)
        round_number += 1
        print(f"\\n[采集轮次] {round_number}")
        try:
            records, errors = fetch_realtime_quotes(target_codes)
            saved = save_realtime_quotes(records)
            success_total += len(records)
            failure_total += len(errors)
            for item in records:
                print(
                    f"[成功] {item['code']} {item['name']} | "
                    f"最新价={item['latest_price']:.4f} | "
                    f"涨跌幅={item['change_percent']}% | "
                    f"行情时间={item['quote_time']}"
                )
            for error in errors:
                print(f"[失败] {error}")
            print(f"[本轮结果] 成功{len(records)}只，失败{len(errors)}只，写入/更新{saved}条")
        except Exception as exc:
            failure_total += len(target_codes)
            print(f"[采集失败] {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 腾讯接口触发限流，停止连续采集。")
                break
        if iterations == 0:
            print(f"[等待] {sleep_seconds:g}秒后进行下一轮")

    print("=" * 60)
    print(f"累计成功记录：{success_total} | 累计失败数：{failure_total}")
    print("实时行情采集结束。")


if __name__ == "__main__":
    main()
