"""The pipeline's writes against the database's real schema.

    DATABASE_URL=... uv run python -m unittest discover tests

DATABASE_URL is a Postgres database the API's migrations have been applied to
(`pnpm --dir services/api db:migrate`); CI makes one. The tests add an
episode as an upload would (pipeline.ingest, then the worker's build and
publish, with made-up vectors in place of OpenRouter's), find it the way the
API searches, and delete it again. They catch a schema change the
pipeline's plain SQL hasn't followed.
"""

import json
import os
import unittest

import numpy as np

from pipeline import ingest, worker
from pipeline.serve_db import connect, delete_episode

DIMS = 1024
VIDEO = "testVideo01"
WORDS = "الاحتراق الوظيفي يبدا عندما يعمل الانسان ساعات طويلة دون راحة ولا تقدير".split()


def captions(minutes):
    """An auto-caption track (json3) of Arabic speech, a line every 3 s."""
    events = [
        {"tStartMs": i * 3000, "dDurationMs": 3000,
         "segs": [{"utf8": " ".join(WORDS[(i + j) % len(WORDS)] for j in range(6))}]}
        for i in range(minutes * 20)
    ]
    return {"events": events}


def upload():
    info = {
        "id": VIDEO, "channel_id": "UCtestChannel", "channel": "قناة الاختبار",
        "channel_url": "https://www.youtube.com/channel/UCtestChannel", "title": "حلقة عن العمل",
        "upload_date": "20260101", "webpage_url": f"https://www.youtube.com/watch?v={VIDEO}",
        "duration": 1200, "description": "وصف الحلقة",
        "chapters": [{"title": "البداية", "start_time": 0, "end_time": 600},
                     {"title": "الاحتراق الوظيفي", "start_time": 600, "end_time": 1200}],
    }
    return {"type": "video", "id": VIDEO, "source": None, "folder": "NA",
            "info": info, "captions": {"ar-orig": captions(20)}}


@unittest.skipUnless(os.environ.get("DATABASE_URL"), "needs DATABASE_URL")
class PublishTest(unittest.TestCase):
    def setUp(self):
        self.conn = connect()
        self.cleanup()

    def tearDown(self):
        self.cleanup()
        self.conn.close()

    def cleanup(self):
        with self.conn.transaction():
            delete_episode(self.conn, VIDEO)
            self.conn.execute("DELETE FROM inbox WHERE video_id = %s", (VIDEO,))
            self.conn.execute("DELETE FROM videos WHERE id = %s", (VIDEO,))

    def publish(self):
        counts, errors = ingest.add(self.conn, [json.dumps(upload(), ensure_ascii=False)])
        self.assertEqual((counts["video"], errors), (1, 0))
        rows = self.conn.execute(
            "SELECT video_id, folder, info, captions FROM inbox WHERE video_id = %s", (VIDEO,)).fetchall()
        built = worker.build_all(self.conn, rows)
        self.assertEqual(len(built), 1)
        n = sum(d["section"] is not None for d in built[0]["docs"])
        vectors = np.random.default_rng(0).standard_normal((n, DIMS)).astype(np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        replaced = worker.publish(self.conn, built, vectors)
        return n, vectors, replaced

    def count(self, table):
        return self.conn.execute(f"SELECT count(*) FROM {table} WHERE episode_id = %s", (VIDEO,)).fetchone()[0]

    def test_publish_search_replace_delete(self):
        n, vectors, replaced = self.publish()
        self.assertEqual(replaced, 0)
        self.assertEqual(self.conn.execute("SELECT status FROM videos WHERE id = %s", (VIDEO,)).fetchone(),
                         ("built",))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM inbox WHERE video_id = %s",
                                           (VIDEO,)).fetchone()[0], 0)
        sections, docs = self.count("sections"), self.count("docs")
        self.assertGreater(sections, 1)
        self.assertEqual(docs, n)

        # As the API searches: every word, by BM25, and the nearest docs by sign bits.
        found = self.conn.execute(
            "SELECT DISTINCT episode_id FROM sections"
            " WHERE text_norm ||| %s AND text_norm ||| %s AND episode_id = %s",
            ("الاحتراق", "الوظيفي", VIDEO)).fetchall()
        self.assertEqual(found, [(VIDEO,)])
        q = "[" + ",".join(map(str, vectors[0])) + "]"
        nearest = self.conn.execute(
            "SELECT episode_id FROM docs ORDER BY binary_quantize(embedding)::bit(1024)"
            " <~> binary_quantize(%s::halfvec(1024))::bit(1024) LIMIT 1", (q,)).fetchone()
        self.assertEqual(nearest, (VIDEO,))

        # An upload of a published episode replaces it.
        _, _, replaced = self.publish()
        self.assertEqual(replaced, 1)
        self.assertEqual((self.count("sections"), self.count("docs")), (sections, docs))

        # Deleting the episode deletes its sections and docs.
        with self.conn.transaction():
            self.assertTrue(delete_episode(self.conn, VIDEO))
        self.assertEqual((self.count("sections"), self.count("docs")), (0, 0))

    def test_plan_lists_sources_and_videos(self):
        plan = ingest.plan(self.conn, [{"url": "https://www.youtube.com/@test", "kind": "channel"}])
        self.assertEqual([s["url"] for s in plan["sources"]], ["https://www.youtube.com/@test"])
        self.assertIn("waiting", plan["inbox"])
        self.conn.execute("DELETE FROM sources WHERE url = %s", ("https://www.youtube.com/@test",))


if __name__ == "__main__":
    unittest.main()
