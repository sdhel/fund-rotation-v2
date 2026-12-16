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


def normalize_cell(value: object) -> str:
    """清理HTML单元格文本，兼容换行和空白字符。"""
    if pd.isna(value):
        return ""
    return "".join(str(value).replace("\\xa0", " ").split())


def find_history_table(html: str) -> pd.DataFrame:
    """定位历史成分表；兼容标题行导致的多级/错位表头。"""
    # 新浪页面的表格顶部可能先出现“历史成分”标题行。
    # 默认 header=0 会把标题行误当作列名，因此必须保留所有行自行识别表头。
    tables = pd.read_html(StringIO(html), header=None)
    required = {normalize_cell(column) for column in REQUIRED_COLUMNS}

    for table in tables:
        for row_index in range(len(table)):
            values = [normalize_cell(value) for value in table.iloc[row_index].tolist()]
            positions = {
                name: values.index(name)
                for name in required
                if name in values
            }
            if set(positions) != required:
                continue

            ordered_columns = ["品种代码", "品种名称", "纳入日期", "剔除日期"]
            selected_positions = [positions[name] for name in ordered_columns]
            data = table.iloc[row_index + 1 :, selected_positions].copy()
            data.columns = ordered_columns
            data = data.dropna(how="all")
            # 去掉表尾重复表头、空白行及导航文字行。
            data = data[
                data["品种代码"].map(normalize_cell).ne("")
                & data["纳入日期"].map(normalize_cell).ne("")
            ].copy()
            if not data.empty:
                return data.reset_index(drop=True)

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
        frame["品种代码"].astype(str).str.extract(r"(\d{1,6})", expand=False)
    )
    frame["品种代码"] = frame["品种代码"].str.zfill(6)
    frame["纳入日期"] = pd.to_datetime(
        frame["纳入日期"], errors="coerce"
    )
    frame["剔除日期"] = pd.to_datetime(
        frame["剔除日期"], errors="coerce"
    )

    invalid_code = frame["品种代码"].isna() | (
        ~frame["品种代码"].str.fullmatch(r"\d{6}", na=False)
    )
    invalid_in_date = frame["纳入日期"].isna()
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
            pd.Timestamp("2020-01-01"), pd.Timestamp("2026-12-31"), inclusive="both"
        ).sum()
    ))
    print("2020—2026剔除记录数：", int(
        frame["剔除日期"].between(
            pd.Timestamp("2020-01-01"), pd.Timestamp("2026-12-31"), inclusive="both"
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
