"""The downloader's local state (state.db, see pipeline/fetch.py), in SQLite.

sources   channels and playlists from sources.toml, with their download status
videos    every video looked at and what happened to it; the download archive
          (videos here are never fetched again)

The server's copy of both, which this is brought in line with each run, is in
Postgres (services/api/src/db/schema.ts). The schema is created on open, so an
empty file becomes a new database.
"""

import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    url TEXT PRIMARY KEY,              -- as written in sources.toml
    kind TEXT,                         -- 'channel' (its Videos tab) or 'playlist'
    status TEXT,                       -- 'backfilling', 'complete' or 'no_captions'
    captions_seen INTEGER DEFAULT 0,   -- 1 once a video with Arabic captions came from it
    added_at TEXT,
    checked_at TEXT,                   -- last run that listed it without a rate limit
    last_new_at TEXT                   -- last run that found a new video
);

CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,               -- YouTube video id
    source TEXT,                       -- sources.url it was downloaded from; NULL if found in data/
    channel_id TEXT,
    path TEXT,                         -- data/-relative path without extension; NULL once deleted
    upload_date TEXT,                  -- YYYYMMDD
    status TEXT,                       -- 'downloaded', 'failed', 'no_captions', 'built' or 'skipped' (by old builds)
    reason TEXT,                       -- which track failed, or why it was built without a transcript
    attempts INTEGER DEFAULT 0,        -- caption downloads retried after failing
    first_seen TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS videos_status ON videos(status);
CREATE INDEX IF NOT EXISTS videos_channel ON videos(channel_id);
"""


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def connect(path):
    conn = sqlite3.connect(path, timeout=60)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.executescript(SCHEMA)
    return conn


def save_video(conn, video, source=None):
    """Insert or update one video from `download.classify()` (path relative to data/)."""
    t = now()
    conn.execute(
        "INSERT INTO videos (id, source, channel_id, path, upload_date, status, reason, first_seen, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (id) DO UPDATE SET source = coalesce(excluded.source, source),"
        " channel_id = excluded.channel_id, path = excluded.path, upload_date = excluded.upload_date,"
        " status = excluded.status, reason = excluded.reason, updated_at = excluded.updated_at",
        (video["id"], source, video["channel_id"], video["path"], video["upload_date"],
         video["status"], video.get("reason"), t, t),
    )
