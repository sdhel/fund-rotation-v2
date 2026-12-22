"""Fetch Tencent historical daily OHLC for the configured market indices."""
from __future__ import annotations

import argparse
import json
import math
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast

import akshare as ak  # pyright: ignore[reportMissingTypeStubs]
import pandas as pd  # pyright: ignore[reportMissingTypeStubs]

from src.DT0.dt0_1_db import ROOT, connect
from src.DT1.acquisition import is_rate_limit_error
from src.DT1.DT1_0.index_quote_audit import (
    IndexQuoteRecord, IndexQuoteRejection, initialize_index_quote_schema,
    save_index_quote_batch, upsert_index_master,
)

CONFIG_PATH = ROOT / "config" / "indices.json"


def load_indices_config() -> list[dict[str, Any]]:
    if not CONFIG_PATH.is_file():
        raise FileNotFoundError(f"指数配置文件不存在：{CONFIG_PATH}")
    payload: object = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("indices"), list):
        raise ValueError("indices.json必须包含indices数组")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    required = {"index_code", "name", "market", "source_symbol", "start_date", "enabled"}
    for item in payload["indices"]:
        if not isinstance(item, dict) or not required.issubset(item):
            raise ValueError("指数配置项字段不完整")
        code = item["index_code"]
        if not isinstance(code, str) or not code or code in seen:
            raise ValueError(f"指数代码为空或重复：{code!r}")
        seen.add(code)
        if item["market"] not in ("CN", "HK"):
            raise ValueError(f"不支持的指数市场：{item['market']!r}")
        start = str(item["start_date"])
        if len(start) != 8 or not start.isascii() or not start.isdigit():
            raise ValueError(f"指数起始日期必须为YYYYMMDD：{code}")
        if not isinstance(item["source_symbol"], str) or not item["source_symbol"]:
            raise ValueError(f"腾讯代码缺失：{code}")
        if type(item["enabled"]) is not bool:
            raise ValueError(f"enabled必须是布尔值：{code}")
        result.append(item)
    return result


def _json_value(value: object) -> object:
    if value is None:
        return None
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "isoformat"):
        return cast(object, value.isoformat())  # type: ignore[union-attr]
    if hasattr(value, "item"):
        return cast(object, value.item())  # type: ignore[union-attr]
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _to_price(value: object) -> float | None:
    if value is None or bool(pd.isna(value)):
        return None
    try:
        number = float(cast(str | int | float, value))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse_tencent_index_frame(
    index_code: str, frame: pd.DataFrame, start_date: str, end_date: str,
) -> tuple[list[IndexQuoteRecord], list[IndexQuoteRejection]]:
    required = ("date", "open", "high", "low", "close")
    missing = [name for name in required if name not in frame.columns]
    if missing and not frame.empty:
        raise ValueError(f"腾讯指数行情缺少字段：{missing}")
    start = pd.to_datetime(start_date, format="%Y%m%d")
    end = pd.to_datetime(end_date, format="%Y%m%d")
    records: list[IndexQuoteRecord] = []
    rejections: list[IndexQuoteRejection] = []
    seen: set[str] = set()
    for row_index, (_, row) in enumerate(frame.iterrows()):
        raw = {str(k): _json_value(v) for k,v in row.to_dict().items()}
        row_json = json.dumps(raw, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":"), allow_nan=False)
        parsed_date = pd.to_datetime(str(row["date"]), errors="coerce")
        if pd.isna(parsed_date):
            rejections.append(IndexQuoteRejection(row_index,row_json,"UNPARSEABLE_TRADE_DATE"))
            continue
        if parsed_date < start or parsed_date > end:
            rejections.append(IndexQuoteRejection(row_index,row_json,"OUTSIDE_REQUESTED_DATE_RANGE"))
            continue
        trade_date = parsed_date.strftime("%Y-%m-%d")
        if trade_date in seen:
            rejections.append(IndexQuoteRejection(row_index,row_json,"DUPLICATE_TRADE_DATE"))
            continue
        seen.add(trade_date)
        prices = {name: _to_price(row[name]) for name in ("open","high","low","close")}
        missing_prices = [name for name,value in prices.items() if value is None]
        if missing_prices:
            rejections.append(IndexQuoteRejection(
                row_index,row_json,"MISSING_OR_NON_NUMERIC_OHLC:"+",".join(missing_prices)))
            continue
        records.append(IndexQuoteRecord(
            index_code,trade_date,cast(float,prices["open"]),cast(float,prices["high"]),
            cast(float,prices["low"]),cast(float,prices["close"]),row_json,
        ))
    records.sort(key=lambda x:x.trade_date)
    return records,rejections


