"""最新可得价格模拟14:45快照构造测试。"""

from __future__ import annotations

import unittest

from src.DT3.calculate_intraday_indicators import validate_snapshot
from src.DT1.fetch_realtime_quotes import RealtimeQuote
from src.DT3.simulate_intraday_prices import build_snapshot_from_latest_quote


class SimulatedCurrentPriceTests(unittest.TestCase):
    """验证当前行情转换为模拟14:45快照时的时间和OHLC字段。"""

    def setUp(self) -> None:
        self.quote: RealtimeQuote = {
            "code": "159742",
            "name": "恒生科技ETF",
            "quote_time": "20261211150000",
            "latest_price": 0.512,
            "previous_close": 0.508,
            "open_price": 0.509,
            "high_price": 0.516,
            "low_price": 0.505,
            "change_amount": 0.004,
            "change_percent": 0.7874,
            "volume_hands": 123456.0,
            "amount_yuan": 9876543.0,
            "iopv": 0.511,
            "published_nav": 0.510,
            "currency": "CNY",
            "raw_data": "test",
        }

    def test_latest_quote_becomes_explicit_simulated_1445_snapshot(self) -> None:
        trade_date, snapshot = build_snapshot_from_latest_quote(self.quote)

        self.assertEqual(trade_date, "2026-12-11")
        self.assertEqual(snapshot["quote_time"], "20261211144500")
        self.assertEqual(snapshot["fetched_at"], "2026-12-11T14:45:00+08:00")
        self.assertEqual(snapshot["latest_price"], 0.512)
        self.assertEqual(snapshot["open_price"], 0.509)
        self.assertEqual(snapshot["high_price"], 0.516)
        self.assertEqual(snapshot["low_price"], 0.505)
        validate_snapshot(snapshot, trade_date)

    def test_invalid_source_timestamp_is_rejected(self) -> None:
        invalid_quote = dict(self.quote)
        invalid_quote["quote_time"] = "not-a-timestamp"
        with self.assertRaises(ValueError):
            build_snapshot_from_latest_quote(invalid_quote)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
