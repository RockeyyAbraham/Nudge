"""Backend-only database access. Keep credentials out of Flask config and logs."""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")


def connect():
    return psycopg.connect(
        os.environ["DATABASE_URL"],
        sslmode="require",
        connect_timeout=10,
        options="-c search_path=nudge,pg_catalog,extensions",
    )


class PlannerConnection:
    """Reuse Planner's parameterized SQLite statements on PostgreSQL."""

    def __init__(self):
        self.db = connect()

    def execute(self, query, params=()):
        return self.db.execute(query.replace("?", "%s"), params)

    def lock(self, user_id):
        # Also serialize concurrent first saves when there is no row to lock yet.
        self.db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(user_id),)
        )

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.__exit__(*args)

    def close(self):
        self.db.close()
