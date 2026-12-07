"""Downloading, the steps of one run of the downloader (pipeline/fetch.py).

1. `sync_sources`, `scan_data`: adds new entries of sources.toml to `sources`
   as 'backfilling', and records any info.json in data/ that the local state
   doesn't know about yet.
2. `retry_failed`: retries caption downloads that failed in earlier runs (up
   to MAX_ATTEMPTS).
3. `download_all`: downloads each source, playlists first so a show that's
   also on a listed channel lands in its own folder:
   - backfilling: every video. A run that gets through the whole list marks
     the source 'complete'. If its first PROBE new videos all lack Arabic
     captions, it's marked 'no_captions', their files are deleted, and it's
     left alone from then on.
   - complete: a channel's newest RECENT videos, or all of them if it wasn't
     checked for FULL_CHECK_DAYS; a playlist (usually oldest first) in full.
   Sources with `enabled = false` are skipped.
   On a rate limit or bot check, downloading stops; the next run picks up.
4. `fetch_metadata`: fetches metadata (info.json only, no captions) for videos
   known to have no captions and none on disk, METADATA_PER_RUN per run: their
   titles and chapters are worth searching even without a transcript. A video
   that has gained captions since is fetched like a failed one on the next run.

yt-dlp output is appended to <log_dir>/<source>.log.
"""

import os
import sys
import tempfile
import time
import tomllib
from collections import Counter
from functools import partial
from pathlib import Path

from . import db
from .download import classify, download_source, fetch_tracks, run, video_id

RECENT = 50
FULL_CHECK_DAYS = 7
PROBE = 40
MAX_ATTEMPTS = 5
METADATA_PER_RUN = 300  # YouTube rate-limits at ~330 extractions per session; resumes next run


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", file=sys.stderr, flush=True)


SOURCE_KEYS = {"url", "name", "group", "notes", "enabled", "folder"}


def read_sources(path):
    """The enabled sources in sources.toml, playlists first, each with its `kind` added."""
    with open(path, "rb") as f:
        entries = tomllib.load(f).get("source", [])
    sources, seen = [], set()
    for n, entry in enumerate(entries, 1):
        if unknown := set(entry) - SOURCE_KEYS:
            sys.exit(f"{path}: source {n} has unknown keys: {', '.join(sorted(unknown))}")
        if "url" not in entry:
            sys.exit(f"{path}: source {n} has no url")
        url = entry["url"].strip().rstrip("/")
        if url in seen:
            sys.exit(f"{path}: {url} is listed twice")
        seen.add(url)
        if entry.get("enabled", True):
            sources.append({**entry, "url": url, "kind": "playlist" if "list=" in url else "channel"})
    return sorted(sources, key=lambda s: s["kind"] != "playlist")


def label(url):
    return url.split("list=", 1)[1].split("&")[0] if "list=" in url else url.rsplit("/", 1)[-1]


def sync_sources(conn, sources):
    added = 0
    for src in sources:
        added += conn.execute(
            "INSERT OR IGNORE INTO sources (url, kind, status, added_at) VALUES (?, ?, 'backfilling', ?)",
            (src["url"], src["kind"], db.now()),
        ).rowcount
    conn.commit()
    if added:
        log(f"{added} new sources in sources.toml")


def scan_data(conn, data_dir, pool):
    """Record the info.json files in data/ that aren't in `videos` (all of them, into a new DB)."""
    known = {row[0] for row in conn.execute("SELECT id FROM videos")}
    paths = [p for p in sorted(data_dir.glob("*/*.info.json")) if video_id(p) not in known]
    if not paths:
        return []
    log(f"recording {len(paths)} info.json files from {data_dir} ...")
    counts, errors = Counter(), []
    for path, video in zip(paths, pool.imap(partial(classify, data_dir=data_dir), paths, chunksize=16)):
        if video is None:
            errors.append(f"{path}: unreadable info.json")
        elif video["id"] not in known:  # the same video can be in two folders
            known.add(video["id"])
            db.save_video(conn, video)
            counts[video["status"]] += 1
    conn.commit()
    log("  " + ", ".join(f"{n} {status}" for status, n in sorted(counts.items())))
    return errors


