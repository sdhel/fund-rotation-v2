"""基金轮动 V2.0 - ETF历史净值采集与SQLite入库模块。"""

import argparse
import math
import time
import sys
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import TypeAlias, cast

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from .acquisition import DEFAULT_SLEEP_SECONDS, is_rate_limit_error, validate_date_range, validate_sleep
from src.DT0.dt0_1_db import connect

SOURCE: str = "akshare.fund_exchange_nav_hist_em"

DEFAULT_START_DATE: str = "20000101"
DEFAULT_SLEEP: float = DEFAULT_SLEEP_SECONDS

REQUIRED_COLUMNS: list[str] = [
    "净值日期",
    "单位净值",
    "累计净值",
]

NavRecord: TypeAlias = tuple[
    str,
    str,
    float,
    float | None,
    str,
]

_UPSERT_NAV_SQL: str = """
INSERT INTO daily_nav (
    code,
    nav_date,
    unit_nav,
    accum_nav,
    source
)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(code, nav_date)
DO UPDATE SET
    unit_nav = excluded.unit_nav,
    accum_nav = excluded.accum_nav,
    source = excluded.source,
    updated_at = CURRENT_TIMESTAMP;
"""


def normalize_nav_date(value: object) -> str:
    """将净值日期转换为YYYY-MM-DD。"""
    text: str = str(value).strip()

    parsed_date: date = date.fromisoformat(text[:10])

    return parsed_date.isoformat()


def parse_nav_value(
    value: object,
    field_name: str,
    allow_none: bool = False,
) -> float | None:
    """校验净值数值。"""
    if bool(pd.isna(value)):  # pyright: ignore[reportUnknownMemberType]
        if allow_none:
            return None
        raise ValueError(f"{field_name}不能为空")

    result: float = float(cast(float | str | int, value))

    if not math.isfinite(result) or result <= 0:
        if allow_none and (math.isnan(result) or result == 0):
            return None
        raise ValueError(f"{field_name}数值无效：{value}")

    return result


def load_etf_codes() -> list[str]:
    """从ETF基础资料表读取全部ETF代码。"""
    conn = connect()

    try:
        rows = cast(
            list[tuple[object, ...]],
            conn.execute("""
                SELECT code
                FROM etf_master
                ORDER BY category, code
                """).fetchall(),
        )
    finally:
        conn.close()

    codes: list[str] = [str(row[0]) for row in rows]

    if not codes:
        raise RuntimeError("etf_master中没有ETF，请先初始化ETF基础资料")

    return codes


def fetch_one_etf(
    code: str,
    start_date: str,
    end_date: str,
) -> list[NavRecord]:
    """获取一只ETF的历史正式净值。"""
    df: pd.DataFrame = ak.fund_exchange_nav_hist_em(
        fund=code,
        start_date=start_date,
        end_date=end_date,
    )

    if df.empty:
        raise ValueError("接口没有返回历史净值")

    missing_columns: list[str] = [column for column in REQUIRED_COLUMNS if column not in df.columns]

    if missing_columns:
        raise ValueError(f"接口缺少必要字段：{missing_columns}")

    nav_df = cast(
        pd.DataFrame,
        df.loc[:, REQUIRED_COLUMNS].copy(),
    )

    records: list[NavRecord] = []

    rows_iter = cast(
        Iterable[tuple[object, ...]],
        nav_df.itertuples(index=False, name=None),
    )

    for row in rows_iter:
        nav_date: str = normalize_nav_date(row[0])

        unit_nav_value: float | None = parse_nav_value(
            row[1],
            "单位净值",
        )

        accum_nav_value: float | None = parse_nav_value(
            row[2],
            "累计净值",
            allow_none=True,
        )

        if unit_nav_value is None:
            raise ValueError(f"{nav_date}单位净值无效")

        records.append((
            code,
            nav_date,
            unit_nav_value,
            accum_nav_value,
            SOURCE,
        ))

    if not records:
        raise ValueError("没有有效的历史净值记录")

    return records


def save_nav_records(records: list[NavRecord]) -> None:
    """批量写入历史净值，发生异常时整体回滚。"""
    if not records:
        raise ValueError("没有可写入的净值记录")

    conn = connect()

    try:
        _ = conn.executemany(
            _UPSERT_NAV_SQL,
            records,
        )
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()



