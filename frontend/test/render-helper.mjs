import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nProvider } from "./stubs/i18n.mjs";
import { TestSessionProvider } from "./stubs/session.mjs";
import { __resetNav, __setNav } from "./stubs/next-navigation.mjs";

export function makeQueryClient(seed = {}) {
  const qc = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        staleTime: Infinity,
        enabled: false,
      },
    },
  });
  for (const [key, entry] of Object.entries(seed)) {
    const queryKey = JSON.parse(key);
    if (entry && typeof entry === "object" && "error" in entry) {
      const query = qc.getQueryCache().build(qc, { queryKey });
      query.setState({
        status: "error",
        fetchStatus: "idle",
        error: entry.error,
        data: undefined,
        errorUpdatedAt: Date.now(),
        failureCount: 1,
        failureReason: entry.error,
      });
    } else {
      qc.setQueryData(queryKey, entry);
    }
  }
  return qc;
}

export function renderWithProviders(element, opts = {}) {
  const { locale = "en", workspaces, current, me, queryClient = makeQueryClient(), nav } = opts;
  if (nav) __setNav(nav);
  else __resetNav();
  try {
    return renderToStaticMarkup(
      React.createElement(
        QueryClientProvider,
        { client: queryClient },
        React.createElement(
          I18nProvider,
          { locale },
          React.createElement(TestSessionProvider, { workspaces, current, me }, element),
        ),
      ),
    );
  } finally {
    __resetNav();
  }
}
