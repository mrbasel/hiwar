import { episodesByIds, nearestEpisodes } from "../db/queries.js";

const COUNT = 8;
const PER_CHANNEL = 3;

// Episodes with chapters most like the episode, at most PER_CHANNEL from one
// channel; [] if it has no vectors.
export async function recommendations(id: string) {
  const ids: string[] = [];
  const perChannel = new Map<string | null, number>();
  for (const e of await nearestEpisodes(id)) {
    const shown = perChannel.get(e.channel) ?? 0;
    if (shown === PER_CHANNEL) continue;
    perChannel.set(e.channel, shown + 1);
    ids.push(e.id);
    if (ids.length === COUNT) break;
  }
  const byId = new Map((await episodesByIds(ids)).map((e) => [e.id, e]));
  return ids.flatMap((i) => byId.get(i) ?? []);
}
