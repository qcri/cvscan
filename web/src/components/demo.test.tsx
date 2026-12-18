import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { JobsProvider } from "@/components/jobs";
import { LibraryPage } from "@/components/library/library-page";
import { TooltipProvider } from "@/components/ui/tooltip";
import { DemoBanner, DemoNote, QUICK_START, REPOSITORY } from "./demo";

const OFF = { ready: false, detail: "refused" };

/** The capabilities as the API reports them, demo or not, already in the cache. */
function rendered(node: ReactNode, demo: boolean): string {
  const client = new QueryClient();
  client.setQueryData(["capabilities"], {
    extraction: demo ? OFF : { ready: true, detail: "" },
    reviews: OFF,
    server_side_ingest: demo ? OFF : { ready: true, detail: "/cvs" },
    chat: OFF,
    research: OFF,
    web_search: demo ? OFF : { ready: true, detail: "" },
    embeddings: OFF,
    scholar: OFF,
    interview: OFF,
    featured: { ready: true, detail: "" },
    demo,
  });
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <JobsProvider>{node}</JobsProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

describe("the demo banner", () => {
  it("shows in the demo, linking to the repository", () => {
    const html = rendered(<DemoBanner />, true);
    expect(html).toContain("Demo · sample CVs");
    expect(html).toContain(`href="${REPOSITORY}"`);
  });

  it("is not there anywhere else", () => {
    expect(rendered(<DemoBanner />, false)).toBe("");
  });
});

describe("the demo note", () => {
  it("says what is off and links to the quick start", () => {
    const html = renderToStaticMarkup(<DemoNote>drafting calls a model</DemoNote>);
    expect(html).toContain("Read-only demo — drafting calls a model.");
    expect(html).toContain(`href="${QUICK_START}"`);
    expect(html).toContain('rel="noreferrer"');
  });
});

describe("the library in the demo", () => {
  it("offers no way to add CVs, and says why", () => {
    const html = rendered(<LibraryPage />, true);
    expect(html).toContain('data-testid="demo-note"');
    expect(html).not.toContain("Upload");
    expect(html).not.toMatch(/<input[^>]*type="file"/);
    expect(html).not.toContain("Scan");
  });

  it("keeps all three ways to add CVs outside the demo", () => {
    const html = rendered(<LibraryPage />, false);
    expect(html).not.toContain('data-testid="demo-note"');
    expect(html).toMatch(/<input[^>]*type="file"/);
  });
});
