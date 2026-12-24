"""Shared course-scoped page index and retrieval for assessment and study."""

import json
import os
import time

import httpx

from db import connect

MODEL = "gemini-embedding-001"


def gemini(method, data):
    for attempt in range(3):
        res = httpx.post(
            "https://generativelanguage.googleapis.com/v1beta/models/" + method,
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json=data,
            timeout=90,
        )
        if res.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
            res.raise_for_status()
            return res.json()
        time.sleep(
            35
            if res.status_code == 429 and __name__ == "__main__"
            else 5 * (attempt + 1)
        )


def embed(texts, task):
    payload = [
        {
            "model": "models/" + MODEL,
            "content": {"parts": [{"text": t[:5000]}]},
            "taskType": task,
            "outputDimensionality": 768,
        }
        for t in texts
    ]
    vectors = gemini(MODEL + ":batchEmbedContents", {"requests": payload})["embeddings"]
    if len(vectors) != len(texts) or any(len(v["values"]) != 768 for v in vectors):
        raise ValueError("Incomplete embeddings")
    return [json.dumps(v["values"], allow_nan=False) for v in vectors]


def index():
    with connect() as db:
        pending = db.execute(
            """SELECT object_key,page,body FROM pages WHERE body IS NOT NULL
            AND (embedding IS NULL OR model IS DISTINCT FROM %s) ORDER BY object_key,page""",
            (MODEL,),
        ).fetchall()
        db.commit()
        for start in range(0, len(pending), 12):
            batch = pending[start : start + 12]
            if start:
                time.sleep(10)
            vectors = embed([p[2] for p in batch], "RETRIEVAL_DOCUMENT")
            with db.cursor() as cur:
                cur.executemany(
                    """UPDATE pages SET embedding=%s::vector, model=%s
                    WHERE object_key=%s AND page=%s AND body=%s""",
                    [(v, MODEL, *p) for v, p in zip(vectors, batch)],
                )
            db.commit()
            print("Indexed", start + len(batch), "of", len(pending), flush=True)


def retrieve(db, code, topics):
    vectors = embed([t["topic"] for t in topics], "RETRIEVAL_QUERY")
    results = {}
    for topic, vector in zip(topics, vectors):
        rows = db.execute(
            """SELECT object_key,page,body FROM pages JOIN notes USING(object_key)
            WHERE code=%s AND scheme=2024 AND module=%s AND model=%s AND embedding IS NOT NULL
            ORDER BY embedding <=> %s::vector LIMIT 4""",
            (code, topic["module"], MODEL, vector),
        ).fetchall()
        results[topic["topic_id"]] = rows
    return results


if __name__ == "__main__":
    index()
