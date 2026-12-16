import Link from "next/link";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { cn } from "cn";

/**
 * Where a link in model-written text may point: the web, mail, or a candidate in this app. Anything
 * else (javascript:, data:, a relative path elsewhere) is dropped to plain text. react-markdown
 * already refuses dangerous protocols; this narrows it further to what an answer needs.
 */
export function safeHref(url: string): string | null {
  const href = url.trim();
  if (/^\/candidates\/[A-Za-z0-9_-]+(\?[^#]*)?$/.test(href)) return href;
  try {
    const parsed = new URL(href);
    return ["http:", "https:", "mailto:"].includes(parsed.protocol) ? href : null;
  } catch {
    return null;
  }
}

const COMPONENTS: Components = {
  h1: ({ children }) => <h3 className="pt-1 text-[15px] font-semibold">{children}</h3>,
  h2: ({ children }) => <h3 className="pt-1 text-[15px] font-semibold">{children}</h3>,
  h3: ({ children }) => <h4 className="pt-1 font-medium">{children}</h4>,
  h4: ({ children }) => <h4 className="pt-1 font-medium">{children}</h4>,
  h5: ({ children }) => <h4 className="pt-1 font-medium">{children}</h4>,
  h6: ({ children }) => <h4 className="pt-1 font-medium">{children}</h4>,
  p: ({ children }) => <p>{children}</p>,
  ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
  li: ({ children }) => <li className="[&>ol]:mt-1 [&>ul]:mt-1">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  blockquote: ({ children }) => (
    <blockquote className="border-l-2 pl-3 text-muted-foreground">{children}</blockquote>
  ),
  hr: () => <hr className="border-border" />,
  a: ({ href, children }) => {
    const safe = href ? safeHref(href) : null;
    if (!safe) return <>{children}</>;
    const style = "text-primary underline underline-offset-2 hover:no-underline";
    if (safe.startsWith("/")) {
      return (
        <Link href={safe} className={style}>
          {children}
        </Link>
      );
    }
    return (
      <a href={safe} target="_blank" rel="noopener noreferrer" className={style}>
        {children}
      </a>
    );
  },
  img: ({ alt }) => <>{alt}</>,
  pre: ({ children }) => (
    <pre className="overflow-x-auto rounded-md bg-muted/60 p-3 text-[12.5px] leading-snug [&_code]:bg-transparent [&_code]:p-0">
      {children}
    </pre>
  ),
  code: ({ children, className }) => (
    <code className={cn("rounded bg-muted px-1 py-0.5 font-mono text-[0.9em]", className)}>
      {children}
    </code>
  ),
  table: ({ children }) => (
    <div className="overflow-x-auto rounded-md border">
      <table className="w-full border-collapse text-[13px]">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-muted/40">{children}</thead>,
  th: ({ children, style }) => (
    <th
      style={style}
      className="border-b px-2.5 py-1.5 text-left font-medium whitespace-nowrap [&:not(:last-child)]:border-r"
    >
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td
      style={style}
      className="border-t px-2.5 py-1.5 align-top tabular-nums [&:not(:last-child)]:border-r"
    >
      {children}
    </td>
  ),
};

/**
 * Model-written Markdown (GitHub-flavoured: tables, lists, code, links), rendered as React
 * elements. No raw HTML is passed through (no rehype-raw), and links are narrowed by `safeHref`.
 * Partial text while an answer streams renders the same way, so it settles in place.
 */
export function Markdown({ text, className }: { text: string; className?: string }) {
  return (
    <div className={cn("space-y-3 text-sm leading-relaxed break-words", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={COMPONENTS}
        urlTransform={(url) => safeHref(url) ?? ""}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
