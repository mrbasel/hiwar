import { drizzle } from "drizzle-orm/postgres-js";
import postgres from "postgres";
import { config } from "../config.js";
import * as schema from "./schema.js";

// The API only reads: the server's pipeline writes, and every query sees what
// it has committed.
export const client = postgres(config.databaseUrl, {
  max: config.dbConnections,
  connection: {
    application_name: "hiwar-api",
    default_transaction_read_only: true,
    // Vector search (search/semantic.ts): candidates from the HNSW index, and
    // past ef_search, the graph is walked further until filters leave enough.
    "hnsw.ef_search": 200,
    "hnsw.iterative_scan": "relaxed_order",
    // pg_search explains, on most queries, which of its optimizations didn't apply.
    "paradedb.planner_warnings": "off",
  },
});

export const db = drizzle(client, { schema });
