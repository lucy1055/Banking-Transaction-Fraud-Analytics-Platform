import argparse
import os
from pathlib import Path
import sys
import psycopg2
from psycopg2 import sql

DB_HOST = os.getenv("PGHOST", "localhost")
DB_PORT = os.getenv("PGPORT", "5432")
DB_USER = os.getenv("PGUSER", "postgres")
DB_PASSWORD = os.getenv("PGPASSWORD", "Aadi@1512")
DB_NAME = os.getenv("PGDATABASE", "banking_db")
SCHEMA_PATH = Path(__file__).resolve().parent / "sql" / "schema.sql"

EXPECTED_COLUMNS = {
    "users": {"user_id", "full_name", "email", "phone_number", "created_at"},
    "accounts": {"account_id", "user_id", "account_type", "balance", "is_active", "created_at"},
    "transactions": {
        "transaction_id",
        "sender_account_id",
        "receiver_account_id",
        "amount",
        "transaction_status",
        "timestamp",
    },
    "fraud_logs": {"fraud_log_id", "transaction_id", "risk_score", "is_fraudulent", "detected_at"},
}


def find_schema_drift(cursor) -> list[str]:
    issues = []
    for table, expected in EXPECTED_COLUMNS.items():
        cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            """,
            (table,),
        )
        existing = {row[0] for row in cursor.fetchall()}
        if existing and not expected.issubset(existing):
            missing = sorted(expected - existing)
            issues.append(f"Table '{table}' is missing expected columns: {', '.join(missing)}")
    return issues


def setup_database(reset: bool = False) -> None:
    conn = None
    conn2 = None
    try:
        # 1. Connect to default postgres database to create banking_db if missing
        conn = psycopg2.connect(
            dbname="postgres",
            user=DB_USER,
            password=DB_PASSWORD,
            host=DB_HOST,
            port=DB_PORT,
        )
        conn.autocommit = True
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,))
            if not cursor.fetchone():
                cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB_NAME)))
                print(f"Database '{DB_NAME}' created successfully!")
            else:
                print(f"Database '{DB_NAME}' already exists!")

        # 2. Connect to target database and apply sql/schema.sql
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn2 = psycopg2.connect(
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD,
            host=DB_HOST,
            port=DB_PORT,
        )
        with conn2.cursor() as cursor2:
            if reset:
                cursor2.execute(
                    "DROP TABLE IF EXISTS fraud_logs, transactions, accounts, users CASCADE;"
                )
            else:
                drift = find_schema_drift(cursor2)
                if drift:
                    print("Detected legacy/incompatible schema in existing database:", file=sys.stderr)
                    for item in drift:
                        print(f"  - {item}", file=sys.stderr)
                    print("Re-run with --reset to recreate tables cleanly.", file=sys.stderr)
                    sys.exit(1)

            cursor2.execute(schema_sql)
        conn2.commit()
        print("All tables (users, accounts, transactions, fraud_logs) and indexes created successfully!")
    except Exception as e:
        if conn2 is not None:
            conn2.rollback()
        print(f"Error occurred: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        if conn is not None:
            conn.close()
        if conn2 is not None:
            conn2.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Initialize PostgreSQL database and schema.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Drop and recreate all tables using sql/schema.sql.",
    )
    args = parser.parse_args()
    setup_database(reset=args.reset)
