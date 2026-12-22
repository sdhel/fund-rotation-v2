from __future__ import annotations

import unittest
from datetime import date

from src.DT3.DT3_1_indicators.dt3_1_1_core import (
    DividendEvent,
    OHLCBar,
    ShareChangeEvent,
    dividend_adjusted_prices,
)


class AdjustmentCoreSafetyTests(unittest.TestCase):
    def test_same_day_dividend_and_share_change_are_blocked(self) -> None:
        bars = [
            OHLCBar(date(2026, 6, 1), 1.0, 1.1, 0.9, 1.0, 100.0, 100.0),
            OHLCBar(date(2026, 6, 2), 1.0, 1.1, 0.9, 1.0, 100.0, 100.0),
        ]
        dividends = [
            DividendEvent(date(2026, 6, 2), 0.01, date(2026, 5, 1), True, "pre-event-share-basis")
        ]
        share_changes = [
            ShareChangeEvent(date(2026, 6, 2), 2.0, date(2026, 5, 1), True)
        ]
        with self.assertRaisesRegex(ValueError, "same-day cash dividend/share change"):
            dividend_adjusted_prices(
                bars, dividends, share_changes, date(2026, 12, 22)
            )


if __name__ == "__main__":
    unittest.main()
