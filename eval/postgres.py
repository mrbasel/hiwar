"""Search methods over the server's Postgres database (services/api/src/db/schema.ts).

Make one from the server's SQLite database, at PG_URL (default: a local
ParadeDB container):

    docker run -d --name hiwar-pg -e POSTGRES_PASSWORD=hiwar -e POSTGRES_DB=hiwar \\
      -p 127.0.0.1:5433:5432 -v hiwar-pg:/var/lib/postgresql paradedb/paradedb:latest
    export DATABASE_URL=postgresql://postgres:hiwar@127.0.0.1:5433/hiwar
    pnpm --dir services/api db:migrate
    uv run python -m pipeline.seed_pg --db rawi.db

pg_bm25 matches like methods.bm25: every query word must be in the heading or
the text, and the heading weighs HEADING_WEIGHT times the text. pg_semantic
searches as semantic_bge_m3_quantized does: the docs nearest by the Hamming
distance of their sign bits, through the HNSW index, rescored with the full
vectors.

The runs of pg_bm25_stem (the Snowball Arabic stemmer) and pg_tsvector
(Postgres's own full-text search, ranked by ts_rank) came from indexes this
schema doesn't have.
"""

import os
from functools import cache

from pipeline.normalize import normalize
from . import methods, semantic  # methods imports this module; use its names at call time

PG_URL = os.environ.get("PG_URL", "postgresql://postgres:hiwar@127.0.0.1:5433/hiwar")
MODEL = "baai/bge-m3"
# Docs rescored with the full vectors, out of the nearest by sign bits, as
# RESCORED in services/api/src/db/queries.ts.
RESCORED = 400


@cache
def connect():
    import psycopg
    from pgvector.psycopg import register_vector

    conn = psycopg.connect(PG_URL, autocommit=True)
    register_vector(conn)
    # Past ef_search, keep walking the graph until there are enough candidates.
    conn.execute("SET hnsw.ef_search = 200")
    conn.execute("SET hnsw.iterative_scan = relaxed_order")
    return conn


def results(rows):
    return [
        {"episode_id": e, "idx": i, "start": s, "end": t, "score": round(sc, 4)}
        for e, i, s, t, sc in rows
    ]


def pg_bm25(conn, query, k):
    """ParadeDB BM25 over the same words as FTS5."""
    words = list(dict.fromkeys(methods.WORD.findall(normalize(query))))
    if not words:
        return []
    each = (f"(heading_norm ||| %s::pdb.boost({methods.HEADING_WEIGHT})"
            f" OR text_norm ||| %s::pdb.boost({methods.TEXT_WEIGHT}))")
    rows = connect().execute(
        f"""SELECT episode_id, idx, start_time, end_time, pdb.score(id) AS score
            FROM sections
            WHERE {" AND ".join([each] * len(words))}
            ORDER BY score DESC, id
            LIMIT %s""",
        [w for word in words for w in (word, word)] + [k],
    ).fetchall()
    return results(rows)


def nearest(query, k, rescored):
    from pgvector import HalfVector

    q = HalfVector(semantic.embed_query(MODEL, query))
    rows = connect().execute(
        """WITH candidates AS MATERIALIZED (
               SELECT section_id, embedding FROM docs
               ORDER BY binary_quantize(embedding)::bit(1024) <~> binary_quantize(%(q)s)::bit(1024)
               LIMIT %(rescored)s)
           SELECT s.episode_id, s.idx, s.start_time, s.end_time, max(-(c.embedding <#> %(q)s)) AS score
           FROM candidates c JOIN sections s ON s.id = c.section_id
           GROUP BY s.id ORDER BY score DESC, s.id
           LIMIT %(k)s""",
        {"q": q, "rescored": rescored, "k": k},
    ).fetchall()
    return results(rows)


def pg_semantic(conn, query, k):
    """Sign bits through the HNSW index, the best RESCORED rescored with the full vectors."""
    return nearest(query, k, RESCORED)


def pg_semantic_4k(conn, query, k):
    """pg_semantic rescoring 4000, as many as the site does at least."""
    return nearest(query, k, 4000)


def pg_hybrid(conn, query, k):
    """pg_bm25 and pg_semantic, fused with RRF."""
    return methods.rrf([pg_bm25(conn, query, methods.RRF_DEPTH), pg_semantic(conn, query, methods.RRF_DEPTH)], k)
