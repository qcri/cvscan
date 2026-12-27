// The typed client the browser uses. Every call goes to the Next.js server's proxy, never to the
// API directly: the proxy holds the token.
import createClient from "openapi-fetch";
import type { paths } from "./schema";

/** Where the proxy is mounted. */
export const BACKEND = "/api/backend";

export const api = createClient<paths>({
  baseUrl: BACKEND,
  // Repeated keys (`?tag=a&tag=b`), which is how FastAPI reads a list.
  querySerializer: { array: { style: "form", explode: true } },
});

/** An API failure carrying what a person can act on. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    /** True when the API itself could not be reached, as opposed to refusing the request. */
    readonly unreachable = false,
    /** Every problem, when the API listed them in words (an evaluation that does not fit its form). */
    readonly problems: string[] = [],
    /** Why a candidate (or the assistant) is kept from this person by their part in hiring cases. */
    readonly hidden: Hidden | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** A refusal because of someone's part in hiring cases: what is hidden, why, and where to go instead. */
export interface Hidden {
  why: "conflict" | "declare" | "evaluating" | "chat";
  caseId: string | null;
}

function hiddenOf(body: unknown): Hidden | null {
  if (!body || typeof body !== "object" || !("detail" in body)) return null;
  const detail = (body as { detail: unknown }).detail;
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) return null;
  const { why, case_id } = detail as { why?: unknown; case_id?: unknown };
  if (why !== "conflict" && why !== "declare" && why !== "evaluating" && why !== "chat")
    return null;
  return { why, caseId: typeof case_id === "string" ? case_id : null };
}

/** The sentence FastAPI put in `detail`, or a fallback that still says what happened. */
export function detailOf(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    // A refusal that explains itself: `{message, why, case_id}`.
    if (detail && typeof detail === "object" && !Array.isArray(detail)) {
      const message = (detail as { message?: unknown }).message;
      if (typeof message === "string") return message;
    }
    if (Array.isArray(detail) && detail.length && detail.every((one) => typeof one === "string"))
      return detail.join("; ");
    if (Array.isArray(detail) && detail.length) {
      // A 422: name the field and the complaint.
      const first = detail[0] as { loc?: unknown[]; msg?: string };
      const field = first.loc?.slice(1).join(".") || "request";
      return `${field}: ${first.msg ?? "invalid"}`;
    }
  }
  return `The request failed (HTTP ${status}).`;
}

/** Unwrap an openapi-fetch result, throwing an `ApiError` for anything but success. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.response.ok && result.data !== undefined) return result.data;
  const body = result.error;
  const unreachable = Boolean(
    body && typeof body === "object" && "unreachable" in body && body.unreachable,
  );
  throw new ApiError(
    detailOf(body, result.response.status),
    result.response.status,
    unreachable,
    problemsOf(body),
    hiddenOf(body),
  );
}

/** The API's own list of problems, when `detail` is a list of sentences rather than FastAPI's shape. */
function problemsOf(body: unknown): string[] {
  if (!body || typeof body !== "object" || !("detail" in body)) return [];
  const detail = (body as { detail: unknown }).detail;
  return Array.isArray(detail) && detail.every((one) => typeof one === "string") ? detail : [];
}
