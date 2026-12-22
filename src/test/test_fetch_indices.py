from __future__ import annotations

import unittest
from unittest.mock import patch

import pandas as pd

from src.DT1.DT1_10_fetch_indices import parse_tencent_index_frame


class TencentIndexFrameTests(unittest.TestCase):
    def test_parses_probe_schema_and_sorts_by_date(self) -> None:
        frame=pd.DataFrame([
            {"date":"2020-01-03","open":11,"close":12,"high":13,"low":10,
             "volume":100,"turnover":20,"amount":300},
            {"date":"2020-01-02","open":10,"close":11,"high":12,"low":9,
             "volume":90,"turnover":18,"amount":250},
        ])
        records,rejections=parse_tencent_index_frame("000300",frame,"20200101","20200131")
        self.assertEqual([x.trade_date for x in records],["2020-01-02","2020-01-03"])
        self.assertEqual(rejections,[])
        self.assertEqual(records[0].close,11.0)

    def test_hstech_earliest_returned_date_is_not_filled(self) -> None:
        frame=pd.DataFrame([{"date":"2020-07-27","open":1,"close":1.1,"high":1.2,"low":0.9}])
        records,rejections=parse_tencent_index_frame("HSTECH",frame,"20200101","20201231")
        self.assertEqual([x.trade_date for x in records],["2020-07-27"])
        self.assertEqual(rejections,[])

    def test_missing_or_nonnumeric_ohlc_keeps_dated_invalid_observation(self) -> None:
        frame = pd.DataFrame([{
            "date": "2026-12-16", "open": 10, "high": None,
            "low": 9, "close": "not-a-number",
        }])
        records, rejections = parse_tencent_index_frame("000300", frame, "20261201", "20261231")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].trade_date, "2026-12-16")
        self.assertEqual(records[0].high, None)
        self.assertEqual(records[0].close, None)
        self.assertEqual(rejections, [])

    def test_rejects_out_of_range_and_duplicate_dates(self) -> None:
        frame=pd.DataFrame([
            {"date":"2019-12-31","open":10,"close":10,"high":11,"low":9},
            {"date":"2020-01-02","open":10,"close":10,"high":11,"low":9},
            {"date":"2020-01-02","open":10,"close":10,"high":11,"low":9},
        ])
        records,rejections=parse_tencent_index_frame("000300",frame,"20200101","20200131")
        self.assertEqual(len(records),1)
        self.assertEqual([x.rejection_reason for x in rejections],
                         ["OUTSIDE_REQUESTED_DATE_RANGE","DUPLICATE_TRADE_DATE"])


if __name__=="__main__":
    unittest.main()
