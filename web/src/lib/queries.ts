"use client";

// Server state, through TanStack Query. One hook per thing the page shows.
import { keepPreviousData, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api, ApiError, BACKEND, detailOf, unwrap } from "./api/client";
import type { DocumentRow, EmploymentView, Facets, FieldView } from "./api/types";
import type { paths } from "./api/schema";
import { forEachId, type EachOutcome } from "./bulk";
import { hasPosition, searchQuery, type Filters } from "./filters";

export function useFacets() {
  return useQuery({
    queryKey: ["facets"],
    // Cast: openapi-fetch widens the schema's [name, count] pairs to arrays.
    queryFn: async () => unwrap(await api.GET("/facets")) as unknown as Facets,
  });
}

export function usePositions() {
  return useQuery({
    queryKey: ["positions"],
    queryFn: async () => unwrap(await api.GET("/positions")),
    // The profiles file changes only with a restart.
    staleTime: Infinity,
  });
}

export function useCapabilities() {
  return useQuery({
    queryKey: ["capabilities"],
    queryFn: async () => unwrap(await api.GET("/capabilities")),
    staleTime: Infinity,
  });
}

/**
 * Whether the Featured label is on in this deployment (the profiles file's `featured` rule). Taken
 * as on until the capabilities say otherwise, which is what every deployment had before it was a
 * setting; with it off no candidate is featured, so nothing shows in the moment before they load.
 */
export function useFeaturedOn(): boolean {
  return useCapabilities().data?.featured?.ready !== false;
}

/** Set when the web app is built for the demo image, so the demo shows from the first paint. */
const BUILT_FOR_THE_DEMO = process.env.NEXT_PUBLIC_CVSCAN_DEMO === "1";

/**
 * Whether this is the public read-only demo, where the API refuses every change and every model call.
 * Known from the first paint in an app built for the demo; otherwise from the capabilities, and
 * taken as off until they answer -- a control shown in that moment is still refused by the API.
 */
export function useDemo(): boolean {
  const capabilities = useCapabilities();
  return BUILT_FOR_THE_DEMO || capabilities.data?.demo === true;
}

export function useFieldsOfWork() {
  return useQuery({
    queryKey: ["fields-of-work"],
    queryFn: async () => unwrap(await api.GET("/fields-of-work")),
    staleTime: Infinity,
    select: (rows) => new Map<string, FieldView>(rows.map((row) => [row.field, row])),
  });
}

export function useTagCounts() {
  return useQuery({
    queryKey: ["tags"],
    queryFn: async () => unwrap(await api.GET("/tags")),
  });
}

export type CandidateQuery = NonNullable<paths["/candidates"]["get"]["parameters"]["query"]>;

export function useCandidates(filters: Filters, enabled = true) {
  const query = searchQuery(filters) as CandidateQuery;
  return useQuery({
    queryKey: ["candidates", query],
    enabled,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/candidates", { params: { query }, signal })),
    // Keep showing the last page while the next loads, so typing does not blank the list.
    placeholderData: keepPreviousData,
  });
}

/**
 * How many more CVs match but are held back by the out-of-field gate: asked as the same question
 * without it, so the number is of CVs that would otherwise be on this list.
 */
export function useHiddenOutOfField(filters: Filters, shown: number | undefined) {
  const query = {
    ...searchQuery({ ...filters, includeOutOfField: true }),
    limit: 0,
    offset: 0,
  } as CandidateQuery;
  return useQuery({
    queryKey: ["candidates", "count", query],
    enabled: !filters.includeOutOfField && shown !== undefined,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/candidates", { params: { query }, signal })).total,
    select: (total) => Math.max(0, total - (shown ?? 0)),
  });
}

/**
 * How many CVs the list's position left out only because they were never assessed for AI work or
 * leading (`not_assessed_left_out`). Asked only while a position decides the list and the list is
 * the shortlist itself.
 */
