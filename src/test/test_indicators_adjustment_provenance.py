from __future__ import annotations

import hashlib
import sqlite3
import unittest

from src.DT3.DT3_1_indicators.adjustment_provenance import (
    has_complete_adjustment_coverage,
    initialize_adjustment_provenance_schema,
    save_adjustment_coverage,
    save_event_source_snapshot,
)


class AdjustmentProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        initialize_adjustment_provenance_schema(self.conn)

    def tearDown(self) -> None:
        self.conn.close()

    @staticmethod
    def digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def test_source_snapshot_requires_matching_raw_payload_hash(self) -> None:
        with self.assertRaisesRegex(ValueError, "does not match"):
            save_event_source_snapshot(
                self.conn, source_snapshot_id="snap-1", code="510720",
                event_type="CASH_DIVIDEND", event_id="event-1",
                source_id="fund-manager", source_document_id="notice-1",
                raw_payload='{"cash":0.01}', source_sha256="0" * 64,
                captured_at="2026-12-22T10:00:00+08:00",
            )
        count = self.conn.execute(
            "SELECT COUNT(*) FROM indicator_adjustment_event_sources"
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_source_snapshot_is_append_only(self) -> None:
        payload = '{"cash":0.01}'
        save_event_source_snapshot(
            self.conn, source_snapshot_id="snap-1", code="510720",
            event_type="CASH_DIVIDEND", event_id="event-1",
            source_id="fund-manager", source_document_id="notice-1",
            raw_payload=payload, source_sha256=self.digest(payload),
            captured_at="2026-12-22T10:00:00+08:00",
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.conn.execute(
                "UPDATE indicator_adjustment_event_sources SET raw_payload='{}' "
                "WHERE source_snapshot_id='snap-1'"
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "append-only"):
            self.conn.execute(
                "DELETE FROM indicator_adjustment_event_sources WHERE source_snapshot_id='snap-1'"
            )

    def test_complete_coverage_requires_provider_capability_and_hashed_evidence(self) -> None:
        evidence = '{"provider":"fund-manager","query":"full-history"}'
        with self.assertRaisesRegex(ValueError, "provider capability"):
            save_adjustment_coverage(
                self.conn, coverage_id="coverage-bad", code="510720",
                event_type="CASH_DIVIDEND", source_id="fund-manager",
                covered_start="2020-01-01", covered_end="2026-12-22",
                status="COMPLETE", source_supports_complete_history=False,
                evidence_json=evidence, evidence_sha256=self.digest(evidence),
                queried_at="2026-12-22T10:00:00+08:00",
            )
        save_adjustment_coverage(
            self.conn, coverage_id="coverage-1", code="510720",
            event_type="CASH_DIVIDEND", source_id="fund-manager",
            covered_start="2020-01-01", covered_end="2026-12-22",
            status="COMPLETE", source_supports_complete_history=True,
            evidence_json=evidence, evidence_sha256=self.digest(evidence),
            queried_at="2026-12-22T10:00:00+08:00",
        )
        self.assertTrue(has_complete_adjustment_coverage(
            self.conn, code="510720", event_type="CASH_DIVIDEND",
            source_id="fund-manager", required_start="2021-01-01",
            required_end="2026-01-01",
        ))
        self.assertFalse(has_complete_adjustment_coverage(
            self.conn, code="510720", event_type="CASH_DIVIDEND",
            source_id="fund-manager", required_start="2019-01-01",
            required_end="2026-12-22",
        ))

    def test_zero_event_rows_do_not_create_complete_coverage(self) -> None:
        self.assertFalse(has_complete_adjustment_coverage(
            self.conn, code="510720", event_type="CASH_DIVIDEND",
            source_id="fund-manager", required_start="2020-01-01",
            required_end="2026-12-22",
        ))

    def test_coverage_evidence_hash_and_date_range_are_checked(self) -> None:
        with self.assertRaisesRegex(ValueError, "does not match"):
            save_adjustment_coverage(
                self.conn, coverage_id="coverage-hash", code="510720",
                event_type="SHARE_CHANGE", source_id="fund-manager",
                covered_start="2020-01-01", covered_end="2026-12-22",
                status="PARTIAL", source_supports_complete_history=False,
                evidence_json='{"partial":true}', evidence_sha256="f" * 64,
                queried_at="2026-12-22T10:00:00+08:00",
            )
        with self.assertRaisesRegex(ValueError, "ISO"):
            save_adjustment_coverage(
                self.conn, coverage_id="coverage-date", code="510720",
                event_type="SHARE_CHANGE", source_id="fund-manager",
                covered_start="2020-1-1", covered_end="2026-12-22",
                status="PARTIAL", source_supports_complete_history=False,
                evidence_json='{"partial":true}',
                evidence_sha256=self.digest('{"partial":true}'),
                queried_at="2026-12-22T10:00:00+08:00",
            )


if __name__ == "__main__":
    unittest.main()