def fetch_index_frame(source_symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    """Call the verified Tencent/AKShare index daily-history interface."""
    return ak.index_zh_daily_tx(
        symbol=source_symbol, start_date=start_date, end_date=end_date,
    )


def run_collection(
    *, start_date: str = "20200101", end_date: str | None = None,
    selected_code: str | None = None, sleep_seconds: float = 2.0,
) -> dict[str, int]:
    if end_date is None:
        end_date = date.today().strftime("%Y%m%d")
    for value in (start_date,end_date):
        if len(value)!=8 or not value.isascii() or not value.isdigit():
            raise ValueError("日期必须为YYYYMMDD")
    if start_date>end_date:
        raise ValueError("开始日期不能晚于结束日期")
    if not math.isfinite(sleep_seconds) or sleep_seconds<0:
        raise ValueError("sleep_seconds必须是有限且非负数")
    indices=[x for x in load_indices_config() if x["enabled"]]
    if selected_code:
        indices=[x for x in indices if x["index_code"]==selected_code]
        if not indices:
            raise ValueError(f"未找到启用的指数代码：{selected_code}")
    totals={"success":0,"empty":0,"failed":0,"saved":0,"rejected":0}
    conn=connect()
    try:
        initialize_index_quote_schema(conn)
        for item in indices:
            upsert_index_master(
                conn,index_code=item["index_code"],index_name=item["name"],
                market=item["market"],source_symbol=item["source_symbol"],
                configured_start_date=item["start_date"],enabled=item["enabled"],
            )
        conn.commit()
    finally:
        conn.close()

    stop_after_rate_limit = False
    for position,item in enumerate(indices):
        code=cast(str,item["index_code"])
        symbol=cast(str,item["source_symbol"])
        requested_start=max(start_date,cast(str,item["start_date"]))
        if position:
            time.sleep(sleep_seconds)
        print(f"[采集] {item['name']} {code} | 腾讯代码 {symbol} | {requested_start}-{end_date}")
        try:
            frame=fetch_index_frame(symbol,requested_start,end_date)
            records,rejections=parse_tencent_index_frame(code,frame,requested_start,end_date)
            status="PARTIAL" if rejections else ("SUCCESS" if records else "EMPTY")
            save_conn=connect()
            try:
                batch_id,count=save_index_quote_batch(
                    save_conn,index_code=code,source_symbol=symbol,
                    requested_start=requested_start,requested_end=end_date,
                    records=records,rejections=rejections,raw_row_count=len(frame),
                    ingestion_status=status,
                    note="Tencent index OHLC captured; quote quality is checked independently of exchange calendars.",
                )
            finally:
                save_conn.close()
            totals["saved"]+=count
            totals["rejected"]+=len(rejections)
            totals["success" if status=="SUCCESS" else "empty" if status=="EMPTY" else "failed"]+=1
            print(f"[完成] {code} 状态={status} 原始={len(frame)} 保存={count} 拒绝={len(rejections)} 批次={batch_id}")
        except Exception as exc:
            totals["failed"]+=1
            save_conn=connect()
            try:
                batch_id,_=save_index_quote_batch(
                    save_conn,index_code=code,source_symbol=symbol,
                    requested_start=requested_start,requested_end=end_date,
                    records=[],raw_row_count=0,ingestion_status="FAILED",
                    note="Tencent index request or parsing failed; no quote rows persisted.",
                    error_type=type(exc).__name__,error_message=str(exc),
                )
                print(f"[失败审计] {code} 批次={batch_id}")
            finally:
                save_conn.close()
            print(f"[失败] {code} {type(exc).__name__}: {exc}")
            if is_rate_limit_error(exc):
                print("[停止] 检测到腾讯行情源限流，本轮停止后续指数请求，不自动重试。")
                stop_after_rate_limit = True
        if stop_after_rate_limit:
            break
    return totals


def main() -> None:
    parser=argparse.ArgumentParser(description="腾讯指数历史日线行情采集")
    parser.add_argument("--start",default="20200101",help="开始日期YYYYMMDD，默认20200101")
    parser.add_argument("--end",default=datetime.now().strftime("%Y%m%d"),help="结束日期YYYYMMDD")
    parser.add_argument("--code",help="只采集一个指数，例如000300或HSTECH")
    parser.add_argument("--sleep",type=float,default=2.0,help="指数请求间隔秒数")
    args=parser.parse_args()
    totals=run_collection(start_date=args.start,end_date=args.end,
                          selected_code=args.code,sleep_seconds=args.sleep)
    print("="*68)
    print("指数行情采集汇总：",totals)
    print("数据表：index_master / daily_index_quotes")
    print("注意：有效行情按OHLC质量及来源审计结果判定；交易日历仅作独立参考，不是行情入库或指标计算的前置条件。")


if __name__=="__main__":
    main()