export function useNotAssessedLeftOut(filters: Filters) {
  const query = {
    ...searchQuery({ ...filters, notAssessedLeftOut: true }),
    limit: 0,
    offset: 0,
  } as CandidateQuery;
  return useQuery({
    queryKey: ["candidates", "count", query],
    enabled: hasPosition(filters) && !filters.notAssessedLeftOut,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/candidates", { params: { query }, signal })).total,
  });
}

/** Where each candidate on the page works, keyed by id. */
export function useEmployment(ids: string[]) {
  return useQuery({
    queryKey: ["employment", ids],
    enabled: ids.length > 0,
    queryFn: async ({ signal }) => {
      const rows = unwrap(await api.GET("/employment", { params: { query: { id: ids } }, signal }));
      return new Map<string, EmploymentView>(rows.map((row) => [row.candidate_id, row]));
    },
    staleTime: Infinity,
  });
}

export function useCandidate(id: string | null) {
  return useQuery({
    queryKey: ["candidate", id],
    enabled: Boolean(id),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/candidates/{candidate_id}", {
          params: { path: { candidate_id: id! } },
          signal,
        }),
      ),
  });
}

export function useDocuments(id: string | null) {
  return useQuery({
    queryKey: ["documents", id],
    enabled: Boolean(id),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/documents", {
          params: { path: { candidate_id: id! } },
          signal,
        }),
      ) as DocumentRow[],
  });
}

/** The CV itself, fetched as a blob so a missing file is a sentence rather than a broken frame. */
export function useCvPdf(id: string | null, enabled: boolean) {
  return useQuery({
    queryKey: ["pdf", id],
    enabled: Boolean(id) && enabled,
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const response = await fetch(`${BACKEND}/candidates/${encodeURIComponent(id!)}/pdf`, {
        signal,
      });
      if (!response.ok) {
        const body = await response.json().catch(() => undefined);
        throw new ApiError(detailOf(body, response.status), response.status);
      }
      return response.blob();
    },
  });
}

/** Whether this deployment asks for a password, so the shell can offer to sign out. */
export type SessionUser = {
  id: string;
  email: string;
  name: string;
  role: "admin" | "staff" | "member";
  active: boolean;
};
export type SessionInfo = { required: boolean; accounts: boolean; user: SessionUser | null };

/** Whether this deployment signs people in, and with accounts, who is signed in. */
export function useSession() {
  return useQuery({
    queryKey: ["session"],
    staleTime: Infinity,
    queryFn: async (): Promise<SessionInfo> => {
      const response = await fetch("/api/session");
      const body = (await response.json()) as Partial<SessionInfo>;
      return {
        required: Boolean(body.required),
        accounts: Boolean(body.accounts),
        user: body.user ?? null,
      };
    },
  });
}

/** Whether this deployment asks for a sign-in at all. */
export function useAuthRequired() {
  const session = useSession();
  return { ...session, data: session.data?.required };
}

/**
 * Every id matching the filters, for reconciling what was left out of "every one matching" with
 * the list as it is now. `version` is when the list's page was last fetched, so these are read
 * again whenever the list is.
 */
export function useMatchingIds(filters: Filters, enabled: boolean, version: number) {
  const query = searchQuery(filters, false);
  return useQuery({
    queryKey: ["candidates", "matching-ids", query, version],
    enabled,
    queryFn: ({ signal }) => allMatchingIds(filters, signal),
  });
}

/** Every id matching the filters, a page of 500 at a time, for acting on a whole list. */
export async function allMatchingIds(
  filters: Filters,
  signal?: AbortSignal,
  /** Stop after this many, in the list's order. */
  ceiling = Infinity,
): Promise<string[]> {
  const base = searchQuery(filters, false) as CandidateQuery;
  const ids: string[] = [];
  for (let offset = 0; ; offset += 500) {
    const page = unwrap(
      await api.GET("/candidates", { params: { query: { ...base, limit: 500, offset } }, signal }),
    );
    ids.push(...page.items.map((item) => item.id));
    if (ids.length >= ceiling) return ids.slice(0, ceiling);
    if (page.items.length < 500 || ids.length >= page.total) return ids;
  }
}

