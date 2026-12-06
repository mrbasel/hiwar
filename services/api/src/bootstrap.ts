import { config } from "./config.js";
import { modelOfVectors, vectorCount } from "./db/queries.js";
import { cloudflareEmbedder, localEmbedder, openRouterEmbedder, type Semantic } from "./search/semantic.js";

async function loadSemantic(): Promise<Semantic | undefined> {
  if (config.queryEmbedder === "openrouter" && !config.openRouterKey) {
    console.warn("OPENROUTER_KEY not set: BM25 search only");
    return undefined;
  }
  if (config.queryEmbedder === "cloudflare" && !(config.cloudflareAccount && config.cloudflareToken)) {
    console.warn("CF_ACCOUNT_ID or CF_API_TOKEN not set: BM25 search only");
    return undefined;
  }

  const model = config.embeddingModel;
  if ((await modelOfVectors()) !== model || !(await vectorCount())) {
    console.warn(`no ${model} vectors in the database: BM25 search only`);
    return undefined;
  }

  if (config.queryEmbedder === "openrouter") {
    return { model, embed: openRouterEmbedder(model, config.openRouterKey!) };
  }
  if (config.queryEmbedder === "cloudflare") {
    return { model, embed: cloudflareEmbedder(model, config.cloudflareAccount!, config.cloudflareToken!) };
  }
  const started = performance.now();
  console.log(`loading ${model} for queries from ${config.modelsDir} (downloaded on first start)`);
  try {
    const embed = await localEmbedder(model, config.modelsDir);
    console.log(`loaded the query model in ${Math.round(performance.now() - started)} ms`);
    return { model, embed };
  } catch (err) {
    console.warn(`could not load the query model: ${(err as Error).message}: BM25 search only`);
    return undefined;
  }
}

export const semantic = await loadSemantic();
