"""初始化基金轮动 V2.0 数据库表结构与索引。"""

from .dt0_1_db import connect
from src.DT1.DT1_3_quote_audit import initialize_quote_audit_schema
from src.DT2.DT2_2_trading_calendar.calendar import initialize_trading_calendar_schema
from src.DT1.index_weights import initialize_index_weight_schema
from src.DT1.DT1_0.index_quote_audit import initialize_index_quote_schema
from src.DT3.DT3_1_indicators.dt3_1_11_schema import initialize_v32_schema
from .schema_migrations import (
    record_index_quote_quality_schema_migration,
    record_sse_hkex_schema_migration,
)

SCHEMA: str = """
CREATE TABLE IF NOT EXISTS etf_master (
    code TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    status TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS daily_quotes (
    code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    volume REAL,
    amount REAL,
    PRIMARY KEY (code, trade_date)
);

CREATE TABLE IF NOT EXISTS realtime_quotes (
    code TEXT NOT NULL,
    quote_time TEXT NOT NULL,
    latest_price REAL NOT NULL CHECK (latest_price > 0),
    previous_close REAL NOT NULL CHECK (previous_close > 0),
    open_price REAL,
    high_price REAL,
    low_price REAL,
    change_amount REAL,
    change_percent REAL,
    volume_hands REAL,
    amount_yuan REAL,
    iopv REAL,
    published_nav REAL,
    currency TEXT,
    raw_data TEXT,
    fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, quote_time),
    FOREIGN KEY (code) REFERENCES etf_master(code) ON UPDATE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_realtime_quotes_quote_time
    ON realtime_quotes (quote_time);

CREATE TABLE IF NOT EXISTS daily_nav (
    code TEXT NOT NULL,
    nav_date TEXT NOT NULL,
    unit_nav REAL NOT NULL CHECK (unit_nav > 0),
    accum_nav REAL CHECK (accum_nav IS NULL OR accum_nav > 0),
    source TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, nav_date),
    FOREIGN KEY (code) REFERENCES etf_master(code) ON UPDATE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_daily_nav_nav_date
    ON daily_nav (nav_date);

CREATE TABLE IF NOT EXISTS distributions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    ex_date TEXT,
    record_date TEXT,
    cash_per_unit REAL,
    announcement_date TEXT,
    payment_date TEXT,
    source TEXT
);

CREATE INDEX IF NOT EXISTS idx_distributions_dedup
    ON distributions (code, ex_date, record_date, cash_per_unit);

CREATE TABLE IF NOT EXISTS indicators (
    code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    indicator_name TEXT NOT NULL,
    indicator_value REAL,
    PRIMARY KEY (code, trade_date, indicator_name)
);

CREATE TABLE IF NOT EXISTS scores (
    code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    engine TEXT NOT NULL,
    score REAL,
    signal TEXT,
    details_json TEXT,
    PRIMARY KEY (code, trade_date, engine)
);

CREATE TABLE IF NOT EXISTS portfolio_positions (
    code TEXT PRIMARY KEY,
    quantity REAL,
    cost_per_unit REAL,
    status TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


def initialize_db() -> None:
    """初始化全部数据表及索引，重复执行不会破坏已有结构。"""
    conn = connect()
    try:
        conn.executescript(SCHEMA)

        # 兼容已经存在的distributions旧表：只新增字段，不删除或改写历史数据。
        distribution_columns: set[str] = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(distributions)").fetchall()
        }
        if "payment_date" not in distribution_columns:
            conn.execute("ALTER TABLE distributions ADD COLUMN payment_date TEXT")

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_distributions_dedup
            ON distributions (code, ex_date, record_date, cash_per_unit)
        """)
        initialize_quote_audit_schema(conn)
        initialize_trading_calendar_schema(conn)
        initialize_index_weight_schema(conn)
        initialize_index_quote_schema(conn)
        record_index_quote_quality_schema_migration(conn)
        initialize_v32_schema(conn)
        record_sse_hkex_schema_migration(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> None:
    """命令行入口。"""
    initialize_db()
    print("[成功] 基金轮动 V2.0 数据库表及索引已初始化（含ETF及指数行情来源审计表）。")


if __name__ == "__main__":
    main()