/**
 * Add or remove one tag on many candidates, one request each, and refresh what shows tags. Carries
 * on past a failure and says which failed; what shows tags is refreshed whatever happened, since
 * the ones that succeeded have changed.
 */
export function useRetag() {
  const client = useQueryClient();
  return useCallback(
    async (ids: string[], tag: string, on: boolean): Promise<EachOutcome> => {
      try {
        return await forEachId(ids, async (id) => {
          if (on) {
            unwrap(
              await api.POST("/candidates/{candidate_id}/tags", {
                params: { path: { candidate_id: id } },
                body: { tags: [tag] },
              }),
            );
          } else {
            const result = await api.DELETE("/candidates/{candidate_id}/tags/{tag}", {
              params: { path: { candidate_id: id, tag } },
            });
            // Removing a tag somebody does not carry is not a failure of the batch.
            if (!result.response.ok && result.response.status !== 404) unwrap(result);
          }
        });
      } finally {
        await Promise.all([
          client.invalidateQueries({ queryKey: ["candidates"] }),
          client.invalidateQueries({ queryKey: ["tags"] }),
          client.invalidateQueries({ queryKey: ["facets"] }),
          client.invalidateQueries({ queryKey: ["candidate-tags"] }),
        ]);
      }
    },
    [client],
  );
}

export function useCandidateTags(id: string | null) {
  return useQuery({
    queryKey: ["candidate-tags", id],
    enabled: Boolean(id),
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/tags", {
          params: { path: { candidate_id: id! } },
        }),
      ).tags,
  });
}

export function useResearchVersions(id: string, enabled = true) {
  return useQuery({
    queryKey: ["research-versions", id],
    enabled,
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/research/versions", {
          params: { path: { candidate_id: id } },
        }),
      ),
  });
}

export function useResearch(id: string, version: number | null) {
  return useQuery({
    queryKey: ["research", id, version],
    enabled: version !== null,
    staleTime: Infinity,
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/research", {
          params: { path: { candidate_id: id }, query: { version: version! } },
        }),
      ),
  });
}

export function useInterviewVersions(id: string, enabled = true) {
  return useQuery({
    queryKey: ["interview-versions", id],
    enabled,
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/interview/versions", {
          params: { path: { candidate_id: id } },
        }),
      ),
  });
}

export function useInterview(id: string, version: number | null) {
  return useQuery({
    queryKey: ["interview", id, version],
    enabled: version !== null,
    staleTime: Infinity,
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/interview", {
          params: { path: { candidate_id: id }, query: { version: version! } },
        }),
      ),
  });
}

export function useSimilar(id: string | null) {
  return useQuery({
    queryKey: ["similar", id],
    enabled: Boolean(id),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/similar", {
          params: { path: { candidate_id: id! }, query: { limit: 50 } },
          signal,
        }),
      ),
  });
}

export function useScoring() {
  return useQuery({
    queryKey: ["scoring"],
    queryFn: async () => unwrap(await api.GET("/scoring")),
    staleTime: Infinity,
  });
}

/** The whole text read off a CV, which the listing and the plain record leave out. */
export function useCandidateText(id: string) {
  return useQuery({
    queryKey: ["candidate-text", id],
    staleTime: Infinity,
    queryFn: async () =>
      unwrap(
        await api.GET("/candidates/{candidate_id}", {
          params: { path: { candidate_id: id }, query: { include_text: true } },
        }),
      ).raw_text ?? "",
  });
}

export function useChats() {
  return useQuery({
    queryKey: ["chats"],
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/chats", { params: { query: { limit: 200 } }, signal })),
  });
}

