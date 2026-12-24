"""Apply ordered migrations and optionally make a verified, insert-only Planner copy."""

import argparse
import hashlib
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from db import ROOT, connect


def migrate(db):
    db.execute("SELECT pg_advisory_xact_lock(5412001)")
    db.execute("CREATE SCHEMA IF NOT EXISTS nudge")
    db.execute("REVOKE ALL ON SCHEMA nudge FROM public, anon, authenticated")
    db.execute(
        """CREATE TABLE IF NOT EXISTS nudge.migrations (
        name text PRIMARY KEY, digest text NOT NULL, applied_at timestamptz DEFAULT now())"""
    )
    applied = dict(db.execute("SELECT name, digest FROM nudge.migrations"))
    for path in sorted((ROOT / "migrations").glob("*.sql")):
        sql = path.read_text(encoding="utf8")
        digest = hashlib.sha256(sql.encode()).hexdigest()
        if path.name in applied:
            if applied[path.name] != digest:
                raise ValueError("Already applied migration changed: " + path.name)
            continue
        db.execute(sql)
        db.execute(
            "INSERT INTO nudge.migrations(name,digest) VALUES (%s,%s)",
            (path.name, digest),
        )
        print("Applied", path.name)


def copy_planner(db, src):
    for table, fields, keys in [
        ("study_plans", "user_id,document", 1),
        ("profile_electives", "user_id,semester,selections", 2),
        ("planner_proposals", "user_id,token,version,document", 1),
    ]:
        for row in src.execute(f"SELECT {fields} FROM {table}"):
            placeholders = ",".join(["%s"] * len(row))
            db.execute(
                f"INSERT INTO nudge.{table} ({fields}) VALUES ({placeholders}) ON CONFLICT DO NOTHING",
                row,
            )
            where = "user_id=%s" + (" AND semester=%s" if keys == 2 else "")
            saved = db.execute(
                f"SELECT {fields} FROM nudge.{table} WHERE {where}", row[:keys]
            ).fetchone()
            if not saved or (str(saved[0]), *saved[1:]) != row:
                raise ValueError(f"{table} differs on server. Refusing to overwrite.")
        print(
            "Verified",
            table,
            src.execute(f"SELECT count(*) FROM {table}").fetchone()[0],
        )


def run(planner):
    if not planner:
        with connect() as db:
            migrate(db)
        return
    source = os.getenv("NUDGE_PLANNER_DATABASE")
    path = Path(
        source if source and source != "postgres" else ROOT / "instance/planner.sqlite3"
    ).resolve(strict=True)
    backup = (
        ROOT
        / "instance"
        / datetime.now(timezone.utc).strftime("planner-%Y%m%dT%H%M%S%fZ.sqlite3")
    )
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as src:
        src.execute("BEGIN IMMEDIATE")
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        ) as reader, closing(sqlite3.connect(backup)) as out:
            reader.backup(out)
            if out.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Backup verification failed")
        print("Verified backup", backup.name)
        with connect() as db:
            migrate(db)
            copy_planner(db, src)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--copy-planner", action="store_true")
    run(parser.parse_args().copy_planner)
    print("Committed")
