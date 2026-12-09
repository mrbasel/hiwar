import type { NextFunction, Request, Response } from "express";
import http from "node:http";
import client from "prom-client";

const registry = new client.Registry();
client.collectDefaultMetrics({ register: registry });

const requests = new client.Histogram({
  name: "hiwar_http_request_duration_seconds",
  help: "Time to answer a request, by route and status",
  labelNames: ["method", "route", "status"] as const,
  buckets: [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10],
  registers: [registry],
});

const searches = new client.Histogram({
  name: "hiwar_search_duration_seconds",
  help: "Time to answer a search, by the mode it ran in and whether it found anything",
  labelNames: ["mode", "results"] as const,
  buckets: [0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10],
  registers: [registry],
});

export const embeddingCache = new client.Counter({
  name: "hiwar_query_embedding_cache_total",
  help: "Lookups of query vectors in Redis: hit, miss, or error (down or slow)",
  labelNames: ["result"] as const,
  registers: [registry],
});

// A label from the route Express matched, not the URL, so episode ids and
// typos don't each make a series of their own.
function routeOf(req: Request): string {
  const matched = req.route?.path;
  // The frontend's catch-all also sees /api/ paths nothing else matched
  const page = matched === "/{*page}";
  if (req.originalUrl.startsWith("/api/")) return matched && !page ? `/api${matched}` : "/api (no route)";
  return page ? "page" : "static";
}

export function requestMetrics(req: Request, res: Response, next: NextFunction) {
  const started = performance.now();
  res.on("finish", () => {
    const seconds = (performance.now() - started) / 1000;
    requests.observe({ method: req.method, route: routeOf(req), status: res.statusCode }, seconds);
    const search = res.locals.log?.search;
    if (search?.mode && res.statusCode === 200) {
      searches.observe({ mode: search.mode, results: search.total > 0 ? "some" : "none" }, seconds);
    }
  });
  next();
}

export function serveMetrics(port: number, host: string) {
  http
    .createServer(async (req, res) => {
      if (req.url !== "/metrics") {
        res.writeHead(404).end();
        return;
      }
      res.writeHead(200, { "Content-Type": registry.contentType });
      res.end(await registry.metrics());
    })
    .listen(port, host, () => console.log(`Metrics at http://${host}:${port}/metrics`));
}