export function useChat(id: string | null) {
  return useQuery({
    queryKey: ["chat", id],
    enabled: Boolean(id),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/chats/{session_id}", { params: { path: { session_id: id! } }, signal }),
      ),
  });
}

/** The names behind a set of ids, for a conversation's scope. Each is a cached candidate read. */
export function useCandidateNames(ids: string[]) {
  return useQueries({
    queries: ids.map((id) => ({
      queryKey: ["candidate", id],
      queryFn: async ({ signal }: { signal: AbortSignal }) =>
        unwrap(
          await api.GET("/candidates/{candidate_id}", {
            params: { path: { candidate_id: id } },
            signal,
          }),
        ),
      staleTime: 5 * 60_000,
    })),
  });
}

/** The address of the page the list shows, as CSV. */
export function csvHref(filters: Filters): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(searchQuery(filters))) {
    if (value === undefined || value === null) continue;
    for (const one of Array.isArray(value) ? value : [value]) params.append(key, String(one));
  }
  return `${BACKEND}/candidates.csv?${params}`;
}

/** What a virtual interview run now would be based on: shown before the button is pressed. */
export function useInterviewBasis(id: string, enabled = true) {
  return useQuery({
    queryKey: ["interview-basis", id],
    enabled,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/interview/basis", {
          params: { path: { candidate_id: id } },
          signal,
        }),
      ),
  });
}

/** The page in the table's columns (the CSV's), for the table's optional columns. */
export function useTableRows(filters: Filters, enabled: boolean) {
  const query = searchQuery(filters) as CandidateQuery;
  return useQuery({
    queryKey: ["candidates", "table", query],
    enabled,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) => {
      const body = unwrap(await api.GET("/table", { params: { query }, signal }));
      return new Map(body.ids.map((id, index) => [id, body.rows[index]]));
    },
  });
}

/** The groups a conversation can be about (everyone, each position, Featured, no open position). */
export function useChatGroups() {
  return useQuery({
    queryKey: ["chat-groups"],
    staleTime: 60_000,
    queryFn: async ({ signal }) => unwrap(await api.GET("/chat-groups", { signal })),
  });
}

/** Every conversation about this candidate alone, newest first. */
export function useChatsAbout(id: string) {
  return useQuery({
    queryKey: ["chats", "about", id],
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/chats", { params: { query: { about: id, limit: 500 } }, signal })),
  });
}

/** Lines about one candidate that the library words (the research rung's summary). */
export function useCandidateLines(id: string) {
  return useQuery({
    queryKey: ["candidate", id, "lines"],
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/candidates/{candidate_id}/lines", {
          params: { path: { candidate_id: id } },
          signal,
        }),
      ),
  });
}

/** The positions saved in the database, beside the profiles file's. */
export function useSavedPositions() {
  return useQuery({
    queryKey: ["saved-positions"],
    queryFn: async ({ signal }) => unwrap(await api.GET("/saved-positions", { signal })),
  });
}

/**
 * Whether units are on, and the units the signed-in person may see (admins and install-wide staff:
 * every live unit; scoped staff: theirs). Off, or before accounts, is an empty list: every unit
 * control hides itself then.
 */
export function useUnits() {
  const session = useSession();
  const user = session.data?.user;
  const people = user?.role === "admin" || user?.role === "staff";
  const status = useQuery({
    queryKey: ["units", "status"],
    enabled: people,
    queryFn: async () => unwrap(await api.GET("/units/status")),
  });
  const on = status.data?.on === true;
  const units = useQuery({
    queryKey: ["units", "list"],
    enabled: people && on,
    queryFn: async () => unwrap(await api.GET("/units")),
  });
  return {
    on,
    /** Admins and install-wide staff: they may file things under no unit. */
    everything: status.data?.everything !== false,
    units: on ? (units.data ?? []) : [],
    /** Known: whether units are on, for whom, and (on) which. Unit-dependent actions wait for it. */
    ready: session.isSuccess && (!people || (status.isSuccess && (!on || units.isSuccess))),
  };
}
