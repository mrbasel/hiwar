// Semantic search: the query embedded with the model the docs were (locally,
// or through an API), and the nearest docs found in the database (see
// nearestSectionIds in db/queries.ts).

import { nearestSectionIds, type Scope } from "../db/queries.js";
import { getVector, setVector } from "./cache.js";

const API = "https://openrouter.ai/api/v1/embeddings";
const CLOUDFLARE_API = "https://api.cloudflare.com/client/v4/accounts";
const TIMEOUT_MS = 5000;
// ONNX versions of the indexed models; fp32 matches OpenRouter's vectors.
const LOCAL_MODELS: Record<string, string> = { "baai/bge-m3": "Xenova/bge-m3" };
// Workers AI versions of the indexed models; bge-m3's match OpenRouter's vectors.
const CLOUDFLARE_MODELS: Record<string, string> = { "baai/bge-m3": "@cf/baai/bge-m3" };

export type Embedder = (query: string) => Promise<Float32Array>;

export interface Semantic {
  model: string;
  embed: Embedder;
}

export async function localEmbedder(model: string, cacheDir: string): Promise<Embedder> {
  const onnx = LOCAL_MODELS[model];
  if (!onnx) throw new Error(`no local version of ${model}`);
  // Imported here, so servers using an API don't load onnxruntime.
  const { env, pipeline } = await import("@huggingface/transformers");
  env.cacheDir = cacheDir;
  const extract = await pipeline("feature-extraction", onnx, { dtype: "fp32" });
  return async (query) => {
    const out = await extract(query, { pooling: "cls", normalize: true });
    return out.data as Float32Array;
  };
}

export function openRouterEmbedder(model: string, key: string): Embedder {
  return async (query) => {
    const res = await fetch(API, {
      method: "POST",
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ model, input: [query] }),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (!res.ok) throw new Error(`OpenRouter ${res.status}: ${(await res.text()).slice(0, 200)}`);
    const body = await res.json();
    const vector = Float32Array.from(body.data?.[0]?.embedding ?? []);
    if (!vector.length) throw new Error(`no embedding in reply: ${JSON.stringify(body).slice(0, 200)}`);
    const norm = Math.hypot(...vector);
    return vector.map((x) => x / norm);
  };
}

export function cloudflareEmbedder(model: string, account: string, token: string): Embedder {
  const cf = CLOUDFLARE_MODELS[model];
  if (!cf) throw new Error(`no Workers AI version of ${model}`);
  return async (query) => {
    const res = await fetch(`${CLOUDFLARE_API}/${account}/ai/run/${cf}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ text: [query] }),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (!res.ok) throw new Error(`Workers AI ${res.status}: ${(await res.text()).slice(0, 200)}`);
    const body = await res.json();
    const vector = Float32Array.from(body.result?.data?.[0] ?? []);
    if (!vector.length) throw new Error(`no embedding in reply: ${JSON.stringify(body).slice(0, 200)}`);
    const norm = Math.hypot(...vector);
    return vector.map((x) => x / norm);
  };
}

async function embedQuery({ model, embed }: Semantic, query: string): Promise<Float32Array> {
  const cached = await getVector(model, query);
  if (cached) return cached;
  const vector = await embed(query);
  void setVector(model, query, vector);
  return vector;
}

// The k sections nearest the query, best first.
export async function semanticSearch(semantic: Semantic, query: string, k: number, scope: Scope) {
  return nearestSectionIds(await embedQuery(semantic, query), k, scope);
}
