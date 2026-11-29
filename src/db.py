
from pathlib import Path

import sqlite3



ROOT = Path(__file__).resolve().parents[1]

DB_PATH = ROOT / "data" / "fund_rotation.db"



def connect():

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)

    conn.execute("PRAGMA foreign_keys=ON")

    return conn

