"""One-call initialization for all additive V3.2 indicator audit tables."""
from __future__ import annotations

import sqlite3

from .dt3_1_4_quality_repository import initialize_quality_schema
from .dt3_1_3_repository import initialize_indicator_schema
from .dt3_1_6_adjustment_provenance import initialize_adjustment_provenance_schema


def initialize_v32_schema(conn: sqlite3.Connection) -> None:
    """Create V3.2 result, run, adjustment-event, and input-quality tables."""
    initialize_indicator_schema(conn)
    initialize_adjustment_provenance_schema(conn)
    initialize_quality_schema(conn)
