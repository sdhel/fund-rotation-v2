"""Finite numeric equality checks shared by provenance gates."""
from __future__ import annotations

import math
import unittest

from src.DT1.quote_backfill import _same_number as backfill_same_number
from src.DT3.DT3_1_indicators.dt3_1_12_verified_runner import _same_number as etf_same_number
from src.DT3.DT3_2_index_indicators import _same_number as index_same_number


class ProvenanceNumericComparisonTests(unittest.TestCase):
    def test_all_provenance_comparators_accept_equal_finite_numbers(self) -> None:
        for compare in (backfill_same_number, etf_same_number, index_same_number):
            with self.subTest(compare=compare.__module__):
                self.assertTrue(compare(1, 1.0))
                self.assertTrue(compare("2.5", 2.5))
                self.assertTrue(compare(None, None))

    def test_all_provenance_comparators_reject_non_finite_numbers(self) -> None:
        for compare in (backfill_same_number, etf_same_number, index_same_number):
            with self.subTest(compare=compare.__module__):
                self.assertFalse(compare(math.inf, math.inf))
                self.assertFalse(compare(-math.inf, -math.inf))
                self.assertFalse(compare(math.nan, math.nan))

    def test_all_provenance_comparators_reject_booleans_and_malformed_values(self) -> None:
        for compare in (backfill_same_number, etf_same_number, index_same_number):
            with self.subTest(compare=compare.__module__):
                self.assertFalse(compare(True, 1))
                self.assertFalse(compare("bad", 1))


if __name__ == "__main__":
    unittest.main()
