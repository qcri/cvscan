"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo } from "react";
import { filtersFromParams, MOST_CARDS, paramsFromFilters, type Filters } from "@/lib/filters";
import { useFeaturedOn } from "@/lib/queries";

/** The list's own address, with its state. */
export function listHref(query: URLSearchParams | string): string {
  const said = String(query);
  return said ? `/?${said}` : "/";
}

/**
 * A candidate's address. The list's state rides along, so the list under the panel keeps its
 * filters, the panel can step to the next one, and a full page can lead back to the same list.
 */
export function candidateHref(id: string, query: URLSearchParams | string = ""): string {
  const said = String(query);
  return `/candidates/${encodeURIComponent(id)}${said ? `?${said}` : ""}`;
}

/**
 * The candidates list's state, read from the URL wherever it is: on the list, and on a candidate
 * opened from it, whose address carries the same query.
 */
export function useFilters() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const featuredOn = useFeaturedOn();
  const read = useMemo(() => filtersFromParams(new URLSearchParams(params)), [params]);
  // A bookmark from before the Featured label was turned off must not keep a filter the page no
  // longer offers, and which would match nobody: it is dropped here, and from the URL by `stale`.
  const stale = !featuredOn && read.featured_only;
  const filters = useMemo(() => (stale ? { ...read, featured_only: false } : read), [read, stale]);

  /** Change filters. Anything but a page change starts again from page one. */
  const update = useCallback(
    (change: Partial<Filters>) => {
      const next = { ...filters, ...change };
      if (!("page" in change)) next.page = 1;
      if (next.view === "cards") next.pageSize = Math.min(next.pageSize, MOST_CARDS);
      const query = paramsFromFilters(next);
      // On a candidate's page the list is underneath, so the change goes to the list's address.
      const href =
        pathname === "/" ? listHref(query) : `${pathname}${query.size ? `?${query}` : ""}`;
      router.replace(href, { scroll: false });
    },
    [filters, pathname, router],
  );

  const query = useMemo(() => paramsFromFilters(filters), [filters]);
  return { filters, update, query, stale };
}
