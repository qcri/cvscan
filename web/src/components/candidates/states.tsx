"use client";

import { CloudOff, RotateCw, SearchX, Upload } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/client";

export function CardSkeletons({ count = 4 }: { count?: number }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading candidates">
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="rounded-lg border bg-card px-4 py-3.5">
          <div className="flex gap-8">
            <div className="flex-1 space-y-2">
              <Skeleton className="h-4 w-48" />
              <Skeleton className="h-3 w-80 max-w-full" />
            </div>
            <Skeleton className="hidden h-8 w-36 md:block" />
          </div>
          <Skeleton className="mt-3 h-3 w-full" />
          <Skeleton className="mt-1.5 h-3 w-4/6" />
        </div>
      ))}
    </div>
  );
}

/** A quiet, centred statement with one way forward. */
export function Notice({
  icon,
  title,
  children,
  action,
}: {
  icon: ReactNode;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center rounded-xl border border-dashed bg-card/60 px-6 py-14 text-center">
      <div className="mb-3 flex size-10 items-center justify-center rounded-full bg-muted text-muted-foreground [&_svg]:size-5">
        {icon}
      </div>
      <h2 className="text-[15px] font-semibold">{title}</h2>
      {children && <div className="mt-1 max-w-md text-sm text-muted-foreground">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function LoadError({ error, onRetry }: { error: Error; onRetry: () => void }) {
  const down = error instanceof ApiError && (error.unreachable || error.status >= 502);
  return (
    <Notice
      icon={<CloudOff />}
      title={down ? "The cvscan API is not answering" : "The candidates could not be loaded"}
      action={
        <Button variant="outline" onClick={onRetry}>
          <RotateCw data-icon="inline-start" />
          Try again
        </Button>
      }
    >
      {down
        ? "The list will come back when the service does. If this lasts, check that the API is running."
        : error.message}
    </Notice>
  );
}

export function NoMatches({
  onClearSearch,
  onReset,
}: {
  /** Absent when there is no search text to clear. */
  onClearSearch?: () => void;
  onReset: () => void;
}) {
  return (
    <Notice
      icon={<SearchX />}
      title="No candidates match"
      action={
        <div className="flex gap-2">
          {onClearSearch && (
            <Button variant="outline" onClick={onClearSearch}>
              Clear search
            </Button>
          )}
          <Button variant={onClearSearch ? "ghost" : "outline"} onClick={onReset}>
            Reset all
          </Button>
        </div>
      }
    >
      Try a shorter search, another position, or fewer filters.
    </Notice>
  );
}

export function EmptyStore() {
  return (
    <Notice
      icon={<Upload />}
      title="No CVs yet"
      action={
        <Button variant="outline" asChild>
          <Link href="/library">Add CVs in the Library</Link>
        </Button>
      }
    >
      Nothing has been imported. Upload PDFs, scan a folder on the server, or build a profile from
      the web — or, from a shell, <code className="text-xs">cvscan ingest path/to/cvs/</code>.
    </Notice>
  );
}
