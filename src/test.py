"""验证10只ETF历史正式净值接口，不写入数据库。"""

import time

import akshare as ak
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from .acquisition import DEFAULT_SLEEP_SECONDS, is_rate_limit_error, validate_date_range

ETF_CODES: list[str] = [
    "159201",
    "159547",
    "510720",
    "159530",
    "159742",
    "515880",
    "516080",
    "516630",
    "561910",
    "588170",
]

START_DATE: str = "20261117"
END_DATE: str = "20261120"
SLEEP_SECONDS: float = DEFAULT_SLEEP_SECONDS

REQUIRED_COLUMNS: list[str] = [
    "净值日期",
    "单位净值",
    "累计净值",
    "日增长率",
]


def main() -> None:
    """验证全部ETF历史净值数据。"""

    start_date, end_date = validate_date_range(START_DATE, END_DATE)
    success: int = 0
    failed: int = 0

    print("=" * 65)
    print(f"AKShare版本：{ak.__version__}")
    print("基金轮动 V2.0 - ETF历史净值接口验证")
    print(f"验证日期：{start_date} 至 {end_date}")
    print("=" * 65)

    for index, code in enumerate(ETF_CODES):
        if index > 0:
            time.sleep(SLEEP_SECONDS)

        try:
            df: pd.DataFrame = ak.fund_exchange_nav_hist_em(
                fund=code,
                start_date=start_date,
                end_date=end_date,
            )

            if df.empty:
                print(f"\n[失败] {code} | 没有返回历史净值")
                failed += 1
                continue

            missing_columns: list[str] = [column for column in REQUIRED_COLUMNS if column not in df.columns]

            if missing_columns:
                print(f"\n[失败] {code} | 缺少字段：{missing_columns}")
                print(f"实际字段：{list(df.columns)}")
                failed += 1
                continue

            nav_df: pd.DataFrame = df.loc[:, REQUIRED_COLUMNS].copy()

            nav_df["单位净值"] = pd.to_numeric(
                nav_df["单位净值"],
                errors="coerce",
            )
            nav_df["累计净值"] = pd.to_numeric(
                nav_df["累计净值"],
                errors="coerce",
            )

            invalid_rows: pd.Series = (nav_df["净值日期"].isna() | nav_df["单位净值"].isna() | nav_df["累计净值"].isna() | (nav_df["单位净值"] <= 0) | (nav_df["累计净值"] <= 0))

            if invalid_rows.any():
                print(f"\n[失败] {code} | 存在无效净值记录")
                print(nav_df.loc[invalid_rows].to_string(index=False))
                failed += 1
                continue

            print(f"\n[成功] {code}")
            print(nav_df.to_string(index=False))

            success += 1

        except Exception as exc:
            print(f"\n[失败] {code} | "
                  f"{type(exc).__name__}: {exc}")
            failed += 1
            if is_rate_limit_error(exc):
                print("[限流] 历史净值接口触发限流，停止后续验证请求。")
                print("[限流] 请等待5~10分钟后再重试。")
                break

    print("\n" + "=" * 65)
    print(f"成功：{success}只")
    print(f"失败：{failed}只")
    print("[提示] 本次只查询历史净值，没有写入SQLite。")
    print("=" * 65)


if __name__ == "__main__":
    main()
