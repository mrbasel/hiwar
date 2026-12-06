// The query's distinct words, which search matches all of. `match` is how
// the API reports them, every word quoted, as it did when SQLite searched.

import { words } from "../normalize.js";

export interface ParsedQuery {
  match: string;
  terms: string[];
}

export function parseQuery(input: string): ParsedQuery | null {
  const terms = [...new Set(words(input))];
  if (!terms.length) return null;
  return { match: terms.map((t) => `"${t}"`).join(" AND "), terms };
}
