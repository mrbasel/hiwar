"""Writes to the server's database: Postgres at DATABASE_URL.

Its schema is the API's (services/api/src/db/schema.ts), applied by
migrations (`pnpm db:migrate`); see there for what each table holds. Written
by pipeline/ingest.py and pipeline/worker.py on the server; the API reads it.
Episodes are added and deleted, never changed: a fixed one is deleted and
added again, and deleting it deletes its sections and docs with it.

Connections are in autocommit mode: what has to be all or nothing goes in
`with conn.transaction():`.
"""

import os
import re
import time

import numpy as np
import psycopg
from pgvector import HalfVector
from pgvector.psycopg import register_vector
from psycopg.types.json import Jsonb

from .normalize import normalize


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def section_norms(episode_title, section):
    """(heading_norm, text_norm) of a section, as the full-text index sees it."""
    return normalize(f"{episode_title or ''} | {section['title']}"), normalize(section["text"])


def utterance(seg):
    """(text, speaker_change) of a segment, its `>>` marks turned into the flag."""
    return re.sub(r"\s*>>\s*", " ", seg["text"]).strip(), int(seg["text"].startswith(">>"))


def connect(url=None):
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("set DATABASE_URL to the server's Postgres database")
    conn = psycopg.connect(url, autocommit=True)
    register_vector(conn)
    return conn


def get_info(conn, key):
    row = conn.execute("SELECT value FROM build_info WHERE key = %s", (key,)).fetchone()
    return row[0] if row else None


def set_info(conn, **values):
    for key, value in values.items():
        conn.execute(
            "INSERT INTO build_info (key, value) VALUES (%s, %s)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, Jsonb(value)))


def insert_episode(conn, built, vectors):
    """Add one episode from pipeline/episode.build_episode, with its docs' vectors
    (unit length, one row per doc that opens a section, in order). Call it in
    a transaction."""
    ep, sections = built["episode"], built["sections"]
    conn.execute("INSERT INTO channels (id, name, url) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
                 (ep["channel_id"], ep["channel"], ep["channel_url"]))
    conn.execute(
        "INSERT INTO episodes (id, channel_id, show, title, date, duration, url, description, chapters,"
        " transcript_source) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (ep["id"], ep["channel_id"], ep["show"], ep["title"], ep["date"], ep["duration"], ep["url"],
         ep["description"], Jsonb(ep["chapters"]), ep["transcript_source"]),
    )
    section_ids, seg_idx = [], 0
    for n, section in enumerate(sections, 1):
        segments = []
        for seg in section["segments"]:
            segments.append([seg_idx, seg["start"], seg["end"], *utterance(seg)])
            seg_idx += 1
        section_ids.append(conn.execute(
            "INSERT INTO sections (episode_id, idx, title, start_time, end_time, segments, heading_norm, text_norm)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (ep["id"], n, section["title"], section["start"], section["end"],
             Jsonb(segments) if segments else None, *section_norms(ep["title"], section)),
        ).fetchone()[0])

    docs = [d for d in built["docs"] if d["section"] is not None]
    if len(docs) != len(vectors):
        raise ValueError(f"{ep['id']}: {len(docs)} docs open a section, but {len(vectors)} vectors")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO docs (kind, episode_id, section_id, doc_hash, embedding) VALUES (%s, %s, %s, %s, %s)",
            [(d["kind"], d["episode_id"], section_ids[d["section"]], d["hash"],
              HalfVector(np.asarray(vectors[i], dtype=np.float32))) for i, d in enumerate(docs)],
        )


def delete_episode(conn, episode_id):
    """Remove an episode, with its sections and docs. True if it was there. Call it in a transaction."""
    return conn.execute("DELETE FROM episodes WHERE id = %s", (episode_id,)).rowcount > 0