def fetch_latest_nav() -> int:
    """获取每只ETF最近30个自然日内最新正式净值并写入daily_nav。"""
    end_date: date = date.today()
    start_date: date = end_date - timedelta(days=30)
    start_text: str = start_date.strftime("%Y%m%d")
    end_text: str = end_date.strftime("%Y%m%d")
    start_text, end_text = validate_date_range(start_text, end_text)

    codes: list[str] = load_etf_codes()
    latest_records: list[NavRecord] = []
    success: int = 0
    failed: int = 0

    print("=" * 65)
    print("基金轮动 V2.0 - 最新正式净值采集与入库")
    print(f"数据源：{SOURCE}")
    print(f"查询区间：{start_text} 至 {end_text}")
    print(f"ETF数量：{len(codes)}")
    print("=" * 65)

    for index, code in enumerate(codes):
        if index > 0:
            time.sleep(DEFAULT_SLEEP)

        try:
            records: list[NavRecord] = fetch_one_etf(code, start_text, end_text)
            latest_record: NavRecord = max(records, key=lambda item: item[1])
            latest_records.append(latest_record)
            success += 1
            print(
                f"[成功] {code} | 净值日期：{latest_record[1]} | "
                f"单位净值：{latest_record[2]} | 累计净值：{latest_record[3]}"
            )
        except Exception as exc:
            failed += 1
            print(f"[失败] {code} | {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 已停止后续请求，先保存已成功取得的数据。")
                break

    if latest_records:
        save_nav_records(latest_records)
        print(f"[入库成功] {len(latest_records)}条最新正式净值记录（UPSERT）")
    else:
        print("[提示] 未取得有效正式净值，本次没有写入数据库。")

    print(f"采集成功：{success}只 | 采集失败：{failed}只")
    print("采集结束。")

    if failed > 0 or not latest_records:
        return 1
    return 0


def main() -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="基金轮动 V2.0 ETF历史净值采集与入库")

    _ = parser.add_argument(
        "--start-date",
        type=str,
        default=DEFAULT_START_DATE,
        help="开始日期，格式YYYYMMDD，默认20000101",
    )

    _ = parser.add_argument(
        "--end-date",
        type=str,
        default=datetime.now().strftime("%Y%m%d"),
        help="结束日期，格式YYYYMMDD，默认今天",
    )

    _ = parser.add_argument(
        "--codes",
        nargs="+",
        default=None,
        help="指定ETF代码，例如159742；可同时指定多个代码，默认全部ETF",
    )

    _ = parser.add_argument(
        "--sleep",
        type=float,
        default=DEFAULT_SLEEP,
        help="每只ETF请求间隔秒数，默认2秒",
    )

    args = parser.parse_args()

    try:
        start_date, end_date = validate_date_range(
            cast(str, args.start_date),
            cast(str, args.end_date),
        )
    except ValueError as exc:
        parser.error(str(exc))

    try:
        sleep_seconds: float = validate_sleep(cast(float, args.sleep))
    except ValueError as exc:
        parser.error(str(exc))

    available_codes: list[str] = load_etf_codes()
    requested_codes: list[str] | None = cast(list[str] | None, args.codes)

    if requested_codes is None:
        codes: list[str] = available_codes
    else:
        unknown_codes: list[str] = sorted(set(requested_codes) - set(available_codes))
        if unknown_codes:
            parser.error(f"以下ETF代码不在etf_master中：{unknown_codes}")
        requested_set: set[str] = set(requested_codes)
        codes = [code for code in available_codes if code in requested_set]

    print("=" * 65)
    print("基金轮动 V2.0 - ETF历史净值采集")
    print(f"数据源：{SOURCE}")
    print(f"AKShare版本：{ak.__version__}")
    print(f"ETF数量：{len(codes)}")
    print(f"净值日期：{start_date} 至 {end_date}")
    print("=" * 65)

    all_records: list[NavRecord] = []
    success: int = 0
    failed: int = 0

    for index, code in enumerate(codes):
        if index > 0:
            time.sleep(sleep_seconds)

        try:
            records: list[NavRecord] = fetch_one_etf(
                code,
                start_date,
                end_date,
            )

            all_records.extend(records)
            success += 1

            print(f"[成功] {code} | 获取 {len(records)} 条历史净值")

        except Exception as exc:
            failed += 1
            print(f"[失败] {code} | {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 历史净值接口触发限流，已停止后续请求。")
                print("[限流] 请等待5~10分钟后再重跑；等待期间不要重复调用接口。")
                break

    print("-" * 65)

    if all_records:
        try:
            save_nav_records(all_records)
            print(f"[成功] SQLite批量入库完成：{len(all_records)}条记录")
        except Exception as exc:
            print(f"[失败] SQLite批量入库失败：{type(exc).__name__}: {exc}")
            raise
    else:
        print("[提示] 没有有效记录，本次未写入数据库。")

    print("=" * 65)
    print(f"ETF采集成功：{success}只")
    print(f"ETF采集失败：{failed}只")
    print(f"待入库记录：{len(all_records)}条")
    print("[提示] 重复运行采用UPSERT，不会产生重复主键记录。")
    print("采集结束。")

    if failed > 0 or not all_records:
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
