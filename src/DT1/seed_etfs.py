import json
from typing import TypedDict, cast

from src.DT0.dt0_1_db import connect, ROOT

CONFIG_PATH = ROOT / "config" / "etfs.json"


class EtfConfig(TypedDict):
    code: str
    status: str


class Etf(TypedDict):
    code: str
    category: str
    status: str
    exchange: str


def load_etfs() -> list[Etf]:
    """读取并检查ETF配置。"""
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(f"配置文件不存在：{CONFIG_PATH}")

    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        config = cast(dict[str, list[EtfConfig]], json.load(f))

    exchange_path = ROOT / "config" / "etf_exchanges.json"
    if not exchange_path.exists():
        raise FileNotFoundError(f"ETF交易所映射文件不存在：{exchange_path}")
    with exchange_path.open("r", encoding="utf-8") as exchange_file:
        exchanges = cast(dict[str, str], json.load(exchange_file))

    etfs: list[Etf] = []

    for category, items in config.items():
        if category not in ("fixed_income", "technology"):
            raise ValueError(f"未知ETF分类：{category}")

        for item in items:
            code = str(item.get("code", "")).strip()
            status = item.get("status")

            if not code or len(code) != 6 or not code.isdigit():
                raise ValueError(f"ETF代码格式错误：{code}")

            if not status:
                raise ValueError(f"{code} 缺少 status")

            exchange = exchanges.get(code)
            if exchange not in ("SSE", "SZSE"):
                raise ValueError(f"{code} 缺少有效交易所映射")
            etfs.append({
                "code": code,
                "category": category,
                "status": status,
                "exchange": exchange,
            })

    codes = [item["code"] for item in etfs]

    if len(codes) != len(set(codes)):
        raise ValueError("ETF配置中存在重复代码")

    if len(etfs) != 10:
        raise ValueError(f"ETF数量应为10只，当前为{len(etfs)}只")

    return etfs


def main():
    etfs = load_etfs()

    with connect() as conn:
        for etf in etfs:
            _ = conn.execute(
                """
                INSERT INTO etf_master
                    (code, category, status, exchange)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    category = excluded.category,
                    status = excluded.status,
                    exchange = excluded.exchange,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    etf["code"],
                    etf["category"],
                    etf["status"],
                    etf["exchange"],
                ),
            )

    print("=" * 40)
    print("基金轮动 V2.0 - ETF基础资料初始化")
    print("=" * 40)
    print("固定收益ETF：3只")
    print("科技ETF：7只")
    print(f"总计初始化：{len(etfs)}只")
    print("数据库写入成功！")

    for etf in etfs:
        print(f"{etf['code']} | {etf['category']} | {etf['exchange']} | {etf['status']}")


if __name__ == "__main__":
    main()
