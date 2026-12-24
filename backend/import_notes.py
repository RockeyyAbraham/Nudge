"""Upload immutable PDFs, verify their contents, then register page-level OCR."""

import hashlib
import json
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from supabase import create_client
from db import ROOT, connect

DIR = ROOT / "instance/ktuspecial"
BUCKET = "nudge-notes"


def clean(row):
    if row["quality"] != "unverified_ocr":
        return None
    lines = [
        line.strip()
        for line in row["text"].splitlines()
        if not re.search(r"ktuspecial|t\.me/|https?://", line, re.I)
    ]
    text = " ".join(" ".join(lines).split())
    if (
        len(re.findall(r"[a-zA-Z]{3,}", text)) < 25
        or text.count("\ufffd") > len(text) / 100
    ):
        return None
    return text.replace("\ufffd", " ")


def storage():
    return create_client(
        os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    ).storage


def upload(item):
    filename, rows = item
    if not re.fullmatch(r"[A-Z0-9]+-set1-M[1-4]\.pdf", filename):
        raise ValueError("Unexpected filename")
    data = (DIR / filename).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    row = rows[0]
    key = f"2024/{digest}/{filename}"
    client = storage().from_(BUCKET)
    if not client.list(f"2024/{digest}"):
        client.upload(key, data, {"content-type": "application/pdf"})
    if hashlib.sha256(client.download(key)).hexdigest() != digest:
        raise ValueError("PDF verification failed")
    print("Verified", filename, flush=True)
    return (
        row["course"],
        row["scheme"],
        row["module"],
        key,
        digest,
        row["source"],
        row["pdf"],
    ), [(key, r["page"], r["quality"], r["text"], clean(r)) for r in rows]


def run():
    groups = defaultdict(list)
    for line in (DIR / "pages.jsonl").read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        groups[row["file"]].append(row)
    client = storage()
    buckets = {b.name: b.public for b in client.list_buckets()}
    if BUCKET not in buckets:
        client.create_bucket(BUCKET, options={"public": False})
    if client.get_bucket(BUCKET).public:
        raise RuntimeError("Refusing public storage")
    with ThreadPoolExecutor(max_workers=3) as pool:
        docs = list(pool.map(upload, groups.items()))
    with connect() as db:
        with db.cursor() as cur:
            cur.executemany(
                "INSERT INTO notes VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(object_key) DO NOTHING",
                [doc for doc, pages in docs],
            )
            cur.executemany(
                """INSERT INTO pages(object_key,page,quality,raw_text,body)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                [p for doc, pages in docs for p in pages],
            )
        print(
            "Pages, usable candidates",
            db.execute("SELECT count(*),count(body) FROM pages").fetchone(),
        )


if __name__ == "__main__":
    run()
