"""14:45窗口内最新有效实时快照选择测试。"""

from __future__ import annotations

import unittest

from src.DT3.calculate_intraday_indicators import (
    IntradaySnapshot,
    select_latest_valid_snapshot,
)


class IntradaySnapshotSelectionTests(unittest.TestCase):
    """确保收盘后或过期快照不会遮蔽有效的14:45候选快照。"""

    def make_snapshot(
        self,
        quote_time: str,
        fetched_at: str,
    ) -> IntradaySnapshot:
        return {
            "code": "159742",
            "quote_time": quote_time,
            "latest_price": 0.512,
            "open_price": 0.509,
            "high_price": 0.516,
            "low_price": 0.505,
            "volume_hands": 123456.0,
            "amount_yuan": 9876543.0,
            "fetched_at": fetched_at,
        }

    def test_selects_latest_valid_candidate_not_later_stale_or_after_close_quote(self) -> None:
        valid_1445 = self.make_snapshot(
            "20261211144540",
            "2026-12-11T14:46:10+08:00",
        )
        stale_1446 = self.make_snapshot(
            "20261211144600",
            "2026-12-11T14:50:00+08:00",
        )
        after_close = self.make_snapshot(
            "20261211161430",
            "2026-12-11T16:14:35+08:00",
        )

        selected = select_latest_valid_snapshot(
            [after_close, stale_1446, valid_1445],
            "2026-12-11",
        )

        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["quote_time"], "20261211144540")

    def test_selects_latest_when_multiple_candidates_are_valid(self) -> None:
        earlier = self.make_snapshot(
            "20261211144430",
            "2026-12-11T14:44:40+08:00",
        )
        latest = self.make_snapshot(
            "20261211144550",
            "2026-12-11T14:46:00+08:00",
        )

        selected = select_latest_valid_snapshot(
            [earlier, latest],
            "2026-12-11",
        )

        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["quote_time"], "20261211144550")

    def test_returns_none_when_no_candidate_passes_time_validation(self) -> None:
        after_close = self.make_snapshot(
            "20261211161430",
            "2026-12-11T16:14:35+08:00",
        )

        selected = select_latest_valid_snapshot(
            [after_close],
            "2026-12-11",
        )

        self.assertIsNone(selected)


if __name__ == "__main__":
    unittest.main()
