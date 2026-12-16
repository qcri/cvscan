// Asking a conversation a question, watched as it happens: the API's server-sent events, read from
// a POST (which EventSource cannot send), plus the pieces of an answer worth drawing.
import { ApiError, BACKEND, detailOf } from "./api/client";
import type { AnswerResponse, AnswerStep } from "./api/types";

export type TurnEvent =
  | { kind: "text"; text: string }
  | { kind: "step"; step: AnswerStep }
  | { kind: "answer"; answer: AnswerResponse }
  | { kind: "error"; detail: string };

/**
 * Splits a stream of server-sent-event text into events. Returns the events complete so far and
 * what is left over, to be prefixed to the next chunk. Comments (`: still working`) are dropped.
 */
export function parseEvents(buffer: string): { events: TurnEvent[]; rest: string } {
  const events: TurnEvent[] = [];
  const frames = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const rest = frames.pop() ?? "";
  for (const frame of frames) {
    let name = "message";
    const data: string[] = [];
    for (const line of frame.split("\n")) {
      if (line.startsWith(":")) continue;
      if (line.startsWith("event:")) name = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
    }
    if (!data.length) continue;
    let payload: unknown;
    try {
      payload = JSON.parse(data.join("\n"));
    } catch {
      continue;
    }
    const body = payload as Record<string, unknown>;
    if (name === "text") events.push({ kind: "text", text: String(body.text ?? "") });
    else if (name === "step")
      events.push({
        kind: "step",
        step: { tool: String(body.tool ?? ""), detail: String(body.detail ?? "") },
      });
    else if (name === "answer") events.push({ kind: "answer", answer: body as AnswerResponse });
    else if (name === "error") events.push({ kind: "error", detail: String(body.detail ?? "") });
  }
  return { events, rest };
}

/** Said when a stream closes before its answer or error: the turn did not finish. */
export const CUT_SHORT =
  "The answer stopped before it finished; what arrived is shown. Ask again for a whole one.";

/**
 * Ask, and hand each event to `onEvent` as it arrives. Resolves once the turn has ended with an
 * answer or an error event; a stream that closes before either rejects, since what came may be
 * only part of an answer.
 */
export async function askStreaming(
  sessionId: string,
  question: string,
  onEvent: (event: TurnEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(
    `${BACKEND}/chats/${encodeURIComponent(sessionId)}/messages/stream`,
    {
      method: "POST",
      headers: { "content-type": "application/json", accept: "text/event-stream" },
      body: JSON.stringify({ question }),
      signal,
    },
  );
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => null);
    throw new ApiError(detailOf(body, response.status), response.status);
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let ended = false;
  const pass = (event: TurnEvent) => {
    if (event.kind === "answer" || event.kind === "error") ended = true;
    onEvent(event);
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    const { events, rest } = parseEvents(buffer + value);
    buffer = rest;
    events.forEach(pass);
  }
  parseEvents(buffer + "\n\n").events.forEach(pass);
  if (!ended) throw new Error(CUT_SHORT);
}

/** A scope handed over from the Candidates page: who a new conversation will be about. */
export interface AskScope {
  ids: string[];
  /** "the selected candidates", "the list", or a candidate's name. */
  label: string;
  /** How many the list matched, when that was more than a conversation can be about. */
  matched?: number;
  /** A group from the library (everyone, a position…) rather than a list the filters made. */
  group?: boolean;
}

/** The most candidates one conversation is started about; past it, the list's first ones. */
export const SCOPE_CEILING = 2_000;
/** Past this many, an answer counts and ranks rather than compares closely. */
export const MANY_CANDIDATES = 40;

const HANDOVER = "cvscan:ask";

export function handOver(scope: AskScope) {
  sessionStorage.setItem(HANDOVER, JSON.stringify(scope));
}

export function takeHandover(): AskScope | null {
  try {
    const raw = sessionStorage.getItem(HANDOVER);
    if (!raw) return null;
    const scope = JSON.parse(raw) as AskScope;
    return Array.isArray(scope.ids) && scope.ids.length ? scope : null;
  } catch {
    return null;
  }
}

export function clearHandover() {
  sessionStorage.removeItem(HANDOVER);
}