def write_archive(conn, path):
    """yt-dlp download archive with every video in the database."""
    with open(path, "w") as f:
        for (vid,) in conn.execute("SELECT id FROM videos"):
            f.write(f"youtube {vid}\n")


def finish_video(conn, video, source, log_file):
    """Fetch missing caption tracks of a just-downloaded video and save it. True if rate-limited."""
    blocked = False
    info_path = Path(video["base"] + ".info.json")
    if video["status"] == "failed":
        blocked = fetch_tracks(info_path, video["missing"], video["url"], log_file).blocked
        video = classify(info_path, Path(video["data_dir"])) or video
    db.save_video(conn, video, source)
    return video["status"], blocked


def record(conn, paths, data_dir, source, log_file, blocked):
    """Save the videos yt-dlp just wrote. Returns (status counts, rate-limited)."""
    counts = Counter()
    for path in paths:
        video = classify(path, data_dir)
        if video is None:  # cut off mid-write; not in the archive, so it's fetched again
            continue
        video["base"] = str(path)[: -len(".info.json")]
        video["data_dir"] = str(data_dir)
        if blocked and video["status"] == "failed":
            db.save_video(conn, video, source)  # retried next run
            status = "failed"
        else:
            status, hit = finish_video(conn, video, source, log_file)
            blocked = blocked or hit
        counts[status] += 1
        if status == "downloaded":
            conn.execute("UPDATE sources SET captions_seen = 1 WHERE url = ?", (source,))
    conn.commit()
    return counts, blocked


def retry_failed(conn, data_dir, log_dir):
    """Fetch caption tracks that failed before. True if rate-limited."""
    rows = conn.execute(
        "SELECT id, path, attempts FROM videos WHERE status = 'failed' AND path IS NOT NULL AND attempts < ?",
        (MAX_ATTEMPTS,),
    ).fetchall()
    if not rows:
        return False
    log(f"retrying captions of {len(rows)} videos")
    counts = Counter()
    with open(log_dir / "_retries.log", "a") as f:
        f.write(f"\n=== {db.now()}\n")
        for vid, path, attempts in rows:
            info_path = data_dir / f"{path}.info.json"
            video = classify(info_path, data_dir)
            if video is None:
                counts["unreadable"] += 1
                continue
            blocked = False
            if video["status"] == "failed":
                blocked = fetch_tracks(info_path, video["missing"], video["url"], f).blocked
                video = classify(info_path, data_dir) or video
            attempts += 1
            if video["status"] == "failed" and attempts >= MAX_ATTEMPTS and video["have"]:
                # Build from the track we have rather than not at all.
                video["status"], video["reason"] = "downloaded", f"gave up on {', '.join(video['missing'])}"
            db.save_video(conn, video)
            conn.execute("UPDATE videos SET attempts = ? WHERE id = ?", (attempts, vid))
            conn.commit()
            counts[video["status"]] += 1
            if blocked:
                log("  rate-limited; stopping downloads, the next run continues")
                return True
    log("  " + ", ".join(f"{n} {status}" for status, n in sorted(counts.items())))
    return False


