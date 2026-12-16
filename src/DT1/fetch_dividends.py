"""ETF历史分红采集与SQLite入库模块。"""

import argparse
import math
import sys
import time
from collections.abc import Iterable
from datetime import date
from typing import TypeAlias, cast

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from .acquisition import DEFAULT_SLEEP_SECONDS, is_rate_limit_error, validate_sleep
from src.DT0.dt0_1_db import connect

SOURCE: str = "akshare.fund_fh_em"
REQUIRED_COLUMNS: list[str] = [
    "基金代码",
    "权益登记日",
    "除息日期",
    "分红",
    "分红发放日",
]

DistributionRecord: TypeAlias = tuple[
    str, str, str, float, str, str
]

_INSERT_DISTRIBUTION_SQL: str = """
INSERT INTO distributions (
    code,
    ex_date,
    record_date,
    cash_per_unit,
    payment_date,
    source
)
SELECT ?, ?, ?, ?, ?, ?
WHERE NOT EXISTS (
    SELECT 1
    FROM distributions
    WHERE code = ?
      AND ex_date = ?
      AND record_date = ?
      AND cash_per_unit = ?
);
"""


def normalize_date(value: object, field_name: str) -> str:
    """将接口日期规范为YYYY-MM-DD，拒绝空值和非法日期。"""
    if pd.isna(value):
        raise ValueError(f"{field_name}为空")

    text: str = str(value).strip()
    parsed: date = date.fromisoformat(text[:10])
    return parsed.isoformat()


def normalize_code(value: object) -> str:
    """将基金代码规范为六位字符串。"""
    if pd.isna(value):
        raise ValueError("基金代码为空")

    code: str = str(value).strip().split(".")[0].zfill(6)
    if len(code) != 6 or not code.isdigit():
        raise ValueError(f"基金代码格式无效：{value!r}")
    return code


def parse_cash_per_unit(value: object) -> float:
    """校验每份现金分红金额。"""
    if pd.isna(value):
        raise ValueError("分红金额为空")

    amount: float = float(cast(float | int | str, value))
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError(f"分红金额必须为正数：{value!r}")
    return amount


def load_etf_codes() -> list[str]:
    """从ETF基础资料表读取本项目管理的ETF代码。"""
    conn = connect()
    try:
        rows = cast(
            list[tuple[object, ...]],
            conn.execute("SELECT code FROM etf_master ORDER BY code").fetchall(),
        )
    finally:
        conn.close()

    codes: list[str] = [str(row[0]) for row in rows]
    if not codes:
        raise RuntimeError("etf_master中没有ETF，请先初始化ETF基础资料")
    return codes


def fetch_year_records(year: int, etf_codes: set[str]) -> list[DistributionRecord]:
    """获取指定年度的分红并过滤为项目ETF。"""
    df: pd.DataFrame = ak.fund_fh_em(year=str(year))
    missing: list[str] = [column for column in REQUIRED_COLUMNS if column not in df.columns]
    if missing:
        raise ValueError(f"{year}年分红接口缺少字段：{missing}")

    records: list[DistributionRecord] = []
    rows: Iterable[tuple[object, ...]] = cast(
        Iterable[tuple[object, ...]],
        df.loc[:, REQUIRED_COLUMNS].itertuples(index=False, name=None),
    )

    for row in rows:
        code: str = normalize_code(row[0])
        if code not in etf_codes:
            continue

        record_date: str = normalize_date(row[1], "权益登记日")
        ex_date: str = normalize_date(row[2], "除息日期")
        cash_per_unit: float = parse_cash_per_unit(row[3])
        payment_date: str = normalize_date(row[4], "分红发放日")
        records.append((
            code,
            ex_date,
            record_date,
            cash_per_unit,
            payment_date,
            SOURCE,
        ))

    return records


def save_distribution_records(records: list[DistributionRecord]) -> int:
    """写入分红记录；使用NOT EXISTS去重，兼容旧表及历史重复数据。"""
    if not records:
        return 0

    conn = connect()
    inserted: int = 0
    try:
        for record in records:
            code, ex_date, record_date, cash_per_unit, payment_date, source = record
            cursor = conn.execute(
                _INSERT_DISTRIBUTION_SQL,
                (
                    code, ex_date, record_date, cash_per_unit, payment_date, source,
                    code, ex_date, record_date, cash_per_unit,
                ),
            )
            inserted += max(cursor.rowcount, 0)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return inserted


def main() -> int:
    """命令行入口；默认仅采集当前年度，历史补录可指定年份区间。"""
    parser = argparse.ArgumentParser(description="ETF历史分红采集与SQLite入库")
    current_year: int = date.today().year
    _ = parser.add_argument("--start-year", type=int, default=current_year, help="起始年份，默认当前年度")
    _ = parser.add_argument("--end-year", type=int, default=current_year, help="结束年份，默认当前年度")
    _ = parser.add_argument("--sleep", type=float, default=DEFAULT_SLEEP_SECONDS, help="年度接口请求间隔秒数")
    args = parser.parse_args()

    start_year: int = cast(int, args.start_year)
    end_year: int = cast(int, args.end_year)
    if start_year < 1990 or end_year > current_year or start_year > end_year:
        parser.error(f"年份范围无效：必须满足1990 <= start-year <= end-year <= {current_year}")

    try:
        sleep_seconds: float = validate_sleep(cast(float, args.sleep))
    except ValueError as exc:
        parser.error(str(exc))

    # 即使主流程未启用通用初始化开关，也先执行幂等迁移，确保旧库具备payment_date列。
    from src.DT0.dt0_2_init_db import initialize_db

    initialize_db()
    etf_codes: set[str] = set(load_etf_codes())
    print("=" * 65)
    print("基金轮动 V2.0 - ETF历史分红采集")
    print(f"数据源：{SOURCE}")
    print(f"年份范围：{start_year} 至 {end_year}")
    print(f"项目ETF：{len(etf_codes)}只")
    print("=" * 65)

    all_records: list[DistributionRecord] = []
    failed_years: list[int] = []

    for year in range(start_year, end_year + 1):
        if year > start_year:
            time.sleep(sleep_seconds)
        try:
            records: list[DistributionRecord] = fetch_year_records(year, etf_codes)
            all_records.extend(records)
            print(f"[成功] {year}年 | 接口查询成功 | 匹配分红记录：{len(records)}条")
        except Exception as exc:
            failed_years.append(year)
            print(f"[失败] {year}年 | {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[限流] 已停止后续年度请求，请等待后再重试。")
                break

    inserted: int = save_distribution_records(all_records)
    print("-" * 65)
    print(f"接口匹配记录：{len(all_records)}条")
    print(f"本次新增入库：{inserted}条")
    print(f"重复跳过：{len(all_records) - inserted}条")
    print(f"失败年度：{failed_years if failed_years else '无'}")
    print("[提示] 查询成功但匹配0条，表示该年度接口未检出本项目ETF分红，不等同于接口失败。")
    print("[提示] 除息日/发放日尚未到达的记录会保留，后续分析时应按日期区分待实施分红。")

    return 1 if failed_years else 0


if __name__ == "__main__":
    sys.exit(main())
