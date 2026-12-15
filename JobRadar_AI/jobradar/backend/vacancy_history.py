"""Persistent, fail-closed report deduplication by canonical ATS vacancy identity."""
import hashlib
import json
import os


def enabled():
    return os.getenv("JOBRADAR_HISTORY_ENABLED") == "1"


def identity(row, vacancy_key):
    return hashlib.sha256(json.dumps(vacancy_key(row), separators=(",", ":")).encode()).hexdigest()


def ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS v3_vacancy_history (
        vacancy_id TEXT PRIMARY KEY, report_day DATE NOT NULL
    )""")


def exclude_prior(conn, day, rows, vacancy_key):
    ensure(conn)
    result = []
    for row in rows:
        hit = conn.execute("SELECT report_day FROM v3_vacancy_history WHERE vacancy_id = %s",
                           (identity(row, vacancy_key),)).fetchone()
        if hit is None or hit["report_day"] == day:
            result.append(row)
    print("Prior-report vacancies excluded:", len(rows) - len(result))
    return result


def claim(conn, day, rows, vacancy_key):
    # Atomic uniqueness constraint handles concurrent deliveries. The caller must
    # perform this within the same transaction as its delivery-day claim.
    ensure(conn)
    for row in rows:
        key = identity(row, vacancy_key)
        inserted = conn.execute("""INSERT INTO v3_vacancy_history(vacancy_id, report_day)
            VALUES (%s, %s) ON CONFLICT(vacancy_id) DO NOTHING RETURNING vacancy_id""",
            (key, day)).fetchone()
        if not inserted:
            raise RuntimeError("Vacancy already claimed; regenerate report without duplicates")


def release(conn, day):
    conn.execute("DELETE FROM v3_vacancy_history WHERE report_day = %s", (day,))
