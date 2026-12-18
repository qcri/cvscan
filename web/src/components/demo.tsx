// The public read-only demo (demo mode on the API): a banner on every page, and the note shown
// wherever a control that would change something or call a model has been taken away.
import type { ReactNode } from "react";
import { cn } from "cn";
import { useDemo } from "@/lib/queries";

export const REPOSITORY = "https://github.com/qcri/cvscan";
export const QUICK_START = `${REPOSITORY}#quick-start`;

/** A short line where a control would be: what the demo leaves out, and where to get the real thing. */
export function DemoNote({ children, className }: { children?: ReactNode; className?: string }) {
  return (
    <p className={cn("text-[13px] text-muted-foreground", className)} data-testid="demo-note">
      Read-only demo{children ? <> — {children}</> : null}.{" "}
      <a
        href={QUICK_START}
        target="_blank"
        rel="noreferrer"
        className="font-medium text-foreground underline underline-offset-2"
      >
        Run cvscan yourself
      </a>{" "}
      to use it on your own CVs.
    </p>
  );
}

/**
 * How tall the banner is, so a page sized to the window (Conversations) can leave room for it:
 * one line at every width, the explanation dropped on a phone rather than wrapped.
 */
export const BANNER_HEIGHT = "2rem";

/** The strip under the header in the demo, on every page; nothing anywhere else. */
export function DemoBanner() {
  const demo = useDemo();
  if (!demo) return null;
  return (
    <div
      className="overflow-hidden border-t bg-amber-50 text-amber-950"
      style={{ height: BANNER_HEIGHT }}
      data-testid="demo-banner"
    >
      <p className="mx-auto flex h-full max-w-[1440px] items-center gap-x-2 px-3 text-[13px] whitespace-nowrap sm:px-6">
        <span className="font-semibold">Demo · sample CVs</span>
        <span className="truncate text-amber-900/80 max-sm:hidden">
          Everyone here is fictional. Read-only: nothing can be changed and no model is called.
        </span>
        <a
          href={REPOSITORY}
          target="_blank"
          rel="noreferrer"
          className="ml-auto font-medium underline underline-offset-2"
        >
          cvscan on GitHub
        </a>
      </p>
    </div>
  );
}
