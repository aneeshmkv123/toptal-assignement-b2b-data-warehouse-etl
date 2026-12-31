import os

import psycopg
from dotenv import load_dotenv

load_dotenv()


def get_connection():
    return psycopg.connect(
        host=os.getenv("B2B_DB_HOST", "localhost"),
        port=os.getenv("B2B_DB_PORT", "5432"),
        dbname=os.getenv("B2B_DB_NAME", "b2b_platform"),
        user=os.getenv("B2B_DB_USER", "b2b_user"),
        password=os.getenv("B2B_DB_PASSWORD", "b2b_pass"),
    )


if __name__ == "__main__":
    # quick connection check
    with get_connection() as conn:
        tables = conn.execute(
            "select table_name from information_schema.tables "
            "where table_schema = 'public' order by table_name"
        ).fetchall()
        print("connected, tables:", [t[0] for t in tables])
