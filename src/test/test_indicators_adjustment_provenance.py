from __future__ import annotations

import hashlib
import sqlite3
import unittest

from src.DT1.DT1_3_quote_audit import QuoteIngestionRecord, initialize_quote_audit_schema, save_quote_ingestion_batch

from src.DT3.DT3_1_indicators.dt3_1_6_adjustment_provenance import (
    has_complete_adjustment_coverage,
    initialize_adjustment_provenance_schema,
    save_adjustment_coverage,
    save_event_source_snapshot,
    save_verified_adjustment_event,
    find_adjustment_event_conflicts,
    verify_adjustment_calculation,
    verify_previous_close_reference,
    load_verified_adjustment_events,
)


class AdjustmentProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            """CREATE TABLE daily_quotes (
                code TEXT NOT NULL, trade_date TEXT NOT NULL,
                open REAL, high REAL, low REAL, close REAL,
                volume REAL, amount REAL,
                PRIMARY KEY (code, trade_date)
            )"""
        )
        initialize_quote_audit_schema(self.conn)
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



    def save_previous_close_quote(self, trade_date: str = "2026-05-29") -> str:
        self.conn.commit()
        record = QuoteIngestionRecord(
            "510720", trade_date, 1.0, 1.01, 0.99, 1.0, 1000.0, 1000.0
        )
        compact_date = trade_date.replace("-", "")
        batch_id, _ = save_quote_ingestion_batch(
            self.conn, [record], compact_date, compact_date
        )
        return str(self.conn.execute(
            "SELECT source_record_ref FROM quote_ingestion_records WHERE batch_id=?",
            (batch_id,),
        ).fetchone()[0])

    def save_snapshot(self, snapshot_id: str, event_type: str, event_id: str, payload: str) -> None:
        save_event_source_snapshot(
            self.conn, source_snapshot_id=snapshot_id, code="510720",
            event_type=event_type, event_id=event_id, source_id="fund-manager",
            source_document_id="notice-" + snapshot_id, raw_payload=payload,
            source_sha256=self.digest(payload),
            captured_at="2026-12-22T10:00:00+08:00",
        )

    def test_cash_dividend_factor_is_computed_from_linked_source(self) -> None:
        self.save_snapshot("cash-snap", "CASH_DIVIDEND", "cash-1", '{"cash":0.01,"ex_date":"2026-06-01","announcement_date":"2026-05-20","basis":"per_current_unit"}')
        factor = save_verified_adjustment_event(
            self.conn, verified_event_id="verified-cash-1", code="510720",
            event_type="CASH_DIVIDEND", event_id="cash-1",
            source_snapshot_id="cash-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=0.01,
            share_basis="per_current_unit", share_basis_field="basis",
            previous_close=1.0, previous_close_ref=self.save_previous_close_quote(),
            raw_value_field="cash", event_date_field="ex_date",
            announcement_date_field="announcement_date",
            created_at="2026-12-22T10:01:00+08:00",
        )
        self.assertAlmostEqual(factor, 0.99)
        stored = self.conn.execute(
            "SELECT calculation_method, adjustment_factor FROM indicator_adjustment_verified_events"
        ).fetchone()
        self.assertEqual(stored[0], "CASH_DIVIDEND_PREVIOUS_CLOSE_V1")
        self.assertAlmostEqual(stored[1], 0.99)

    def test_share_change_factor_uses_core_k_convention(self) -> None:
        self.save_snapshot("share-snap", "SHARE_CHANGE", "share-1", '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        factor = save_verified_adjustment_event(
            self.conn, verified_event_id="verified-share-1", code="510720",
            event_type="SHARE_CHANGE", event_id="share-1",
            source_snapshot_id="share-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=2.0,
            raw_value_field="k", event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
        )
        self.assertEqual(factor, 0.5)

    def test_verified_event_rejects_unlinked_or_mismatched_source(self) -> None:
        self.save_snapshot("wrong-snap", "SHARE_CHANGE", "different-event", '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        with self.assertRaisesRegex(ValueError, "matching source snapshot"):
            save_verified_adjustment_event(
                self.conn, verified_event_id="verified-1", code="510720",
                event_type="SHARE_CHANGE", event_id="share-1",
                source_snapshot_id="wrong-snap", event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=2.0,
                raw_value_field="k", event_date_field="effective_date",
                announcement_date_field="announcement_date",
                share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
            )

    def test_verified_cash_event_requires_same_basis_and_valid_previous_close(self) -> None:
        self.save_snapshot("cash-snap-2", "CASH_DIVIDEND", "cash-2", '{"cash":0.02,"ex_date":"2026-06-01","announcement_date":"2026-05-20","basis":"per_unit"}')
        with self.assertRaisesRegex(ValueError, "share_basis"):
            save_verified_adjustment_event(
                self.conn, verified_event_id="verified-cash-2", code="510720",
                event_type="CASH_DIVIDEND", event_id="cash-2",
                source_snapshot_id="cash-snap-2", event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=0.02,
                raw_value_field="cash", event_date_field="ex_date",
                announcement_date_field="announcement_date",
                created_at="2026-12-22T10:01:00+08:00",
            )
        with self.assertRaisesRegex(ValueError, "exceed"):
            save_verified_adjustment_event(
                self.conn, verified_event_id="verified-cash-3", code="510720",
                event_type="CASH_DIVIDEND", event_id="cash-2",
                source_snapshot_id="cash-snap-2", event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=0.02,
                share_basis="per_unit", share_basis_field="basis",
                previous_close=0.01, previous_close_ref="quotes:510720:2026-05-29",
                raw_value_field="cash", event_date_field="ex_date",
                announcement_date_field="announcement_date",
                created_at="2026-12-22T10:01:00+08:00",
            )


    def test_normalized_values_and_dates_must_match_source_payload(self) -> None:
        self.save_snapshot(
            "share-mismatch", "SHARE_CHANGE", "share-mismatch",
            '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}',
        )
        with self.assertRaisesRegex(ValueError, "raw_value does not match"):
            save_verified_adjustment_event(
                self.conn, verified_event_id="verified-mismatch", code="510720",
                event_type="SHARE_CHANGE", event_id="share-mismatch",
                source_snapshot_id="share-mismatch", event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=3.0,
                raw_value_field="k", event_date_field="effective_date",
                announcement_date_field="announcement_date",
                share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
            )



    def test_previous_close_reference_requires_latest_audited_quote(self) -> None:
        ref = self.save_previous_close_quote()
        self.assertTrue(verify_previous_close_reference(
            self.conn, code="510720", event_date="2026-06-01",
            previous_close=1.0, previous_close_ref=ref,
        ))
        # A repeated pull of the same bar has the same content fingerprint;
        # it is not a newer trading session and must not be used to simulate staleness.
        latest_ref = self.save_previous_close_quote("2026-05-30")
        self.assertFalse(verify_previous_close_reference(
            self.conn, code="510720", event_date="2026-06-01",
            previous_close=1.0, previous_close_ref=ref,
        ))
        self.assertTrue(verify_previous_close_reference(
            self.conn, code="510720", event_date="2026-06-01",
            previous_close=1.0, previous_close_ref=latest_ref,
        ))
        self.assertFalse(verify_previous_close_reference(
            self.conn, code="510720", event_date="2026-06-01",
            previous_close=1.01, previous_close_ref=latest_ref,
        ))

    def test_independent_calculation_verification_accepts_valid_cash_and_share_events(self) -> None:
        self.save_snapshot("verify-cash-snap", "CASH_DIVIDEND", "verify-cash", '{"cash":0.01,"ex_date":"2026-06-01","announcement_date":"2026-05-20","basis":"per_current_unit"}')
        save_verified_adjustment_event(
            self.conn, verified_event_id="verify-cash-event", code="510720",
            event_type="CASH_DIVIDEND", event_id="verify-cash",
            source_snapshot_id="verify-cash-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=0.01,
            share_basis="per_current_unit", share_basis_field="basis",
            previous_close=1.0, previous_close_ref=self.save_previous_close_quote(),
            raw_value_field="cash", event_date_field="ex_date",
            announcement_date_field="announcement_date",
            created_at="2026-12-22T10:01:00+08:00",
        )
        self.save_snapshot("verify-share-snap", "SHARE_CHANGE", "verify-share", '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        save_verified_adjustment_event(
            self.conn, verified_event_id="verify-share-event", code="510720",
            event_type="SHARE_CHANGE", event_id="verify-share",
            source_snapshot_id="verify-share-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=2.0,
            raw_value_field="k", event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
        )
        self.assertTrue(verify_adjustment_calculation(self.conn, verified_event_id="verify-cash-event"))
        self.assertTrue(verify_adjustment_calculation(self.conn, verified_event_id="verify-share-event"))
        self.assertFalse(verify_adjustment_calculation(self.conn, verified_event_id="missing-event"))

    def test_independent_calculation_verification_rejects_tampered_factor(self) -> None:
        self.save_snapshot("verify-tamper-snap", "SHARE_CHANGE", "verify-tamper", '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        save_verified_adjustment_event(
            self.conn, verified_event_id="verify-tamper-event", code="510720",
            event_type="SHARE_CHANGE", event_id="verify-tamper",
            source_snapshot_id="verify-tamper-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=2.0,
            raw_value_field="k", event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
        )
        self.assertTrue(verify_adjustment_calculation(self.conn, verified_event_id="verify-tamper-event"))
        self.conn.execute("DROP TRIGGER trg_adjustment_verified_events_no_update")
        self.conn.execute(
            "UPDATE indicator_adjustment_verified_events SET adjustment_factor=0.75 "
            "WHERE verified_event_id='verify-tamper-event'"
        )
        self.assertFalse(verify_adjustment_calculation(self.conn, verified_event_id="verify-tamper-event"))

    def test_duplicate_event_with_different_source_hash_but_same_business_values_is_not_conflict(self) -> None:
        self.save_snapshot("share-snap-a", "SHARE_CHANGE", "share-dup", '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        self.save_snapshot("share-snap-b", "SHARE_CHANGE", "share-dup", '{"k":2.0,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        for verified_id, snapshot in (("v-a", "share-snap-a"), ("v-b", "share-snap-b")):
            save_verified_adjustment_event(
                self.conn, verified_event_id=verified_id, code="510720",
                event_type="SHARE_CHANGE", event_id="share-dup",
                source_snapshot_id=snapshot, event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=2.0,
                raw_value_field="k", event_date_field="effective_date",
                announcement_date_field="announcement_date",
                share_basis_before="units-v1", share_basis_after="units-v2",
                share_basis_before_field="basis_before", share_basis_after_field="basis_after",
                created_at="2026-12-22T10:01:00+08:00",
            )
        self.assertEqual(
            find_adjustment_event_conflicts(
                self.conn, code="510720", event_type="SHARE_CHANGE",
                source_id="fund-manager",
            ),
            [],
        )

    def test_duplicate_event_with_different_business_values_is_conflict(self) -> None:
        self.save_snapshot("share-conflict-a", "SHARE_CHANGE", "share-dup", '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        self.save_snapshot("share-conflict-b", "SHARE_CHANGE", "share-dup", '{"k":3,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}')
        for verified_id, snapshot, value in (
            ("v-conflict-a", "share-conflict-a", 2.0),
            ("v-conflict-b", "share-conflict-b", 3.0),
        ):
            save_verified_adjustment_event(
                self.conn, verified_event_id=verified_id, code="510720",
                event_type="SHARE_CHANGE", event_id="share-dup",
                source_snapshot_id=snapshot, event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=value,
                raw_value_field="k", event_date_field="effective_date",
                announcement_date_field="announcement_date",
                share_basis_before="units-v1", share_basis_after="units-v2",
                share_basis_before_field="basis_before", share_basis_after_field="basis_after",
                created_at="2026-12-22T10:01:00+08:00",
            )
        self.assertEqual(
            find_adjustment_event_conflicts(
                self.conn, code="510720", event_type="SHARE_CHANGE",
                source_id="fund-manager",
            ),
            ["share-dup"],
        )

    def save_complete_coverage(self, event_type: str, source_id: str = "fund-manager") -> None:
        evidence = '{"provider":"fund-manager","complete":true,"initial_share_basis":"units-v1"}'
        save_adjustment_coverage(
            self.conn, coverage_id="coverage-" + event_type,
            code="510720", event_type=event_type, source_id=source_id,
            covered_start="2020-01-01", covered_end="2026-12-22",
            status="COMPLETE", source_supports_complete_history=True,
            evidence_json=evidence, evidence_sha256=self.digest(evidence),
            queried_at="2026-12-22T10:00:00+08:00",
        )

    def test_verified_event_loader_requires_both_complete_coverages(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        with self.assertRaisesRegex(ValueError, "SHARE_CHANGE history coverage is incomplete"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )

    def test_verified_event_loader_accepts_empty_complete_history(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        dividends, shares = load_verified_adjustment_events(
            self.conn, code="510720", required_start="2020-01-01",
            as_of_date="2026-12-22", dividend_source_id="fund-manager",
            share_change_source_id="fund-manager",
        )
        self.assertEqual(dividends, [])
        self.assertEqual(shares, [])

    def test_verified_event_loader_excludes_future_announcements(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        payload = '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-12-23"}'
        save_event_source_snapshot(
            self.conn, source_snapshot_id="future-announcement-snap",
            code="510720", event_type="SHARE_CHANGE",
            event_id="future-announcement-event", source_id="fund-manager",
            source_document_id="notice-future", raw_payload=payload,
            source_sha256=self.digest(payload),
            captured_at="2026-12-23T10:00:00+08:00",
        )
        save_verified_adjustment_event(
            self.conn, verified_event_id="future-announcement-verified",
            code="510720", event_type="SHARE_CHANGE",
            event_id="future-announcement-event",
            source_snapshot_id="future-announcement-snap",
            event_date="2026-06-01", announcement_date="2026-12-23",
            raw_value=2.0, raw_value_field="k",
            event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-23T10:01:00+08:00",
        )
        dividends, shares = load_verified_adjustment_events(
            self.conn, code="510720", required_start="2020-01-01",
            as_of_date="2026-12-22", dividend_source_id="fund-manager",
            share_change_source_id="fund-manager",
        )
        self.assertEqual(dividends, [])
        self.assertEqual(shares, [])


    def test_share_basis_chain_accepts_continuous_events_and_rejects_break(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")

        def add_share(event_id: str, verified_id: str, event_date: str,
                      before: str, after: str) -> None:
            payload = (
                '{"k":2,"basis_before":"' + before + '","basis_after":"' + after
                + '","effective_date":"' + event_date
                + '","announcement_date":"2026-05-20"}'
            )
            snapshot_id = "snap-" + verified_id
            self.save_snapshot(snapshot_id, "SHARE_CHANGE", event_id, payload)
            save_verified_adjustment_event(
                self.conn, verified_event_id=verified_id, code="510720",
                event_type="SHARE_CHANGE", event_id=event_id,
                source_snapshot_id=snapshot_id, event_date=event_date,
                announcement_date="2026-05-20", raw_value=2.0,
                raw_value_field="k", event_date_field="effective_date",
                announcement_date_field="announcement_date",
                share_basis_before=before, share_basis_after=after,
                share_basis_before_field="basis_before",
                share_basis_after_field="basis_after",
                created_at="2026-12-22T10:01:00+08:00",
            )

        add_share("share-a", "verified-a", "2026-06-01", "units-v1", "units-v2")
        add_share("share-b", "verified-b", "2026-07-01", "units-v2", "units-v3")
        _, shares = load_verified_adjustment_events(
            self.conn, code="510720", required_start="2020-01-01",
            as_of_date="2026-12-22", dividend_source_id="fund-manager",
            share_change_source_id="fund-manager",
        )
        self.assertEqual(len(shares), 2)

        # An additional event with a broken link must fail closed.
        add_share("share-c", "verified-c", "2026-08-01", "units-v9", "units-v3")
        with self.assertRaisesRegex(ValueError, "share-basis chain is discontinuous"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )


    def test_dividend_must_match_active_share_basis_on_ex_date(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        share_payload = '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}'
        self.save_snapshot("basis-share-snap", "SHARE_CHANGE", "basis-share", share_payload)
        save_verified_adjustment_event(
            self.conn, verified_event_id="basis-share-event", code="510720",
            event_type="SHARE_CHANGE", event_id="basis-share",
            source_snapshot_id="basis-share-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=2.0,
            raw_value_field="k", event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
        )
        dividend_payload = '{"cash":0.01,"ex_date":"2026-07-15","announcement_date":"2026-07-01","basis":"units-v1"}'
        self.save_snapshot("basis-cash-snap", "CASH_DIVIDEND", "basis-cash", dividend_payload)
        save_verified_adjustment_event(
            self.conn, verified_event_id="basis-cash-event", code="510720",
            event_type="CASH_DIVIDEND", event_id="basis-cash",
            source_snapshot_id="basis-cash-snap", event_date="2026-07-15",
            announcement_date="2026-07-01", raw_value=0.01,
            share_basis="units-v1", share_basis_field="basis",
            previous_close=1.0, previous_close_ref=self.save_previous_close_quote("2026-07-14"),
            raw_value_field="cash", event_date_field="ex_date",
            announcement_date_field="announcement_date",
            created_at="2026-12-22T10:02:00+08:00",
        )
        with self.assertRaisesRegex(ValueError, "cash dividend share basis does not match"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )


    def test_share_basis_chain_requires_coverage_opening_anchor(self) -> None:
        evidence = '{"provider":"fund-manager","complete":true}'
        save_adjustment_coverage(
            self.conn, coverage_id="coverage-no-opening-basis",
            code="510720", event_type="SHARE_CHANGE", source_id="fund-manager",
            covered_start="2020-01-01", covered_end="2026-12-22",
            status="COMPLETE", source_supports_complete_history=True,
            evidence_json=evidence, evidence_sha256=self.digest(evidence),
            queried_at="2026-12-22T10:00:00+08:00",
        )
        self.save_complete_coverage("CASH_DIVIDEND")
        with self.assertRaisesRegex(ValueError, "initial_share_basis"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )

    def test_first_share_change_must_continue_coverage_opening_basis(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        payload = '{"k":2,"basis_before":"units-v9","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}'
        self.save_snapshot("wrong-opening-snap", "SHARE_CHANGE", "wrong-opening", payload)
        save_verified_adjustment_event(
            self.conn, verified_event_id="wrong-opening-event", code="510720",
            event_type="SHARE_CHANGE", event_id="wrong-opening",
            source_snapshot_id="wrong-opening-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=2.0,
            raw_value_field="k", event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v9", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
        )
        with self.assertRaisesRegex(ValueError, "share-basis chain is discontinuous"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )


    def test_dividend_basis_is_checked_against_opening_anchor_without_share_events(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        payload = '{"cash":0.01,"ex_date":"2026-07-15","announcement_date":"2026-07-01","basis":"units-v2"}'
        self.save_snapshot("opening-basis-dividend-snap", "CASH_DIVIDEND", "opening-basis-dividend", payload)
        save_verified_adjustment_event(
            self.conn, verified_event_id="opening-basis-dividend-event", code="510720",
            event_type="CASH_DIVIDEND", event_id="opening-basis-dividend",
            source_snapshot_id="opening-basis-dividend-snap", event_date="2026-07-15",
            announcement_date="2026-07-01", raw_value=0.01,
            share_basis="units-v2", share_basis_field="basis",
            previous_close=1.0, previous_close_ref=self.save_previous_close_quote("2026-07-14"),
            raw_value_field="cash", event_date_field="ex_date",
            announcement_date_field="announcement_date",
            created_at="2026-12-22T10:02:00+08:00",
        )
        with self.assertRaisesRegex(ValueError, "cash dividend share basis does not match"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )

    def test_verified_event_loader_ignores_non_formal_source_events(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        payload = '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}'
        save_event_source_snapshot(
            self.conn, source_snapshot_id="other-source-snap", code="510720",
            event_type="SHARE_CHANGE", event_id="other-source-event",
            source_id="other-provider", source_document_id="notice-other",
            raw_payload=payload, source_sha256=self.digest(payload),
            captured_at="2026-12-22T10:00:00+08:00",
        )
        save_verified_adjustment_event(
            self.conn, verified_event_id="other-source-verified", code="510720",
            event_type="SHARE_CHANGE", event_id="other-source-event",
            source_snapshot_id="other-source-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=2.0,
            raw_value_field="k", event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
        )
        dividends, shares = load_verified_adjustment_events(
            self.conn, code="510720", required_start="2020-01-01",
            as_of_date="2026-12-22", dividend_source_id="fund-manager",
            share_change_source_id="fund-manager",
        )
        self.assertEqual(dividends, [])
        self.assertEqual(shares, [])

    def test_conflicts_in_non_formal_source_do_not_block_formal_source(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        formal_payload = '{"k":2,"basis_before":"units-v1","basis_after":"units-v2","effective_date":"2026-06-01","announcement_date":"2026-05-20"}'
        self.save_snapshot("formal-share-snap", "SHARE_CHANGE", "share-event", formal_payload)
        save_verified_adjustment_event(
            self.conn, verified_event_id="formal-share-event", code="510720",
            event_type="SHARE_CHANGE", event_id="share-event",
            source_snapshot_id="formal-share-snap", event_date="2026-06-01",
            announcement_date="2026-05-20", raw_value=2.0,
            raw_value_field="k", event_date_field="effective_date",
            announcement_date_field="announcement_date",
            share_basis_before="units-v1", share_basis_after="units-v2",
            share_basis_before_field="basis_before", share_basis_after_field="basis_after",
            created_at="2026-12-22T10:01:00+08:00",
        )
        for snapshot_id, verified_id, value in (
            ("candidate-a", "candidate-a-event", 2.0),
            ("candidate-b", "candidate-b-event", 3.0),
        ):
            candidate_payload = (
                '{"k":' + str(value) +
                ',"basis_before":"units-v1","basis_after":"units-v2",'
                '"effective_date":"2026-06-01","announcement_date":"2026-05-20"}'
            )
            save_event_source_snapshot(
                self.conn, source_snapshot_id=snapshot_id, code="510720",
                event_type="SHARE_CHANGE", event_id="share-event",
                source_id="other-provider", source_document_id="notice-" + snapshot_id,
                raw_payload=candidate_payload, source_sha256=self.digest(candidate_payload),
                captured_at="2026-12-22T10:00:00+08:00",
            )
            save_verified_adjustment_event(
                self.conn, verified_event_id=verified_id, code="510720",
                event_type="SHARE_CHANGE", event_id="share-event",
                source_snapshot_id=snapshot_id, event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=value,
                raw_value_field="k", event_date_field="effective_date",
                announcement_date_field="announcement_date",
                share_basis_before="units-v1", share_basis_after="units-v2",
                share_basis_before_field="basis_before", share_basis_after_field="basis_after",
                created_at="2026-12-22T10:01:00+08:00",
            )
        dividends, shares = load_verified_adjustment_events(
            self.conn, code="510720", required_start="2020-01-01",
            as_of_date="2026-12-22", dividend_source_id="fund-manager",
            share_change_source_id="fund-manager",
        )
        self.assertEqual(dividends, [])
        self.assertEqual(len(shares), 1)
        self.assertEqual(shares[0].k, 2.0)

    def test_formal_source_internal_conflict_blocks_loading(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        for snapshot_id, verified_id, value in (
            ("formal-conflict-a", "formal-conflict-a-event", 2.0),
            ("formal-conflict-b", "formal-conflict-b-event", 3.0),
        ):
            payload = (
                '{"k":' + str(value) +
                ',"basis_before":"units-v1","basis_after":"units-v2",'
                '"effective_date":"2026-06-01","announcement_date":"2026-05-20"}'
            )
            self.save_snapshot(snapshot_id, "SHARE_CHANGE", "formal-conflict", payload)
            save_verified_adjustment_event(
                self.conn, verified_event_id=verified_id, code="510720",
                event_type="SHARE_CHANGE", event_id="formal-conflict",
                source_snapshot_id=snapshot_id, event_date="2026-06-01",
                announcement_date="2026-05-20", raw_value=value,
                raw_value_field="k", event_date_field="effective_date",
                announcement_date_field="announcement_date",
                share_basis_before="units-v1", share_basis_after="units-v2",
                share_basis_before_field="basis_before", share_basis_after_field="basis_after",
                created_at="2026-12-22T10:01:00+08:00",
            )
        with self.assertRaisesRegex(ValueError, "event conflicts block adjustment"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )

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


    def test_conflicting_complete_coverage_opening_anchors_are_rejected(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        evidence = '{"provider":"second-proof","complete":true,"initial_share_basis":"units-v9"}'
        save_adjustment_coverage(
            self.conn, coverage_id="coverage-share-second",
            code="510720", event_type="SHARE_CHANGE", source_id="fund-manager",
            covered_start="2020-01-01", covered_end="2026-12-22",
            status="COMPLETE", source_supports_complete_history=True,
            evidence_json=evidence, evidence_sha256=self.digest(evidence),
            queried_at="2026-12-22T11:00:00+08:00",
        )
        with self.assertRaisesRegex(ValueError, "initial_share_basis"):
            load_verified_adjustment_events(
                self.conn, code="510720", required_start="2020-01-01",
                as_of_date="2026-12-22", dividend_source_id="fund-manager",
                share_change_source_id="fund-manager",
            )

    def test_matching_complete_coverage_opening_anchors_are_deterministic(self) -> None:
        self.save_complete_coverage("CASH_DIVIDEND")
        self.save_complete_coverage("SHARE_CHANGE")
        evidence = '{"provider":"second-proof","complete":true,"initial_share_basis":"units-v1"}'
        save_adjustment_coverage(
            self.conn, coverage_id="coverage-share-second",
            code="510720", event_type="SHARE_CHANGE", source_id="fund-manager",
            covered_start="2020-01-01", covered_end="2026-12-22",
            status="COMPLETE", source_supports_complete_history=True,
            evidence_json=evidence, evidence_sha256=self.digest(evidence),
            queried_at="2026-12-22T11:00:00+08:00",
        )
        dividends, shares = load_verified_adjustment_events(
            self.conn, code="510720", required_start="2020-01-01",
            as_of_date="2026-12-22", dividend_source_id="fund-manager",
            share_change_source_id="fund-manager",
        )
        self.assertEqual(dividends, [])
        self.assertEqual(shares, [])


if __name__ == "__main__":
    unittest.main()
