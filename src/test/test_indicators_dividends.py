from __future__ import annotations

import unittest
from datetime import date

from src.DT3.DT3_1_indicators.dt3_1_1_core import DividendEvent, ShareChangeEvent
from src.DT3.DT3_1_indicators.dt3_1_9_dividends import (
    annual_dividend_totals_current_share_basis, dividend_continuity_verified,
    dividend_cv_from_verified_events,
)


class VerifiedDividendStatisticsTests(unittest.TestCase):
    def test_annual_totals_apply_later_share_changes(self) -> None:
        events = [
            DividendEvent(date(2023, 6, 1), .02, date(2023, 5, 1), True, "old"),
            DividendEvent(date(2024, 6, 1), .03, date(2024, 5, 1), True, "old"),
            DividendEvent(date(2025, 6, 1), .04, date(2025, 5, 1), True, "old"),
        ]
        changes = [ShareChangeEvent(date(2025, 12, 1), 2.0, date(2025, 11, 1), True)]
        annual = annual_dividend_totals_current_share_basis(
            events, changes, date(2026, 12, 15), {2023, 2024, 2025},
            dividend_history_complete=True, share_change_history_complete=True,
        )
        self.assertEqual(annual.status, "VALID")
        self.assertEqual(annual.totals, (.01, .015, .02))
        cv = dividend_cv_from_verified_events(
            events, changes, date(2026, 12, 15), {2023, 2024, 2025},
            dividend_history_complete=True, share_change_history_complete=True,
        )
        self.assertEqual(cv.status, "VALID")

    def test_continuity_blocks_incomplete_annual_coverage(self) -> None:
        result = dividend_continuity_verified(
            [], {2024, 2025}, date(2026, 12, 15), dividend_history_complete=True,
        )
        self.assertEqual(result.status, "BLOCKED")


if __name__ == "__main__":
    unittest.main()
