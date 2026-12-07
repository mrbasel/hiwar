import { DirectionProvider } from "@base-ui/react/direction-provider";
import { type QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ReactQueryDevtools } from "@tanstack/react-query-devtools";
import { createRootRouteWithContext, HeadContent, Link, Outlet, Scripts } from "@tanstack/react-router";
import { TanStackRouterDevtools } from "@tanstack/react-router-devtools";
import type { ReactNode } from "react";
import { devModeScript, useDevMode } from "#lib/devMode";
import { DEV } from "#lib/env";
import { themeScript } from "#lib/theme";
import styles from "#styles.css?url";

export const Route = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  head: () => ({
    meta: [
      { charSet: "utf-8" },
      { name: "viewport", content: "width=device-width, initial-scale=1" },
      { title: "حوار" },
      // The page is a script-rendered shell, so this is the only text an agent fetching it sees.
      {
        name: "description",
        content:
          "Hiwar, a search engine for Arabic podcasts. Agents and scripts: the public JSON API is described at /llms.txt",
      },
    ],
    links: [
      { rel: "alternate", type: "text/markdown", href: "/llms.txt", title: "API docs for agents" },
      { rel: "stylesheet", href: styles },
      { rel: "icon", href: "/favicon.ico", sizes: "32x32" },
      { rel: "icon", href: "/favicon.svg", type: "image/svg+xml" },
      { rel: "apple-touch-icon", href: "/apple-touch-icon.png" },
    ],
    scripts: [{ children: themeScript }, ...(DEV ? [{ children: devModeScript }] : [])],
  }),
  component: Root,
  notFoundComponent: NotFound,
});

function Root() {
  const { queryClient } = Route.useRouteContext();
  return (
    <Document>
      <QueryClientProvider client={queryClient}>
        <DirectionProvider direction="rtl">
          <Outlet />
        </DirectionProvider>
        <ReactQueryDevtools buttonPosition="bottom-left" />
        <TanStackRouterDevtools position="bottom-right" />
      </QueryClientProvider>
    </Document>
  );
}

function Document({ children }: { children: ReactNode }) {
  const [devMode] = useDevMode();
  return (
    <html lang="ar" dir="rtl" data-dev={devMode || undefined} suppressHydrationWarning>
      <head>
        <HeadContent />
      </head>
      <body>
        {/* Its own stacking context, so Base UI's portalled popups sit above the page. */}
        <div className="isolate">{children}</div>
        <Scripts />
      </body>
    </html>
  );
}

function NotFound() {
  return (
    <main className="mx-auto max-w-184 px-4 py-16">
      <h1 className="mb-2 text-2xl font-semibold">الصفحة غير موجودة</h1>
      <Link to="/" className="text-signal">
        العودة إلى البحث
      </Link>
    </main>
  );
}
