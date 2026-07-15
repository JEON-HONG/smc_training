import sqlite3
import os
from datetime import date

DB_PATH = os.path.join(os.path.dirname(__file__), "nursing_data.db")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_records (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                record_date TEXT    NOT NULL,
                ward_code   TEXT    NOT NULL,
                ward_type   TEXT    NOT NULL,
                patients    REAL    NOT NULL,
                nurses      REAL    NOT NULL,
                created_at  TEXT    DEFAULT (datetime('now','localtime')),
                UNIQUE(record_date, ward_code)
            )
        """)
        conn.commit()


def upsert_record(record_date: date, ward_code: str, ward_type: str,
                  patients: float, nurses: float):
    date_str = record_date.isoformat()
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO daily_records (record_date, ward_code, ward_type, patients, nurses)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(record_date, ward_code)
            DO UPDATE SET patients=excluded.patients,
                          nurses=excluded.nurses,
                          ward_type=excluded.ward_type,
                          created_at=datetime('now','localtime')
        """, (date_str, ward_code, ward_type, patients, nurses))
        conn.commit()


def delete_record(record_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM daily_records WHERE id=?", (record_id,))
        conn.commit()


def fetch_records(start_date=None, end_date=None, ward_types=None) -> list[dict]:
    query = "SELECT * FROM daily_records WHERE 1=1"
    params = []
    if start_date:
        query += " AND record_date >= ?"
        params.append(start_date.isoformat())
    if end_date:
        query += " AND record_date <= ?"
        params.append(end_date.isoformat())
    if ward_types:
        placeholders = ",".join("?" * len(ward_types))
        query += f" AND ward_type IN ({placeholders})"
        params.extend(ward_types)
    query += " ORDER BY record_date DESC, ward_type, ward_code"
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def fetch_date_records(record_date: date) -> dict[str, dict]:
    """특정 날짜의 기존 데이터를 {ward_code: row} 딕셔너리로 반환."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM daily_records WHERE record_date=?",
            (record_date.isoformat(),)
        ).fetchall()
    return {r["ward_code"]: dict(r) for r in rows}
