"use client";

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { JobsProvider } from "@/components/jobs";
import { SelectionProvider } from "@/components/selection";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiError } from "@/lib/api/client";

/**
 * A session that expired mid-visit answers 401 through the proxy. Go to the sign-in page, coming
 * back here afterwards, rather than leaving every panel showing an error.
 */
function signInAgain(error: unknown) {
  if (!(error instanceof ApiError) || error.status !== 401) return;
  if (window.location.pathname === "/signin") return;
  const here = `${window.location.pathname}${window.location.search}`;
  // A full load rather than a client navigation: every cached answer belongs to the old session.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/signin?expired=1&next=${encodeURIComponent(here)}`);
}

/**
 * A page the browser restores from its back/forward cache brings back its old memory: answers
 * fetched for whoever was signed in then. Reload it instead, so it asks again as whoever is signed
 * in now (and the API decides what they may see).
 */
function useNoStaleRestore() {
  useEffect(() => {
    const restored = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload();
    };
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);
}

export function Providers({ children }: { children: ReactNode }) {
  useNoStaleRestore();
  const [client] = useState(
    () =>
      new QueryClient({
        queryCache: new QueryCache({ onError: signInAgain }),
        mutationCache: new MutationCache({ onError: signInAgain }),
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            refetchOnWindowFocus: false,
            // A refusal (4xx) will not change on a retry; a hiccup might.
            retry: (count, error) =>
              count < 1 &&
              !(error instanceof ApiError && error.status >= 400 && error.status < 500),
          },
        },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <TooltipProvider delayDuration={300}>
        <SelectionProvider>
          <JobsProvider>
            {children}
            <Toaster position="bottom-right" closeButton />
          </JobsProvider>
        </SelectionProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
}
