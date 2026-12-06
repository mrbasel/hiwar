"""Seed the server's Postgres database from its SQLite one.

    uv run python -m pipeline.seed_pg --db rawi.db [--replace]

DATABASE_URL names the Postgres database. Its schema comes from the API's
migrations (services/api/src/db/schema.ts; `pnpm db:migrate`), and it must
have no episodes, unless --replace, which empties every table first. As that
happens in the same transaction, the old rows take their disk space until it
commits: --replace needs room for both.
Everything is copied as it is, ids included, except what SQLite kept in
another form:

- a section's segments: zlib-compressed JSON there, JSONB here
- the text the full-text index sees: SQLite's index doesn't keep it, so it's
  built again from the episode and section titles and the segments, as
  pipeline/worker.py builds it for a new episode
- the vectors: SQLite kept them quantized (int8 with a scale), and they come
  back as int8 * scale, made unit length again. That's what the site
  rescored with, within 0.9998 cosine of the originals.

The search indexes are dropped while the rows go in and built again from
their definitions after, which is faster than one row at a time. Stop the
worker first, so the SQLite database doesn't change midway.
"""

import argparse
import json
import os
import sqlite3
import time
import zlib

import numpy as np
import psycopg
from pgvector import HalfVector
from pgvector.psycopg import register_vector

from .db import section_norms
from .sections import section_text

TABLES = ["build_info", "inbox", "videos", "sources", "docs", "sections", "episodes", "channels"]
# Built after the copy; the rest are small, or back a constraint.
DEFERRED_INDEXES = ["sections_search", "docs_bits"]


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def unpack(blob):
    return json.loads(zlib.decompress(blob)) if blob is not None else None


def copy(pg, src, table, columns, query, row=lambda r: r):
    started, n = time.perf_counter(), 0
    with pg.cursor().copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as out:
        for r in src.execute(query):
            out.write_row(row(r))
            n += 1
    log(f"{table}: {n} rows in {time.perf_counter() - started:.0f} s")
    return n


def section_row(r):
    """A sections row, its text for the index built as pipeline/worker.py builds it."""
    id_, episode_id, idx, title, start, end, blob, episode_title = r
    segments = unpack(blob)
    text = section_text([{"text": (">> " if sc else "") + t} for _, _, _, t, sc in segments or []])
    heading_norm, text_norm = section_norms(episode_title, {"title": title, "text": text})
    return (id_, episode_id, idx, title, start, end,
            json.dumps(segments, ensure_ascii=False) if segments else None, heading_norm, text_norm)


def doc_row(r):
    id_, kind, episode_id, section_id, doc_hash, int8, scale = r
    vector = np.frombuffer(int8, dtype=np.int8).astype(np.float32) * scale
    return id_, kind, episode_id, section_id, doc_hash, HalfVector(vector / np.linalg.norm(vector))


def seed(src, pg, replace):
    if not pg.execute("SELECT to_regclass('episodes') IS NOT NULL").fetchone()[0]:
        raise SystemExit("no tables in the Postgres database: run the API's migrations first (pnpm db:migrate)")
    if replace:
        pg.execute(f"TRUNCATE {', '.join(TABLES)}")
    elif pg.execute("SELECT EXISTS (SELECT 1 FROM episodes)").fetchone()[0]:
        raise SystemExit("the Postgres database already has episodes; --replace empties it")
    register_vector(pg)
    indexes = [row[0] for row in pg.execute(
        "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexname = ANY(%s)", (DEFERRED_INDEXES,))]
    if len(indexes) != len(DEFERRED_INDEXES):
        raise SystemExit(f"expected the indexes {', '.join(DEFERRED_INDEXES)}; are the migrations up to date?")
    for name in DEFERRED_INDEXES:
        pg.execute(f"DROP INDEX {name}")

    copy(pg, src, "channels", ["id", "name", "url"], "SELECT id, name, url FROM channels")
    copy(pg, src, "episodes",
         ["id", "channel_id", "show", "title", "date", "duration", "url", "description", "chapters",
          "transcript_source"],
         "SELECT id, channel_id, show, title, date, duration, url, description, chapters, transcript_source"
         " FROM episodes")
    copy(pg, src, "sections",
         ["id", "episode_id", "idx", "title", "start_time", "end_time", "segments", "heading_norm", "text_norm"],
         "SELECT s.id, s.episode_id, s.idx, s.title, s.start_time, s.end_time, s.segments, e.title"
         " FROM sections s JOIN episodes e ON e.id = s.episode_id",
         section_row)
    with pg.cursor().copy(
        "COPY docs (id, kind, episode_id, section_id, doc_hash, embedding) FROM STDIN WITH (FORMAT BINARY)"
    ) as out:
        out.set_types(["integer", "text", "text", "integer", "text", "halfvec"])
        started, n = time.perf_counter(), 0
        for r in src.execute("SELECT id, kind, episode_id, section_id, doc_hash, int8, scale FROM vectors"):
            out.write_row(doc_row(r))
            n += 1
    log(f"docs: {n} rows in {time.perf_counter() - started:.0f} s")
    copy(pg, src, "sources", ["url", "kind", "status", "captions_seen", "added_at", "checked_at", "last_new_at"],
         "SELECT url, kind, status, captions_seen, added_at, checked_at, last_new_at FROM sources",
         lambda r: (*r[:3], bool(r[3]), *r[4:]))
    copy(pg, src, "videos",
         ["id", "source", "channel_id", "upload_date", "status", "reason", "attempts", "first_seen", "updated_at"],
         "SELECT id, source, channel_id, upload_date, status, reason, attempts, first_seen, updated_at FROM videos")
    copy(pg, src, "inbox", ["video_id", "source", "folder", "info", "captions", "received_at", "attempts", "error"],
         "SELECT video_id, source, folder, info, captions, received_at, attempts, error FROM inbox",
         lambda r: (*r[:3], *(json.dumps(unpack(b), ensure_ascii=False) if b else None for b in r[3:5]), *r[5:]))
    copy(pg, src, "build_info", ["key", "value"], "SELECT key, value FROM build_info")

    for table in ("sections", "docs"):
        pg.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), (SELECT max(id) FROM {table}))")
    for statement in indexes:
        started = time.perf_counter()
        pg.execute(statement)
        log(f"{statement.split(' ON ')[0]}: {time.perf_counter() - started:.0f} s")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.environ.get("DB_PATH", "rawi.db"), help="the SQLite database")
    parser.add_argument("--replace", action="store_true", help="drop the Postgres tables first")
    args = parser.parse_args()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("set DATABASE_URL to the Postgres database to seed")

    src = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    started = time.time()
    with psycopg.connect(url) as pg:  # one transaction: all or nothing
        seed(src, pg, args.replace)
    log(f"seeded in {time.time() - started:.0f} s")
    # Outside the transaction, as VACUUM must be. Marks the new rows as visible
    # to all, which searches would otherwise do bit by bit, slowly, writing
    # the pages back as they go; and gathers the planner's statistics.
    started = time.time()
    with psycopg.connect(url, autocommit=True) as pg:
        pg.execute("VACUUM (ANALYZE)")
    log(f"vacuumed in {time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
