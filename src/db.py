"""SQLite connection configuration for the fund rotation project."""

import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT / "data" / "fund_rotation.db"

# Tests and isolated deployments can override the database with an absolute path.
# If unset, retain the project's standard database location.
DB_PATH: Path = Path(
    os.environ.get("FUND_ROTATION_DB_PATH", str(DEFAULT_DB_PATH))
).expanduser()


def connect() -> sqlite3.Connection:
    """Open a SQLite connection using the configured database path."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn
