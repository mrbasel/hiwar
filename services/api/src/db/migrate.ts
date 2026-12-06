// Brings the database at DATABASE_URL up to the schema (db/schema.ts): applies
// the migrations in drizzle/ it hasn't had yet, all in one transaction.
// `pnpm db:migrate` here, and on the server by rawi-activate before a release
// goes live, so drizzle-kit (a dev dependency) isn't needed there.

import { drizzle } from "drizzle-orm/postgres-js";
import { migrate } from "drizzle-orm/postgres-js/migrator";
import path from "node:path";
import postgres from "postgres";
import { config } from "../config.js";

// src/db/ or dist/db/, both two levels below the package.
const MIGRATIONS = path.resolve(import.meta.dirname, "../../drizzle");

const client = postgres(config.databaseUrl, { max: 1, onnotice: () => {} });
try {
  await migrate(drizzle(client), { migrationsFolder: MIGRATIONS });
  console.log(`migrations in ${MIGRATIONS} applied`);
} finally {
  await client.end();
}
