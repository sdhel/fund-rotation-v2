"""Append-only audit persistence for cash-dividend and share-change factors."""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from typing import Literal, Sequence

from .repository import FORMULA_VERSION


@dataclass(frozen=True, slots=True)
class AdjustmentAuditRecord:
    event_type: Literal["CASH_DIVIDEND", "SHARE_CHANGE"]
    event_date: str
    event_id: str
    raw_value: float
    adjustment_factor: float
    announcement_date: str
    source_ref: str


def save_adjustment_event_batch(
    conn: sqlite3.Connection, code: str, batch_id: str,
    records: Sequence[AdjustmentAuditRecord],
) -> int:
    """Disabled legacy writer.

    The legacy table accepts caller-supplied adjustment factors without proving
    source provenance or independently recomputing the factor. It must not be
    used for new records. Retained only to fail explicitly for old callers.
    """
    raise RuntimeError(
        "legacy adjustment-event writes are disabled; use "
        "save_verified_adjustment_event with source provenance instead"
    )
