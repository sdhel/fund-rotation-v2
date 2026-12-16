"""Read-only cross-source check: Sina HK batch spot vs Tencent per-stock daily bars.

Checks five HSTECH constituents for the latest common trading date.
No database access, no writes, and only five short daily-history requests.
"""
from __future__ import annotations

from typing import Any

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]


SAMPLE_CODES = ["00700", "01810", "09988", "03690", "00981"]
START_DATE = "20261215"
END_DATE = "20261216"
PRICE_TOLERANCE = 0.02       # HKD
PCT_TOLERANCE = 0.15         # percentage points


def _number(value: Any) -> float | None:
    parsed = pd.to_numeric(value, errors="coerce")
    return None if pd.isna(parsed) else float(parsed)


def _check_one(sina: pd.DataFrame, code: str) -> dict[str, Any]:
    rows = sina.loc[sina["代码"].astype(str).str.strip().str.zfill(5) == code]
    if rows.empty:
        return {"code": code, "status": "SINA_MISSING"}

    spot = rows.iloc[-1]
    sina_price = _number(spot.get("最新价"))
    sina_pct = _number(spot.get("涨跌幅"))
    sina_time = str(spot.get("日期时间", ""))

    symbol = f"hk{code}"
    history = ak.index_zh_daily_tx(
        symbol=symbol,
        start_date=START_DATE,
        end_date=END_DATE,
    )
    if history is None or history.empty:
        return {
            "code": code, "status": "TENCENT_EMPTY",
            "sina_time": sina_time, "sina_price": sina_price, "sina_pct": sina_pct,
        }

    history = history.copy()
    history["date"] = pd.to_datetime(history["date"], errors="coerce")
    history["close"] = pd.to_numeric(history["close"], errors="coerce")
    history = history.dropna(subset=["date", "close"]).sort_values("date")
    if len(history) < 2:
        return {
            "code": code, "status": "TENCENT_NEED_TWO_DAYS",
            "tencent_dates": history["date"].dt.strftime("%Y-%m-%d").tolist(),
            "sina_time": sina_time, "sina_price": sina_price, "sina_pct": sina_pct,
        }

    latest = history.iloc[-1]
    previous = history.iloc[-2]
    tx_date = latest["date"].strftime("%Y-%m-%d")
    tx_price = float(latest["close"])
    prev_close = float(previous["close"])
    tx_pct = (tx_price / prev_close - 1.0) * 100.0

    price_diff = None if sina_price is None else sina_price - tx_price
    pct_diff = None if sina_pct is None else sina_pct - tx_pct
    same_date = pd.to_datetime(sina_time, errors="coerce")
    same_date_ok = not pd.isna(same_date) and same_date.strftime("%Y-%m-%d") == tx_date
    price_ok = price_diff is not None and abs(price_diff) <= PRICE_TOLERANCE
    pct_ok = pct_diff is not None and abs(pct_diff) <= PCT_TOLERANCE

    return {
        "code": code,
        "status": "PASS" if same_date_ok and price_ok and pct_ok else "REVIEW",
        "sina_time": sina_time,
        "tencent_date": tx_date,
        "sina_price": sina_price,
        "tencent_close": tx_price,
        "price_diff": None if price_diff is None else round(price_diff, 5),
        "sina_pct": sina_pct,
        "tencent_pct_calc": round(tx_pct, 5),
        "pct_diff": None if pct_diff is None else round(pct_diff, 5),
        "same_date": same_date_ok,
        "price_ok": price_ok,
        "pct_ok": pct_ok,
    }


def main() -> None:
    print("新浪港股批量行情 vs 腾讯个股日线交叉验证")
    print("AKShare版本：", getattr(ak, "__version__", "未知"))
    print("样本代码：", SAMPLE_CODES)
    print("腾讯请求区间：", START_DATE, "-", END_DATE)
    print("数据库：不连接；写入：无；只请求5只股票")
    print("=" * 76)

    sina = ak.stock_hk_spot_sina()
    required = {"代码", "日期时间", "最新价", "涨跌幅"}
    missing_columns = required - set(sina.columns)
    if missing_columns:
        raise ValueError(f"新浪行情缺少必要字段：{sorted(missing_columns)}")

    results: list[dict[str, Any]] = []
    for code in SAMPLE_CODES:
        try:
            result = _check_one(sina, code)
        except Exception as exc:
            result = {"code": code, "status": f"ERROR:{type(exc).__name__}:{exc}"}
        results.append(result)
        print(result)

    passed = sum(item.get("status") == "PASS" for item in results)
    print("-" * 76)
    print(f"PASS：{passed}/{len(SAMPLE_CODES)}")
    print("判定容差：价格差 <=", PRICE_TOLERANCE, "HKD；涨跌幅差 <=", PCT_TOLERANCE, "个百分点")
    print("说明：涨跌幅按腾讯最近两个交易日收盘价计算；未把缺失或停牌当作平盘。")
    print("交叉验证结束。")


if __name__ == "__main__":
    main()
