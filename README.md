# Hiwar (حوار)

A search engine for Arabic podcasts. It searches the transcripts, titles and chapters of more than 15,000 episodes, using keyword and semantic search together, and links each result to the moment it's said.

**Live:** https://hiwar.baselalnassr.com

<p>
  <img src="docs/screenshots/home-desktop.png" alt="Home page" width="560">
  <img src="docs/screenshots/results-mobile.png" alt="Search results on mobile" width="200">
</p>

## Getting started

Requirements: Node.js 24, pnpm, uv, and Postgres with the pg_search and pgvector extensions (ParadeDB's image has both).

```sh
pnpm install
docker run -d --name hiwar-pg -e POSTGRES_PASSWORD=hiwar -e POSTGRES_DB=hiwar \
  -p 127.0.0.1:5432:5432 paradedb/paradedb:latest
export DATABASE_URL=postgresql://postgres:hiwar@127.0.0.1:5432/hiwar
pnpm --dir services/api db:migrate
uv run python -m pipeline.seed_pg --db rawi.db  # from a copy of the old SQLite database
```

The API reads the database at `DATABASE_URL`. Its settings, listed in `services/api/src/config.ts`, can go in a `.env` file at the repo root. Schema changes go in `services/api/src/db/schema.ts`, then `pnpm --dir services/api db:generate` makes a migration.

Run the API (port 3000) and the frontend (port 5173):

```sh
pnpm dev
```

On first start the API downloads the bge-m3 query model (~2.3 GB) into `models/`. To skip this, set `QUERY_EMBEDDER=openrouter` and `OPENROUTER_KEY`.

## License

[MIT](LICENSE)
