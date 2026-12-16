"""基金轮动 V2.0 - 历史净值数据质量检查模块。

本模块只读检查 daily_nav，不修改或自动修复任何净值数据。
"""

import argparse
import math
import sqlite3
import sys
from datetime import date
from typing import TypedDict, cast

from src.DT0.dt0_1_db import DB_PATH

class NavSummary(TypedDict):
    code: str
    count: int
    first_date: str | None
    last_date: str | None


class QualityIssue(TypedDict):
    level: str
    code: str
    nav_date: str
    field: str
    message: str


def connect_readonly() -> sqlite3.Connection:
    """以只读模式连接当前配置的数据库，避免检查过程写入数据。"""
    database_uri: str = f"{DB_PATH.resolve().as_uri()}?mode=ro"
    conn: sqlite3.Connection = sqlite3.connect(database_uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _is_valid_positive_number(value: object) -> bool:
    """判断字段是否为有限且大于0的数值。"""
    if value is None:
        return False

    try:
        number: float = float(cast(float | int | str, value))
    except (TypeError, ValueError):
        return False

    return math.isfinite(number) and number > 0


def load_etf_codes(conn: sqlite3.Connection) -> list[str]:
    """读取ETF基础资料中的代码。"""
    rows = conn.execute(
        "SELECT code FROM etf_master ORDER BY code"
    ).fetchall()
    return [str(row["code"]) for row in rows]


def validate_nav(
    conn: sqlite3.Connection,
    codes: list[str] | None = None,
) -> tuple[list[NavSummary], list[QualityIssue], int]:
    """检查净值字段、日期、数据来源和重复主键，返回汇总与异常。"""
    available_codes: list[str] = load_etf_codes(conn)

    if codes is None:
        selected_codes: list[str] = available_codes
    else:
        unknown_codes: list[str] = sorted(set(codes) - set(available_codes))
        if unknown_codes:
            raise ValueError(f"以下ETF代码不在etf_master中：{unknown_codes}")
        requested_codes: set[str] = set(codes)
        selected_codes = [
            code for code in available_codes if code in requested_codes
        ]

    summaries: list[NavSummary] = []
    issues: list[QualityIssue] = []
    total_records: int = 0

    for code in selected_codes:
        summary_row = conn.execute(
            """
            SELECT COUNT(*) AS record_count,
                   MIN(nav_date) AS first_date,
                   MAX(nav_date) AS last_date
            FROM daily_nav
            WHERE code = ?
            """,
            (code,),
        ).fetchone()

        record_count: int = int(summary_row["record_count"])
        first_date: str | None = cast(str | None, summary_row["first_date"])
        last_date: str | None = cast(str | None, summary_row["last_date"])
        total_records += record_count

        summaries.append(
            {
                "code": code,
                "count": record_count,
                "first_date": first_date,
                "last_date": last_date,
            }
        )

        if record_count == 0:
            issues.append(
                {
                    "level": "WARNING",
                    "code": code,
                    "nav_date": "-",
                    "field": "daily_nav",
                    "message": "该ETF没有历史净值记录",
                }
            )

        rows = conn.execute(
            """
            SELECT code, nav_date, unit_nav, accum_nav, source
            FROM daily_nav
            WHERE code = ?
            ORDER BY nav_date
            """,
            (code,),
        ).fetchall()

        for row in rows:
            nav_date: str = str(row["nav_date"])
            unit_nav: object = row["unit_nav"]
            accum_nav: object = row["accum_nav"]
            source: object = row["source"]

            try:
                parsed_date: date = date.fromisoformat(nav_date)
                if parsed_date.isoformat() != nav_date:
                    raise ValueError("日期不是标准YYYY-MM-DD格式")
            except ValueError:
                issues.append(
                    {
                        "level": "ERROR",
                        "code": code,
                        "nav_date": nav_date,
                        "field": "nav_date",
                        "message": "净值日期无效或格式不是YYYY-MM-DD",
                    }
                )

            if not _is_valid_positive_number(unit_nav):
                issues.append(
                    {
                        "level": "ERROR",
                        "code": code,
                        "nav_date": nav_date,
                        "field": "unit_nav",
                        "message": f"单位净值缺失、非数值、非有限值或非正数：{unit_nav}",
                    }
                )

            if accum_nav is None:
                issues.append(
                    {
                        "level": "WARNING",
                        "code": code,
                        "nav_date": nav_date,
                        "field": "accum_nav",
                        "message": "累计净值为空；保留原始空值，不自动填充",
                    }
                )
            elif not _is_valid_positive_number(accum_nav):
                issues.append(
                    {
                        "level": "ERROR",
                        "code": code,
                        "nav_date": nav_date,
                        "field": "accum_nav",
                        "message": f"累计净值非数值、非有限值或非正数：{accum_nav}",
                    }
                )

            if source is None or not str(source).strip():
                issues.append(
                    {
                        "level": "WARNING",
                        "code": code,
                        "nav_date": nav_date,
                        "field": "source",
                        "message": "数据来源为空",
                    }
                )

        duplicate_rows = conn.execute(
            """
            SELECT nav_date, COUNT(*) AS duplicate_count
            FROM daily_nav
            WHERE code = ?
            GROUP BY nav_date
            HAVING COUNT(*) > 1
            """,
            (code,),
        ).fetchall()

        for duplicate in duplicate_rows:
            issues.append(
                {
                    "level": "ERROR",
                    "code": code,
                    "nav_date": str(duplicate["nav_date"]),
                    "field": "primary_key",
                    "message": f"发现重复主键，记录数：{duplicate['duplicate_count']}",
                }
            )

    return summaries, issues, total_records


def print_report(
    summaries: list[NavSummary],
    issues: list[QualityIssue],
    total_records: int,
) -> None:
    """输出可读的数据质量检查报告。"""
    error_count: int = sum(issue["level"] == "ERROR" for issue in issues)
    warning_count: int = sum(issue["level"] == "WARNING" for issue in issues)

    print("=" * 72)
    print("基金轮动 V2.0 - 历史净值数据质量检查")
    print(f"数据库：{DB_PATH}")
    print("=" * 72)

    print("\n===== 各ETF净值覆盖 =====")
    for summary in summaries:
        print(
            f"{summary['code']} | {summary['count']}条 | "
            f"{summary['first_date'] or '-'} 至 {summary['last_date'] or '-'}"
        )

    print("\n===== 检查汇总 =====")
    print(f"检查ETF数量：{len(summaries)}")
    print(f"净值记录总数：{total_records}")
    print(f"错误数量：{error_count}")
    print(f"警告数量：{warning_count}")

    if issues:
        print("\n===== 异常明细 =====")
        for issue in issues:
            print(
                f"[{issue['level']}] {issue['code']} | "
                f"{issue['nav_date']} | {issue['field']} | {issue['message']}"
            )
    else:
        print("\n[通过] 未发现数据质量异常。")

    if error_count == 0 and warning_count == 0:
        print("\n[通过] 历史净值数据质量检查全部通过。")
    elif error_count == 0:
        print("\n[提示] 未发现错误，但存在需要关注的警告。")
    else:
        print("\n[失败] 发现数据质量错误，请检查异常明细。")


def run_quality_check(
    strict: bool = False,
    codes: list[str] | None = None,
) -> int:
    """供统一主流程调用的质量检查入口；数据库连接保持只读。"""
    if not DB_PATH.exists():
        print(f"[失败] 数据库文件不存在：{DB_PATH}")
        return 1

    conn: sqlite3.Connection | None = None
    try:
        conn = connect_readonly()
        summaries, issues, total_records = validate_nav(conn, codes)
        print_report(summaries, issues, total_records)
    except (sqlite3.Error, ValueError) as exc:
        print(f"[失败] 数据质量检查无法完成：{type(exc).__name__}: {exc}")
        return 1
    finally:
        if conn is not None:
            conn.close()

    has_errors: bool = any(issue["level"] == "ERROR" for issue in issues)
    has_warnings: bool = any(issue["level"] == "WARNING" for issue in issues)

    if has_errors or (strict and has_warnings):
        return 1

    return 0


def main() -> int:
    """命令行入口；默认警告不阻断，--strict可将警告视为失败。"""
    parser = argparse.ArgumentParser(
        description="检查基金轮动 V2.0 历史净值数据质量（只读）"
    )
    _ = parser.add_argument(
        "--codes",
        nargs="+",
        default=None,
        help="指定ETF代码，可同时指定多个；默认检查全部ETF",
    )
    _ = parser.add_argument(
        "--strict",
        action="store_true",
        help="严格模式：存在警告时也返回失败状态",
    )
    args = parser.parse_args()
    return run_quality_check(
        strict=bool(args.strict),
        codes=cast(list[str] | None, args.codes),
    )


if __name__ == "__main__":
    sys.exit(main())
