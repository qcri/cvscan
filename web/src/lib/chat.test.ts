import { afterEach, expect, it, vi } from "vitest";
import { askStreaming, CUT_SHORT, parseEvents, type TurnEvent } from "./chat";

function streamOf(...chunks: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

afterEach(() => vi.unstubAllGlobals());

it("reads events split across chunks", () => {
  const { events, rest } = parseEvents('event: text\ndata: {"text":"Hi"}\n\nevent: te');
  expect(events).toEqual([{ kind: "text", text: "Hi" }]);
  expect(rest).toBe("event: te");
});

it("resolves once the answer arrives", async () => {
  vi.stubGlobal("fetch", async () =>
    streamOf(
      'event: text\ndata: {"text":"Hel"}\n\n',
      'event: answer\ndata: {"text":"Hello","ok":true}\n\n',
    ),
  );
  const seen: TurnEvent[] = [];
  await askStreaming("s", "q", (event) => seen.push(event));
  expect(seen.map((event) => event.kind)).toEqual(["text", "answer"]);
});

it("treats a stream that ends before its answer as cut short, after passing on what came", async () => {
  vi.stubGlobal("fetch", async () => streamOf('event: text\ndata: {"text":"Partial"}\n\n'));
  const seen: TurnEvent[] = [];
  await expect(askStreaming("s", "q", (event) => seen.push(event))).rejects.toThrow(CUT_SHORT);
  expect(seen).toEqual([{ kind: "text", text: "Partial" }]);
});

it("ends normally on an error event", async () => {
  vi.stubGlobal("fetch", async () => streamOf('event: error\ndata: {"detail":"No model"}\n\n'));
  const seen: TurnEvent[] = [];
  await askStreaming("s", "q", (event) => seen.push(event));
  expect(seen).toEqual([{ kind: "error", detail: "No model" }]);
});
