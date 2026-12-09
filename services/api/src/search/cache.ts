import { createHash } from "node:crypto";
import { createClient, RESP_TYPES } from "redis";
import { config } from "../config.js";
import { embeddingCache } from "../http/metrics.js";

const TIMEOUT_MS = 100;

function connect(url: string) {
  // A socket's path, or a redis:// URL.
  // Fail at once while disconnected, rather than wait to reconnect.
  const client = url.startsWith("/")
    ? createClient({ socket: { path: url, tls: false }, disableOfflineQueue: true })
    : createClient({ url, disableOfflineQueue: true });
  let down = false;
  client.on("error", (err: Error) => {
    if (!down) console.warn(`query cache unavailable, embedding every query: ${err.message}`);
    down = true;
  });
  client.on("ready", () => {
    if (down) console.log("query cache back");
    down = false;
  });
  // Reconnects on its own: not awaited, so the API starts without Redis.
  client.connect().catch(() => {});
  // Values as bytes, not text. The types follow typeMapping only from
  // withTypeMapping, which would drop the timeout.
  const typeMapping = { [RESP_TYPES.BLOB_STRING]: Buffer };
  return client.withCommandOptions({ timeout: TIMEOUT_MS, typeMapping }) as unknown as ReturnType<
    typeof client.withTypeMapping<typeof typeMapping>
  >;
}

const redis = config.redisUrl ? connect(config.redisUrl) : undefined;

// The model's in the key, so another model's vectors aren't used; the query's
// hashed, so searches aren't in the key names.
function keyOf(model: string, query: string): string {
  return `qemb:${model}:${createHash("sha256").update(query).digest("hex")}`;
}

export async function getVector(model: string, query: string): Promise<Float32Array | undefined> {
  if (!redis) return undefined;
  try {
    const value = await redis.get(keyOf(model, query));
    if (!value || value.length % 4) {
      embeddingCache.inc({ result: "miss" });
      return undefined;
    }
    embeddingCache.inc({ result: "hit" });
    return new Float32Array(new Uint8Array(value).buffer);
  } catch {
    embeddingCache.inc({ result: "error" });
    return undefined;
  }
}

export async function setVector(model: string, query: string, vector: Float32Array): Promise<void> {
  if (!redis) return;
  try {
    await redis.set(keyOf(model, query), Buffer.from(vector.buffer, vector.byteOffset, vector.byteLength));
  } catch {
    embeddingCache.inc({ result: "error" });
  }
}
