"""只读测试新浪指数历史成分页面的完整性，不连接数据库、不写入文件。"""

from __future__ import annotations

from io import StringIO
from typing import Final

import pandas as pd
import requests


INDEX_CODE: Final[str] = "000922"
INDEX_NAME: Final[str] = "中证红利"
URL: Final[str] = (
    "https://vip.stock.finance.sina.com.cn/corp/go.php/"
    f"vII_HistoryComponent/indexid/{INDEX_CODE}.phtml"
)
REQUIRED_COLUMNS: Final[set[str]] = {
    "品种代码",
    "品种名称",
    "纳入日期",
    "剔除日期",
}


def normalize_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """清理HTML表格列名。"""
    result = frame.copy()
    result.columns = [
        str(column).replace("\\n", "").replace(" ", "").strip()
        for column in result.columns
    ]
    return result


def find_history_table(html: str) -> pd.DataFrame:
    """从HTML中定位包含四个历史成分字段的表格。"""
    tables = pd.read_html(StringIO(html))
    for table in tables:
        normalized = normalize_columns(table)
        if REQUIRED_COLUMNS.issubset(set(normalized.columns)):
            return normalized.loc[:, [
                "品种代码", "品种名称", "纳入日期", "剔除日期"
            ]].copy()
    raise RuntimeError(
        "未找到包含品种代码、品种名称、纳入日期、剔除日期的历史成分表；"
        f"页面共解析出 {len(tables)} 张表。"
    )


def main() -> None:
    print("=" * 72)
    print(f"{INDEX_NAME}（{INDEX_CODE}）新浪历史成分页面只读测试")
    print("不连接数据库；不写入数据库或本地文件")
    print("=" * 72)

    response = requests.get(
        URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
            )
        },
        timeout=30,
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "gb18030"

    frame = find_history_table(response.text)
    print("页面URL：", response.url)
    print("HTTP状态：", response.status_code)
    print("实际解析记录数：", len(frame))

    frame["品种代码"] = (
        frame["品种代码"].astype(str).str.extract(r"(\\d{1,6})", expand=False)
    )
    frame["品种代码"] = frame["品种代码"].str.zfill(6)
    frame["纳入日期"] = pd.to_datetime(
        frame["纳入日期"], errors="coerce"
    )
    frame["剔除日期"] = pd.to_datetime(
        frame["剔除日期"], errors="coerce"
    )

    invalid_code = frame["品种代码"].isna() | (
        ~frame["品种代码"].str.fullmatch(r"\\d{6}", na=False)
    )
    invalid_in_date = frame["纳入日期"].isna()
    invalid_out_date = (
        frame["剔除日期"].isna()
        & frame["剔除日期"].notna()
    )

    print("代码无效行数：", int(invalid_code.sum()))
    print("纳入日期无效行数：", int(invalid_in_date.sum()))
    print("剔除日期为空行数（可能代表当前仍在指数内）：",
          int(frame["剔除日期"].isna().sum()))
    print("剔除日期早于纳入日期行数：", int(
        (
            frame["剔除日期"].notna()
            & frame["纳入日期"].notna()
            & (frame["剔除日期"] < frame["纳入日期"])
        ).sum()
    ))

    valid_dates = frame["纳入日期"].dropna()
    if not valid_dates.empty:
        print("最早纳入日期：", valid_dates.min().date())
        print("最晚纳入日期：", valid_dates.max().date())

    target = frame[
        frame["纳入日期"].ge(pd.Timestamp("2020-01-01"))
        | frame["剔除日期"].ge(pd.Timestamp("2020-01-01"))
        | frame["剔除日期"].isna()
    ].copy()
    print("与2020-01-01及以后区间有关的记录数：", len(target))
    print("2020—2026纳入记录数：", int(
        frame["纳入日期"].between(
            "2020-01-01", "2026-12-31", inclusive="both"
        ).sum()
    ))
    print("2020—2026剔除记录数：", int(
        frame["剔除日期"].between(
            "2020-01-01", "2026-12-31", inclusive="both"
        ).sum()
    ))

    duplicate_rows = frame.duplicated(
        subset=["品种代码", "纳入日期", "剔除日期"], keep=False
    )
    print("完全重复记录涉及行数：", int(duplicate_rows.sum()))
    print("涉及的不同股票代码数：", frame["品种代码"].nunique())

    print("\\n按纳入年份统计：")
    yearly = (
        frame.dropna(subset=["纳入日期"])
        .assign(纳入年份=lambda x: x["纳入日期"].dt.year)
        .groupby("纳入年份")
        .size()
    )
    for year, count in yearly.items():
        if 2020 <= int(year) <= 2026:
            print(f"  {year}: {count}")

    print("\\n前5条记录：")
    print(frame.head(5).to_string(index=False))
    print("\\n后5条记录：")
    print(frame.tail(5).to_string(index=False))

    print("\\n说明：本脚本只评估页面返回和字段可解析性。")
    print("即使记录数充足，也仍需与中证指数官方调整公告抽样核验；")
    print("剔除日期是最后有效日还是生效日，不能由本脚本自行推断。")


if __name__ == "__main__":
    main()
