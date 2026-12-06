// The server's database: what the site reads, and what's needed to keep it up
// to date. Changes go through migrations: edit this file, then
// `pnpm db:generate`, and the deploy applies them (`pnpm db:migrate`).
//
// Written by pipeline/ingest.py and pipeline/worker.py, in plain SQL, and
// seeded once by pipeline/seed_pg.py. Episodes are added and deleted, never
// changed: a fixed one is deleted and added again, and deleting it deletes its
// sections and docs.

import { sql } from "drizzle-orm";
import {
  boolean,
  halfvec,
  index,
  integer,
  jsonb,
  pgTable,
  real,
  text,
  unique,
} from "drizzle-orm/pg-core";

export const DIMS = 1024;

export const channels = pgTable("channels", {
  id: text().primaryKey(),
  name: text(),
  url: text(),
});

export const episodes = pgTable(
  "episodes",
  {
    id: text().primaryKey(), // YouTube video id
    channelId: text("channel_id").references(() => channels.id),
    show: text(),
    title: text(),
    date: text(), // YYYY-MM-DD
    duration: real(),
    url: text(),
    description: text(),
    chapters: jsonb().$type<{ title: string; start: number; end: number }[]>(), // as on YouTube
    transcriptSource: text("transcript_source"), // 'human' or 'auto'; null without a transcript
  },
  (t) => [index("episodes_channel").on(t.channelId, t.date)],
);

// [idx, start, end, text, speaker_change]
export type StoredSegment = [number, number, number, string, number];

// Chapter-sized blocks of an episode: what's searched and read. heading_norm
// (episode title + section title) and text_norm are the same text after
// normalize(), for the BM25 index.
export const sections = pgTable(
  "sections",
  {
    id: integer().primaryKey().generatedByDefaultAsIdentity(),
    episodeId: text("episode_id")
      .notNull()
      .references(() => episodes.id, { onDelete: "cascade" }),
    idx: integer().notNull(), // 1-based position in the episode
    title: text(),
    startTime: real("start_time"),
    endTime: real("end_time"),
    segments: jsonb().$type<StoredSegment[]>(), // null without a transcript
    headingNorm: text("heading_norm"),
    textNorm: text("text_norm"),
  },
  (t) => [
    unique().on(t.episodeId, t.idx),
    // Words as normalize() left them, without stemming (see eval/postgres.py),
    // split at anything but a letter or digit, like words() in normalize.ts:
    // `#بودكاست_وجدان` is two words.
    index("sections_search").using(
      "paradedb",
      t.id,
      sql`(${t.headingNorm}::pdb.simple)`,
      sql`(${t.textNorm}::pdb.simple)`,
    ),
  ],
);

// The documents of pipeline/episode.py that open a section, with their bge-m3
// vectors. Searched by the Hamming distance of their sign bits (an HNSW
// index), and the best of those rescored with the full vectors.
export const docs = pgTable(
  "docs",
  {
    id: integer().primaryKey().generatedByDefaultAsIdentity(),
    kind: text().notNull(), // 'episode' or 'chapter'
    episodeId: text("episode_id")
      .notNull()
      .references(() => episodes.id, { onDelete: "cascade" }),
    sectionId: integer("section_id")
      .notNull()
      .references(() => sections.id, { onDelete: "cascade" }),
    docHash: text("doc_hash"),
    embedding: halfvec({ dimensions: DIMS }).notNull(), // unit length
  },
  (t) => [
    index("docs_episode").on(t.episodeId),
    // drizzle 0.45 has .op() only on columns, so the operator class goes in the expression.
    index("docs_bits").using(
      "hnsw",
      sql`(binary_quantize(${t.embedding})::bit(${sql.raw(String(DIMS))})) bit_hamming_ops`,
    ),
  ],
);

// Download state: what the downloader (on another machine) asks for before a run.
export const sources = pgTable("sources", {
  url: text().primaryKey(), // as written in sources.toml
  kind: text(), // 'channel' or 'playlist'
  status: text(), // 'backfilling', 'complete' or 'no_captions'
  captionsSeen: boolean("captions_seen").default(false),
  addedAt: text("added_at"),
  checkedAt: text("checked_at"),
  lastNewAt: text("last_new_at"),
});

export const videos = pgTable(
  "videos",
  {
    id: text().primaryKey(),
    source: text(),
    channelId: text("channel_id"),
    uploadDate: text("upload_date"), // YYYYMMDD
    status: text(), // 'queued' (in the inbox), 'built', 'failed', 'no_captions' or 'deleted'
    reason: text(),
    attempts: integer().default(0),
    firstSeen: text("first_seen"),
    updatedAt: text("updated_at"),
  },
  (t) => [index("videos_status").on(t.status)],
);

// Uploads waiting for pipeline/worker.py: an info.json's fields and caption tracks.
export const inbox = pgTable("inbox", {
  videoId: text("video_id").primaryKey(),
  source: text(),
  folder: text(), // where yt-dlp put it, which names playlists' shows
  info: jsonb(),
  captions: jsonb(), // by track name; null for metadata only
  receivedAt: text("received_at"),
  attempts: integer().default(0), // worker runs that failed on it
  error: text(),
});

// `model`, `published_at` (the last change to episodes).
export const buildInfo = pgTable("build_info", {
  key: text().primaryKey(),
  value: jsonb(),
});
