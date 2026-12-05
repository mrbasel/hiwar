"""Keyword search in Postgres, to compare with SQLite's FTS5 (methods.bm25).

    uv run python -m eval.postgres load [--db PATH]

copies podcasts.db's sections into the Postgres at PG_URL (default: a local
ParadeDB container, see below) and indexes them two ways:

sections_idx   a ParadeDB (pg_search) BM25 index over heading_norm and
               text_norm, each as is (unicode_words) and stemmed with the
               Snowball Arabic stemmer (the *_stem aliases)
sections_tsv   Postgres's own full-text search: a GIN index over a weighted
               tsvector, heading A and text B, with the 'simple' config

Run ParadeDB with:

    docker run -d --name hiwar-pg -e POSTGRES_PASSWORD=hiwar -e POSTGRES_DB=hiwar \\
      -p 127.0.0.1:5433:5432 -v hiwar-pg:/var/lib/postgresql paradedb/paradedb:latest

The methods below match like methods.bm25: every query word must be in the
heading or the text, and the heading weighs HEADING_WEIGHT times the text.
"""

import argparse
import os
import sqlite3
import time
from functools import cache

from pipeline.normalize import normalize
from . import methods  # imports this module; use its names at call time

PG_URL = os.environ.get("PG_URL", "postgresql://postgres:hiwar@127.0.0.1:5433/hiwar")

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS pg_search;
DROP TABLE IF EXISTS sections;
CREATE TABLE sections (
    id INTEGER PRIMARY KEY,
    episode_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    start_time REAL,
    end_time REAL,
    heading_norm TEXT,
    text_norm TEXT
);
"""

INDEXES = f"""
CREATE INDEX sections_idx ON sections USING paradedb (
    id,
    heading_norm,
    text_norm,
    (heading_norm::pdb.unicode_words('stemmer=arabic', 'alias=heading_stem')),
    (text_norm::pdb.unicode_words('stemmer=arabic', 'alias=text_stem'))
);
ALTER TABLE sections ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('simple', coalesce(heading_norm, '')), 'A')
    || setweight(to_tsvector('simple', coalesce(text_norm, '')), 'B')
) STORED;
CREATE INDEX sections_tsv ON sections USING gin (tsv);
ANALYZE sections;
"""


@cache
def connect():
    import psycopg  # only the eval needs it

    return psycopg.connect(PG_URL, autocommit=True)


def load(db):
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    pg = connect()
    started = time.perf_counter()
    pg.execute(SCHEMA)
    rows = src.execute(
        "SELECT id, episode_id, idx, start_time, end_time, heading_norm, text_norm FROM sections ORDER BY id")
    with pg.cursor().copy(
        "COPY sections (id, episode_id, idx, start_time, end_time, heading_norm, text_norm) FROM STDIN"
    ) as copy:
        for n, row in enumerate(rows, 1):
            copy.write_row(row)
            if n % 20000 == 0:
                print(f"copied {n} sections")
    print(f"copied in {time.perf_counter() - started:.0f} s; indexing")
    for statement in INDEXES.split(";"):
        if statement.strip():
            t = time.perf_counter()
            pg.execute(statement)
            print(f"{statement.split('(')[0].strip()}: {time.perf_counter() - t:.0f} s")
    sizes = pg.execute(
        """SELECT pg_size_pretty(pg_table_size('sections')),
                  pg_size_pretty(pg_relation_size('sections_idx')),
                  pg_size_pretty(pg_relation_size('sections_tsv'))""").fetchone()
    print("table {}, sections_idx {}, sections_tsv {}".format(*sizes))


def terms(query):
    return list(dict.fromkeys(methods.WORD.findall(normalize(query))))


def results(rows):
    return [
        {"episode_id": e, "idx": i, "start": s, "end": t, "score": round(sc, 4)}
        for e, i, s, t, sc in rows
    ]


def paradedb(query, k, heading, text):
    """Every term in `heading` or `text` (index fields or aliases), by BM25."""
    words = terms(query)
    if not words:
        return []
    each = (f"(heading_norm{heading} ||| %s::pdb.boost({methods.HEADING_WEIGHT})"
            f" OR text_norm{text} ||| %s::pdb.boost({methods.TEXT_WEIGHT}))")
    rows = connect().execute(
        f"""SELECT episode_id, idx, start_time, end_time, pdb.score(id) AS score
            FROM sections
            WHERE {" AND ".join([each] * len(words))}
            ORDER BY score DESC, id
            LIMIT %s""",
        [w for word in words for w in (word, word)] + [k],
    ).fetchall()
    return results(rows)


def pg_bm25(conn, query, k):
    """ParadeDB BM25 over the same words as FTS5."""
    return paradedb(query, k, "", "")


def pg_bm25_stem(conn, query, k):
    """ParadeDB BM25 over words cut to their stems by the Snowball Arabic stemmer."""
    return paradedb(query, k, "::pdb.alias('heading_stem')", "::pdb.alias('text_stem')")


def pg_tsvector(conn, query, k):
    """Postgres's built-in full-text search, ranked by ts_rank (not BM25)."""
    words = terms(query)
    if not words:
        return []
    rows = connect().execute(
        """SELECT episode_id, idx, start_time, end_time, ts_rank(%s, tsv, q, 1) AS score
           FROM sections, to_tsquery('simple', %s) q
           WHERE tsv @@ q
           ORDER BY score DESC, id
           LIMIT %s""",
        # ts_rank's weights for D, C, B (text) and A (heading)
        (f"{{0, 0, {methods.TEXT_WEIGHT / methods.HEADING_WEIGHT}, 1}}", " & ".join(words), k),
    ).fetchall()
    return results(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["load"])
    parser.add_argument("--db", default="podcasts.db")
    args = parser.parse_args()
    load(args.db)


if __name__ == "__main__":
    main()
