"""ETF分红数据只读质量检查。"""

import math
from collections.abc import Sequence
from datetime import date
from typing import cast

from src.DT0.dt0_1_db import connect


def run_quality_check(codes: Sequence[str] | None = None) -> int:
    """检查分红记录有效性、重复项及ETF覆盖；不修改数据库。"""
    conn = connect()
    try:
        conn.execute("PRAGMA query_only=ON")
        parameters: tuple[object, ...] = ()
        where_sql: str = ""
        if codes:
            placeholders: str = ",".join("?" for _ in codes)
            where_sql = f"WHERE d.code IN ({placeholders})"
            parameters = tuple(codes)

        rows = cast(
            list[tuple[object, ...]],
            conn.execute(
                f"""
                SELECT d.code, d.ex_date, d.record_date, d.cash_per_unit,
                       d.payment_date, d.source
                FROM distributions AS d
                {where_sql}
                ORDER BY d.code, d.ex_date
                """,
                parameters,
            ).fetchall(),
        )

        etf_rows = cast(
            list[tuple[object, ...]],
            conn.execute("SELECT code FROM etf_master ORDER BY code").fetchall(),
        )
        etf_codes: list[str] = [str(row[0]) for row in etf_rows]

        duplicates = cast(
            list[tuple[object, ...]],
            conn.execute(
                f"""
                SELECT code, ex_date, record_date, cash_per_unit, COUNT(*)
                FROM distributions AS d
                {where_sql}
                GROUP BY code, ex_date, record_date, cash_per_unit
                HAVING COUNT(*) > 1
                """,
                parameters,
            ).fetchall(),
        )
    finally:
        conn.close()

    errors: int = 0
    warnings: int = 0
    counts: dict[str, int] = {code: 0 for code in etf_codes}
    print("=" * 65)
    print("基金轮动 V2.0 - ETF分红数据质量检查（只读）")
    print(f"检查记录：{len(rows)}条")
    print("=" * 65)

    for row in rows:
        code = str(row[0])
        ex_date = row[1]
        record_date = row[2]
        cash_per_unit = row[3]
        payment_date = row[4]
        source = row[5]
        counts[code] = counts.get(code, 0) + 1

        if code not in etf_codes:
            errors += 1
            print(f"[ERROR] {code} | 分红记录对应代码不在etf_master中")

        for field_name, field_value in (("除息日", ex_date), ("权益登记日", record_date)):
            try:
                if not isinstance(field_value, str) or date.fromisoformat(field_value).isoformat() != field_value:
                    raise ValueError("日期不是标准YYYY-MM-DD格式")
            except ValueError:
                errors += 1
                print(f"[ERROR] {code} | {field_name}无效：{field_value!r}")
        if not isinstance(cash_per_unit, (int, float)) or not math.isfinite(float(cash_per_unit)) or float(cash_per_unit) <= 0:
            errors += 1
            print(f"[ERROR] {code} | 分红金额无效：{cash_per_unit!r}")
        if payment_date:
            try:
                if not isinstance(payment_date, str) or date.fromisoformat(payment_date).isoformat() != payment_date:
                    raise ValueError("日期不是标准YYYY-MM-DD格式")
            except ValueError:
                errors += 1
                print(f"[ERROR] {code} | 发放日无效：{payment_date!r}")
        else:
            warnings += 1
            print(f"[WARNING] {code} | {ex_date} | 发放日为空（可能为旧版本历史记录）")
        if not source:
            warnings += 1
            print(f"[WARNING] {code} | {ex_date} | 数据来源标识为空")

    for code in etf_codes:
        print(f"[覆盖] {code} | 分红记录：{counts.get(code, 0)}条")

    for row in duplicates:
        errors += 1
        print(f"[ERROR] 重复记录 | {row[0]} | {row[1]} | {row[2]} | {row[3]} | {row[4]}条")

    if not rows:
        warnings += 1
        print("[WARNING] 当前查询范围没有分红记录；不能据此推断ETF从未分红。")

    print("-" * 65)
    print(f"错误数量：{errors}")
    print(f"警告数量：{warnings}")
    print("[通过] 分红数据质量检查完成。" if errors == 0 else "[失败] 分红数据存在错误。")
    return 1 if errors else 0


def main() -> int:
    """命令行入口。"""
    return run_quality_check()


if __name__ == "__main__":
    raise SystemExit(main())
