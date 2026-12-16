import type { Fact } from "@/lib/present";

/**
 * The facts under a name, separated by quiet dots. The dot trails each fact rather than leading
 * the next, so a line that wraps never starts with one.
 */
export function FactsLine({ facts }: { facts: Fact[] }) {
  return (
    <p className="tabular flex flex-wrap items-center gap-y-0.5 text-[13px] text-muted-foreground">
      {facts.map((fact) => (
        <span
          key={fact.key}
          title={fact.title}
          className="after:mx-1.5 after:text-muted-foreground/40 after:content-['·'] last:after:hidden"
        >
          {fact.before}
          {fact.strong && <span className="font-medium text-foreground">{fact.strong}</span>}
          {fact.after}
        </span>
      ))}
    </p>
  );
}
