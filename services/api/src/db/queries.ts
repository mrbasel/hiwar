import { and, asc, count, desc, eq, gte, inArray, lte, sql, type SQL, type SQLWrapper } from "drizzle-orm";
import { db } from "./connection.js";
import { buildInfo, channels, DIMS, docs, episodes, sections, type StoredSegment } from "./schema.js";

// BM25 weights: heading, transcript.
const HEADING_WEIGHT = 3;
const TEXT_WEIGHT = 1;
// Docs rescored with their full vectors, out of the nearest by sign bits:
// more finds more of the exact top docs, slower. 1000 found the same results
// as 4000 in eval/postgres.py.
const RESCORED = 1000;

export interface Hit {
  id: number;
  idx: number;
  title: string | null;
  start_time: number;
  end_time: number;
  episode_id: string;
  episode_title: string | null;
  show: string;
  date: string;
  url: string;
  duration: number | null;
  description: string | null;
  transcript_source: string | null;
  score: number;
}

export interface Segment {
  idx: number;
  start_time: number;
  end_time: number;
  text: string;
  speaker_change: boolean;
}

const hitColumns = {
  id: sections.id,
  idx: sections.idx,
  title: sections.title,
  start_time: sections.startTime,
  end_time: sections.endTime,
  episode_id: episodes.id,
  episode_title: episodes.title,
  show: episodes.show,
  date: episodes.date,
  url: episodes.url,
  duration: episodes.duration,
  description: episodes.description,
  transcript_source: episodes.transcriptSource,
};

export interface Scope {
  shows: string[];
  startDate?: string;
  endDate?: string;
}

// Sections of episodes in the scope; undefined if it's everything.
function inScope(episodeId: SQLWrapper, scope: Scope): SQL | undefined {
  const where = and(
    scope.shows.length ? inArray(episodes.channelId, scope.shows) : undefined,
    scope.startDate ? gte(episodes.date, scope.startDate) : undefined,
    scope.endDate ? lte(episodes.date, scope.endDate) : undefined,
  );
  return where && sql`${episodeId} IN (SELECT ${episodes.id} FROM ${episodes} WHERE ${where})`;
}

// Every term in the heading or the text (pg_search), the heading weighing more.
function matching(terms: string[], scope: Scope): SQL {
  const each = terms.map(
    (t) => sql`(${sections.headingNorm} ||| ${t}::pdb.boost(${sql.raw(String(HEADING_WEIGHT))})
      OR ${sections.textNorm} ||| ${t}::pdb.boost(${sql.raw(String(TEXT_WEIGHT))}))`,
  );
  return and(...each, inScope(sections.episodeId, scope))!;
}

const bm25 = sql<number>`pdb.score(${sections.id})`;

// A page of episodes matching every term, each ranked by its best section,
// with their matching sections best first, and how many episodes match in
// all. The terms are matched once, for all three.
export async function bm25Page(
  terms: string[],
  scope: Scope,
  limit: number,
  offset: number,
): Promise<{ total: number; hits: Hit[] }> {
  const rows = (await db.execute(sql`
    WITH matches AS MATERIALIZED (
      SELECT ${sections.id} AS id, ${sections.episodeId} AS episode_id, ${bm25} AS score
      FROM ${sections} WHERE ${matching(terms, scope)}),
    ranked AS (
      SELECT episode_id, max(score) AS best, count(*) OVER () AS total
      FROM matches GROUP BY episode_id),
    page AS (
      SELECT * FROM ranked ORDER BY best DESC, episode_id LIMIT ${limit} OFFSET ${offset})
    SELECT s.id, s.idx, s.title, s.start_time, s.end_time, e.id AS episode_id, e.title AS episode_title,
      e.show, e.date, e.url, e.duration, e.description, e.transcript_source, m.score,
      coalesce((SELECT total FROM ranked LIMIT 1), 0)::int AS total
    FROM page p
    JOIN matches m ON m.episode_id = p.episode_id
    JOIN ${sections} s ON s.id = m.id
    JOIN ${episodes} e ON e.id = p.episode_id
    ORDER BY p.best DESC, p.episode_id, m.score DESC, m.id`)) as unknown as (Hit & { total: number })[];
  // presentHit() takes only the hit's own fields, so `total` goes no further.
  if (rows.length) return { total: rows[0].total, hits: rows };
  // Past the last page: no rows to carry the total.
  const [row] = await db
    .select({ n: sql<number>`count(DISTINCT ${sections.episodeId})::int` })
    .from(sections)
    .where(matching(terms, scope));
  return { total: row.n, hits: [] };
}

