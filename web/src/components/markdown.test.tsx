import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown, safeHref } from "./markdown";

const ANSWER = `## Who fits

| Candidate | Years | Featured |
|---|---:|---|
| Chen Wei | 12.4 | yes |
| Amina Rahman | 7.2 | no |

1. First, the engineers
   - Daniel Okafor
     - led a migration
2. Then the scientists

See [the paper](https://example.org/paper) or [mail](mailto:a@example.org), or
[a candidate](/candidates/abc123). This is **bold**, this *italic*, this \`inline\`.

\`\`\`python
df.groupby("employer").size()
\`\`\`

> A quoted line

---
`;

const html = renderToStaticMarkup(<Markdown text={ANSWER} />);

describe("Markdown answers", () => {
  it("renders a GFM table", () => {
    expect(html).toContain("<table");
    expect(html).toMatch(/<th[^>]*>Candidate<\/th>/);
    expect(html).toMatch(/<td[^>]*>Chen Wei<\/td>/);
  });

  it("keeps numbered lists numbered and nests lists", () => {
    expect(html).toMatch(/<ol[^>]*>\s*<li/);
    expect(html).toMatch(/<ol[\s\S]*<ul[\s\S]*<ul[\s\S]*led a migration/);
  });

  it("renders links, bold, italic, inline code, code blocks, quotes and rules", () => {
    expect(html).toContain('href="https://example.org/paper"');
    expect(html).toContain('target="_blank"');
    expect(html).toContain('rel="noopener noreferrer"');
    expect(html).toContain('href="mailto:a@example.org"');
    expect(html).toContain('href="/candidates/abc123"');
    expect(html).toMatch(/<strong[^>]*>bold<\/strong>/);
    expect(html).toContain("<em>italic</em>");
    expect(html).toMatch(/<code[^>]*>inline<\/code>/);
    expect(html).toMatch(/<pre[^>]*><code[^>]*language-python[^>]*>df\.groupby/);
    expect(html).toContain("<blockquote");
    expect(html).toContain("<hr");
    expect(html).toMatch(/<h3[^>]*>Who fits<\/h3>/);
  });

  it("passes no raw HTML and no unsafe links", () => {
    const raw = renderToStaticMarkup(
      <Markdown text={"<script>alert(1)</script>\n\nan <b>x</b>"} />,
    );
    expect(raw).not.toContain("<script");
    expect(raw).not.toContain("<b>");
    const links = renderToStaticMarkup(
      <Markdown
        text={"[go](javascript:alert(1)) and [rel](../etc) and [img](data:text/html,hi)"}
      />,
    );
    expect(links).not.toContain("<a");
    expect(links).not.toContain("javascript:");
    expect(links).toContain("go");
  });

  it("renders partial streaming text without throwing", () => {
    expect(renderToStaticMarkup(<Markdown text={"| a | b |\n|---|"} />)).toContain("a");
    expect(renderToStaticMarkup(<Markdown text={"**unfinished"} />)).toContain("unfinished");
  });
});

describe("safeHref", () => {
  it("allows the web, mail and candidate links only", () => {
    expect(safeHref("https://x.org")).toBe("https://x.org");
    expect(safeHref("mailto:a@b.c")).toBe("mailto:a@b.c");
    expect(safeHref("/candidates/abc")).toBe("/candidates/abc");
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,hi")).toBeNull();
    expect(safeHref("/library")).toBeNull();
  });
});