def fetch_metadata(conn, data_dir, log_dir, limit=METADATA_PER_RUN):
    """Fetch info.json only for videos with no captions. True if rate-limited.

    Sources dropped as 'no_captions' are left out, like their downloads: they
    were likely not Arabic podcasts. Each video is tried up to MAX_ATTEMPTS
    times, so ones that are gone don't block the queue.
    """
    ids = [vid for (vid,) in conn.execute(
        "SELECT v.id FROM videos v LEFT JOIN sources s ON s.url = v.source"
        " WHERE v.status = 'no_captions' AND v.path IS NULL"
        " AND coalesce(s.status, '') != 'no_captions' AND v.attempts < ?"
        " ORDER BY v.upload_date LIMIT ?",
        (MAX_ATTEMPTS, limit),
    )]
    if not ids:
        return False
    log(f"fetching metadata of {len(ids)} videos without captions")
    fd, batch = tempfile.mkstemp(prefix="podcasts-metadata-", suffix=".txt")
    with os.fdopen(fd, "w") as f:
        f.writelines(f"https://www.youtube.com/watch?v={vid}\n" for vid in ids)
    counts = Counter()
    try:
        with open(log_dir / "_metadata.log", "a") as f:
            f.write(f"\n=== {db.now()}\n")
            result = run([
                "--write-info-json", "--no-write-playlist-metafiles",
                # Same layout as downloaded videos, so folders don't split in two.
                "-o", f"{data_dir}/%(channel)s/%(upload_date)s_%(id)s.%(ext)s",
                # No archive: every one of these ids is already in it.
                "--batch-file", batch,
                # Nothing is downloaded, so don't wait between videos.
                "--sleep-interval", "1", "--max-sleep-interval", "3",
            ], f)
    finally:
        os.unlink(batch)
    for path in result.written:
        video = classify(path, data_dir)
        if video is None:  # cut off mid-write; not recorded, so tried again
            continue
        db.save_video(conn, video)
        counts[video["status"]] += 1
    if not result.blocked:  # a killed batch never reached most of these
        conn.executemany("UPDATE videos SET attempts = attempts + 1 WHERE id = ?", [(v,) for v in ids])
    conn.commit()
    log("  " + ", ".join(f"{n} {status}" for status, n in sorted(counts.items())))
    if result.blocked:
        log("  rate-limited while fetching metadata; the next run continues")
    return result.blocked


def download_all(conn, sources, data_dir, log_dir, only=None, after_source=None):
    """Download every source in turn, calling after_source() after each one.
    Returns (rate-limited, errors)."""
    errors = []
    fd, archive = tempfile.mkstemp(prefix="podcasts-archive-", suffix=".txt")
    os.close(fd)
    try:
        for src in sources:
            url, kind = src["url"], src["kind"]
            if only and url != only:
                continue
            status, captions_seen, checked_at = conn.execute(
                "SELECT status, captions_seen, checked_at FROM sources WHERE url = ?", (url,)
            ).fetchone()
            if status == "no_captions":
                continue
            stale = not checked_at or time.time() - time.mktime(
                time.strptime(checked_at, "%Y-%m-%d %H:%M:%S")) > FULL_CHECK_DAYS * 86400
            full = status == "backfilling" or kind == "playlist" or stale
            write_archive(conn, archive)
            name = src.get("name") or label(url)
            with open(log_dir / f"{label(url)}.log", "a") as f:
                f.write(f"\n=== {db.now()} {'all videos' if full else f'newest {RECENT}'}\n")
                f.flush()
                run = download_source(url, kind, data_dir, archive, f, folder=src.get("folder"),
                                      recent=None if full else RECENT,
                                      probe=None if captions_seen else PROBE)
                counts, blocked = record(conn, run.written, data_dir, url, f, run.blocked)

            notes = []
            if run.no_captions:
                # Likely not an Arabic podcast: don't add its videos by title either.
                for path in run.written:
                    path.unlink(missing_ok=True)
                conn.execute("UPDATE videos SET path = NULL WHERE source = ? AND status = 'no_captions'", (url,))
                conn.execute("UPDATE sources SET status = 'no_captions' WHERE url = ?", (url,))
                notes.append(f"first {PROBE} new videos have no Arabic captions; skipping this source from now on")
            elif not blocked and not run.listing_failed:
                conn.execute("UPDATE sources SET checked_at = ? WHERE url = ?", (db.now(), url))
                if status == "backfilling":
                    conn.execute("UPDATE sources SET status = 'complete' WHERE url = ?", (url,))
                    notes.append("backfill complete")
            if run.listing_failed:
                errors.append(f"{url}: couldn't list its videos (see {log_dir / label(url)}.log)")
                notes.append("couldn't list videos")
            if counts["downloaded"] or counts["failed"]:
                conn.execute("UPDATE sources SET last_new_at = ? WHERE url = ?", (db.now(), url))
            conn.commit()
            new = sum(counts.values())
            if new or notes or blocked:
                detail = ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
                log(f"{name}: {new} new" + (f" ({detail})" if new else "")
                    + "".join(f"; {note}" for note in notes))
            if after_source:
                after_source()
            if blocked:
                log(f"rate-limited on {name}; stopping downloads, the next run continues from here")
                return True, errors
    finally:
        os.unlink(archive)
    return False, errors