export async function bm25SectionIds(terms: string[], scope: Scope, limit: number): Promise<number[]> {
  const rows = await db
    .select({ id: sections.id })
    .from(sections)
    .where(matching(terms, scope))
    .orderBy(desc(bm25), asc(sections.id))
    .limit(limit);
  return rows.map((r) => r.id);
}

export async function hitsByIds(ids: number[]): Promise<Hit[]> {
  if (!ids.length) return [];
  return db
    .select({ ...hitColumns, score: sql<number>`0` })
    .from(sections)
    .innerJoin(episodes, eq(episodes.id, sections.episodeId))
    .where(inArray(sections.id, ids)) as Promise<Hit[]>;
}

function decodeSegments(rows: StoredSegment[] | null): Segment[] {
  return (rows ?? []).map(([idx, start_time, end_time, text, speaker_change]) => ({
    idx,
    start_time,
    end_time,
    text,
    speaker_change: speaker_change === 1,
  }));
}

export async function segmentsBySection(ids: number[]): Promise<Map<number, Segment[]>> {
  const rows = await db
    .select({ id: sections.id, segments: sections.segments })
    .from(sections)
    .where(inArray(sections.id, ids));
  return new Map(rows.map((r) => [r.id, decodeSegments(r.segments)]));
}

// When episodes last changed; older exports only say when they were made.
export async function publishedAt(): Promise<string | null> {
  const [row] = await db
    .select({ value: buildInfo.value })
    .from(buildInfo)
    .where(inArray(buildInfo.key, ["published_at", "exported_at"]))
    .orderBy(desc(buildInfo.key))
    .limit(1);
  return (row?.value as string | undefined) ?? null;
}

export async function modelOfVectors(): Promise<string | null> {
  const [row] = await db.select({ value: buildInfo.value }).from(buildInfo).where(eq(buildInfo.key, "model"));
  return (row?.value as string | undefined) ?? null;
}

export async function vectorCount(): Promise<number> {
  const [row] = await db.select({ n: count() }).from(docs);
  return row.n;
}

export async function listShows() {
  const episodeCount = count().as("episodes");
  return db
    .select({ id: channels.id, name: sql<string>`trim(${channels.name})`.as("name"), episodes: episodeCount })
    .from(episodes)
    .innerJoin(channels, eq(channels.id, episodes.channelId))
    .groupBy(channels.id)
    .orderBy(desc(episodeCount), asc(sql`name`));
}

export interface EpisodeRow {
  id: string;
  title: string | null;
  show: string;
  date: string;
  duration: number | null;
  url: string;
  description: string | null;
  transcript_source: string | null;
  channel_id: string | null;
  channel_name: string | null;
  channel_url: string | null;
}

export interface SectionRow {
  id: number;
  idx: number;
  title: string | null;
  start_time: number;
  end_time: number;
  segments: Segment[];
}

export async function episodeById(id: string): Promise<EpisodeRow | undefined> {
  const [row] = await db
    .select({
      id: episodes.id,
      title: episodes.title,
      show: episodes.show,
      date: episodes.date,
      duration: episodes.duration,
      url: episodes.url,
      description: episodes.description,
      transcript_source: episodes.transcriptSource,
      channel_id: channels.id,
      channel_name: sql<string | null>`trim(${channels.name})`,
      channel_url: channels.url,
    })
    .from(episodes)
    .leftJoin(channels, eq(channels.id, episodes.channelId))
    .where(eq(episodes.id, id));
  return row as EpisodeRow | undefined;
}

