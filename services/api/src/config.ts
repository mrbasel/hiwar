import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(import.meta.dirname, "../../..");
const ENV_FILE = path.join(ROOT, ".env");
if (fs.existsSync(ENV_FILE)) process.loadEnvFile(ENV_FILE);

export const config = {
  dev: process.env.NODE_ENV === "development",
  // The server's database (services/api/src/db/schema.ts).
  databaseUrl: process.env.DATABASE_URL ?? "postgres://localhost:5432/hiwar",
  dbConnections: Number(process.env.DB_CONNECTIONS ?? 5),
  embeddingModel: process.env.EMBEDDING_MODEL ?? "baai/bge-m3",
  // For map.json.
  embeddingsDir: process.env.EMBEDDINGS_DIR ?? path.join(ROOT, "embeddings/bge-m3"),
  // Local model, downloaded on first start (~2.3 GB).
  modelsDir: process.env.MODELS_DIR ?? path.join(ROOT, "models"),
  // "local", "openrouter" or "cloudflare" (Workers AI).
  queryEmbedder: process.env.QUERY_EMBEDDER ?? "local",
  redisUrl: process.env.REDIS_URL,
  openRouterKey: process.env.OPENROUTER_KEY,
  cloudflareAccount: process.env.CF_ACCOUNT_ID,
  cloudflareToken: process.env.CF_API_TOKEN,
  port: Number(process.env.PORT ?? 3000),
  host: process.env.HOST ?? "0.0.0.0",
  // Prometheus metrics (src/http/metrics.ts), on a port of their own.
  metricsPort: Number(process.env.METRICS_PORT ?? 9464),
  metricsHost: process.env.METRICS_HOST ?? "127.0.0.1",
  // "1" behind a reverse proxy, so rate limits see the client's IP.
  trustProxy: process.env.TRUST_PROXY === "1",
  // The frontend's build (../frontend, `pnpm build`), served alongside the API.
  publicDir: process.env.PUBLIC_DIR ?? path.join(ROOT, "services/frontend/dist/client"),
};
