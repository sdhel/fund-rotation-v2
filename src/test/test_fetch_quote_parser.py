"""Tests for preserving dated ETF observations with invalid market fields."""
from __future__ import annotations

import unittest

import pandas as pd

from src.DT1.DT1_1_fetch_quotes import parse_tencent_frame


class ETFQuoteParserTests(unittest.TestCase):
    def test_missing_ohlc_value_is_retained_as_invalid_candidate(self) -> None:
        frame = pd.DataFrame([{
            "日期": "2026-12-18",
            "开盘": 1.01,
            "最高": None,
            "最低": 1.00,
            "收盘": 1.02,
            "成交量": 1000,
            "成交额": 1020,
        }])
        parsed = parse_tencent_frame("510720", frame, "20261218", "20261218")
        self.assertEqual(len(parsed.records), 1)
        self.assertEqual(parsed.rejections, [])
        self.assertIsNone(parsed.records[0][3])
        self.assertEqual(parsed.records[0][1], "2026-12-18")

    def test_non_numeric_ohlc_value_is_retained_as_none(self) -> None:
        frame = pd.DataFrame([{
            "日期": "2026-12-18",
            "开盘": 1.01,
            "最高": 1.03,
            "最低": 1.00,
            "收盘": "not-a-price",
            "成交量": 1000,
            "成交额": 1020,
        }])
        parsed = parse_tencent_frame("510720", frame, "20261218", "20261218")
        self.assertEqual(len(parsed.records), 1)
        self.assertEqual(parsed.rejections, [])
        self.assertIsNone(parsed.records[0][5])

    def test_duplicate_date_keeps_first_row_and_rejects_duplicate(self) -> None:
        frame = pd.DataFrame([
            {"日期": "2026-12-18", "开盘": 1.01, "最高": 1.03, "最低": 1.00,
             "收盘": 1.02, "成交量": 1000, "成交额": 1020},
            {"日期": "2026-12-18", "开盘": 1.01, "最高": 1.04, "最低": 1.00,
             "收盘": 1.03, "成交量": 1200, "成交额": 1236},
        ])
        parsed = parse_tencent_frame("510720", frame, "20261218", "20261218")
        self.assertEqual(len(parsed.records), 1)
        self.assertEqual(len(parsed.rejections), 1)
        self.assertEqual(parsed.rejections[0].rejection_reason, "DUPLICATE_TRADE_DATE")

    def test_missing_entire_ohlcv_column_does_not_drop_dated_row(self) -> None:
        frame = pd.DataFrame([{
            "日期": "2026-12-18",
            "开盘": 1.01,
            "最高": 1.03,
            "最低": 1.00,
            "收盘": 1.02,
        }])
        parsed = parse_tencent_frame("510720", frame, "20261218", "20261218")
        self.assertEqual(len(parsed.records), 1)
        self.assertEqual(parsed.rejections, [])
        self.assertIsNone(parsed.records[0][6])
        self.assertIsNone(parsed.records[0][7])


if __name__ == "__main__":
    unittest.main()