export interface EpisodeSummary {
  id: string;
  title: string | null;
  show: string;
  date: string;
  duration: number | null;
  url: string;
}

export async function episodesByIds(ids: string[]): Promise<EpisodeSummary[]> {
  if (!ids.length) return [];
  return db
    .select({
      id: episodes.id,
      title: episodes.title,
      show: episodes.show,
      date: episodes.date,
      duration: episodes.duration,
      url: episodes.url,
    })
    .from(episodes)
    .where(inArray(episodes.id, ids)) as Promise<EpisodeSummary[]>;
}

export async function sectionsOfEpisode(id: string): Promise<SectionRow[]> {
  const rows = await db
    .select({
      id: sections.id,
      idx: sections.idx,
      title: sections.title,
      start_time: sections.startTime,
      end_time: sections.endTime,
      segments: sections.segments,
    })
    .from(sections)
    .where(eq(sections.episodeId, id))
    .orderBy(asc(sections.idx));
  return rows.map((r) => ({ ...r, segments: decodeSegments(r.segments) }) as SectionRow);
}

// pgvector's text form of a vector.
function vectorLiteral(v: Float32Array): SQL {
  if (v.length !== DIMS) throw new Error(`query vector has ${v.length} dimensions, not ${DIMS}`);
  return sql`${`[${v.join(",")}]`}::halfvec(${sql.raw(String(DIMS))})`;
}

const bits = (v: SQL | typeof docs.embedding) => sql`binary_quantize(${v})::bit(${sql.raw(String(DIMS))})`;

// The k sections best opened by docs near q, best first: the RESCORED docs
// nearest by the Hamming distance of their sign bits (the HNSW index), rescored
// with their full vectors. Several docs can open the same section; a section
// scores as its best.
export async function nearestSectionIds(q: Float32Array, k: number, scope: Scope): Promise<number[]> {
  const v = vectorLiteral(q);
  const candidates = db.$with("candidates").as(
    db
      .select({ sectionId: docs.sectionId, score: sql<number>`-(${docs.embedding} <#> ${v})`.as("score") })
      .from(docs)
      .where(inScope(docs.episodeId, scope))
      .orderBy(sql`${bits(docs.embedding)} <~> ${bits(v)}`)
      .limit(RESCORED),
  );
  const rows = await db
    .with(candidates)
    .select({ id: candidates.sectionId })
    .from(candidates)
    .groupBy(candidates.sectionId)
    .orderBy(desc(sql`max(${candidates.score})`), asc(candidates.sectionId))
    .limit(k);
  return rows.map((r) => r.id);
}

// Episodes whose chapters are nearest an episode's own doc, by their best
// chapter, with their channels; [] if the episode has no doc.
export async function nearestEpisodes(id: string): Promise<{ id: string; channel: string | null }[]> {
  const own = sql`(SELECT ${docs.embedding} FROM ${docs} WHERE ${docs.episodeId} = ${id} AND ${docs.kind} = 'episode' LIMIT 1)`;
  const candidates = db.$with("candidates").as(
    db
      .select({ episodeId: docs.episodeId, score: sql<number>`-(${docs.embedding} <#> ${own})`.as("score") })
      .from(docs)
      .where(and(eq(docs.kind, "chapter"), sql`${docs.episodeId} <> ${id}`))
      .orderBy(sql`${bits(docs.embedding)} <~> ${bits(own)}`)
      .limit(RESCORED),
  );
  return db
    .with(candidates)
    .select({ id: candidates.episodeId, channel: episodes.channelId })
    .from(candidates)
    .innerJoin(episodes, eq(episodes.id, candidates.episodeId))
    .where(sql`${candidates.score} IS NOT NULL`)
    .groupBy(candidates.episodeId, episodes.channelId)
    .orderBy(desc(sql`max(${candidates.score})`), asc(candidates.episodeId));
}
