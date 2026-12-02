from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from project_paths import DATA_DIR, PROJECT_ROOT


ROOT = PROJECT_ROOT
DB_PATH = DATA_DIR / "lending.db"


SCHEMA = {
    "user": """
        CREATE TABLE user (
            user_id TEXT PRIMARY KEY,
            register_time TEXT NOT NULL,
            gender TEXT,
            age INTEGER,
            city_level TEXT,
            region TEXT,
            channel TEXT,
            risk_level TEXT,
            phone_masked TEXT
        )
    """,
    "credit_application": """
        CREATE TABLE credit_application (
            credit_apply_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            product_type TEXT NOT NULL,
            apply_time TEXT NOT NULL,
            apply_amount REAL NOT NULL,
            approved_amount REAL NOT NULL,
            credit_status TEXT NOT NULL,
            risk_grade TEXT,
            reject_reason TEXT,
            decision_time TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES user(user_id)
        )
    """,
    "loan_application": """
        CREATE TABLE loan_application (
            loan_apply_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            credit_apply_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            product_type TEXT NOT NULL,
            apply_time TEXT NOT NULL,
            loan_amount REAL NOT NULL,
            term_months INTEGER NOT NULL,
            annual_interest_rate REAL NOT NULL,
            loan_status TEXT NOT NULL,
            disbursement_time TEXT,
            disbursed_amount REAL NOT NULL,
            service_fee REAL NOT NULL,
            FOREIGN KEY (user_id) REFERENCES user(user_id),
            FOREIGN KEY (credit_apply_id) REFERENCES credit_application(credit_apply_id)
        )
    """,
    "repayment_plan": """
        CREATE TABLE repayment_plan (
            repayment_id TEXT PRIMARY KEY,
            loan_apply_id TEXT NOT NULL,
            installment_no INTEGER NOT NULL,
            due_date TEXT NOT NULL,
            principal_due REAL NOT NULL,
            interest_due REAL NOT NULL,
            total_due REAL NOT NULL,
            paid_date TEXT,
            paid_principal REAL NOT NULL,
            paid_interest REAL NOT NULL,
            repayment_status TEXT NOT NULL,
            overdue_days INTEGER NOT NULL,
            FOREIGN KEY (loan_apply_id) REFERENCES loan_application(loan_apply_id)
        )
    """,
}


FILES = {
    "user": "user.csv",
    "credit_application": "credit_application.csv",
    "loan_application": "loan_application.csv",
    "repayment_plan": "repayment_plan.csv",
}


def load_table(conn: sqlite3.Connection, table: str, filename: str) -> int:
    path = DATA_DIR / filename
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        placeholders = ",".join("?" for _ in fields)
        sql = f"INSERT INTO {table} ({','.join(fields)}) VALUES ({placeholders})"
        rows = []
        for row in reader:
            rows.append(tuple(row[field] if row[field] != "" else None for field in fields))
            if len(rows) >= 1000:
                conn.executemany(sql, rows)
                rows.clear()
        if rows:
            conn.executemany(sql, rows)
        return reader.line_num - 1


def main() -> None:
    if not DATA_DIR.exists():
        raise SystemExit(f"data directory not found: {DATA_DIR}")
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        for table, ddl in SCHEMA.items():
            conn.execute(ddl)
        counts = {}
        for table, filename in FILES.items():
            counts[table] = load_table(conn, table, filename)
        conn.executescript("""
            CREATE INDEX idx_credit_user_time ON credit_application(user_id, apply_time);
            CREATE INDEX idx_loan_credit_time ON loan_application(credit_apply_id, apply_time);
            CREATE INDEX idx_repayment_loan_due ON repayment_plan(loan_apply_id, due_date);
        """)
        conn.commit()
        print(f"Database created: {DB_PATH}")
        for table, count in counts.items():
            print(f"{table}: {count:,} rows")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
