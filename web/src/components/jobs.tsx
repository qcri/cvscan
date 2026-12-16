"use client";

import { CheckCircle2, CircleAlert, Loader2 } from "lucide-react";
import Link from "next/link";
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/**
 * Work that takes a while -- an import, research, an interview -- runs while the reviewer carries
 * on: a quiet indicator in the top bar while it runs, a toast when it ends. Nothing blocks the page.
 * The work itself is one request held open by the API; this keeps it alive across pages of the
 * app, not across a reload.
 */
export type JobState = "running" | "done" | "failed";

export interface Job {
  id: number;
  label: string;
  /** What sort of work, so a page can list its own (the Library lists imports). */
  kind?: string;
  /** What the work returned, for a page that shows more than the summary. */
  detail?: unknown;
  state: JobState;
  /** One line when it ends: what it did, or why it could not. */
  summary?: string;
  href?: string;
  started: number;
}

export interface Outcome {
  summary: string;
  href?: string;
  /** A finished job that is still worth a look, e.g. an import with failed files. */
  warn?: boolean;
  detail?: unknown;
}

interface Jobs {
  jobs: Job[];
  start: (label: string, run: () => Promise<Outcome>, kind?: string) => Promise<Outcome | null>;
}

const JobsContext = createContext<Jobs | null>(null);
const KEPT = 8;

/**
 * The jobs worth keeping: every one still running (whose end must find its entry, and which
 * `useRunning` must see), and the latest KEPT that have ended. Newest first.
 */
export function kept(jobs: Job[], most = KEPT): Job[] {
  let ended = 0;
  return jobs.filter((job) => job.state === "running" || ++ended <= most);
}

export function JobsProvider({ children }: { children: ReactNode }) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const next = useRef(1);

  const start = useCallback(async (label: string, run: () => Promise<Outcome>, kind?: string) => {
    const id = next.current++;
    setJobs((current) =>
      kept([{ id, label, kind, state: "running" as const, started: Date.now() }, ...current]),
    );
    const settle = (change: Partial<Job>) =>
      setJobs((current) =>
        kept(current.map((job) => (job.id === id ? { ...job, ...change } : job))),
      );
    try {
      const outcome = await run();
      settle({
        state: "done",
        summary: outcome.summary,
        href: outcome.href,
        detail: outcome.detail,
      });
      (outcome.warn ? toast.warning : toast.success)(label, { description: outcome.summary });
      return outcome;
    } catch (error) {
      const summary = error instanceof Error ? error.message : String(error);
      settle({ state: "failed", summary });
      toast.error(label, { description: summary });
      return null;
    }
  }, []);

  const value = useMemo(() => ({ jobs, start }), [jobs, start]);
  return <JobsContext.Provider value={value}>{children}</JobsContext.Provider>;
}

export function useJobs(): Jobs {
  const jobs = useContext(JobsContext);
  if (!jobs) throw new Error("useJobs outside JobsProvider");
  return jobs;
}

/** Whether a job with this label is running, so its button can say so instead of starting another. */
export function useRunning(label: string): boolean {
  return useJobs().jobs.some((job) => job.label === label && job.state === "running");
}

const ICON = {
  running: <Loader2 className="size-3.5 animate-spin text-muted-foreground" aria-hidden />,
  done: <CheckCircle2 className="size-3.5 text-tone-strong" aria-hidden />,
  failed: <CircleAlert className="size-3.5 text-destructive" aria-hidden />,
};

/** The top bar's indicator: absent until there is a job, a spinner and a count while any runs. */
export function JobsIndicator() {
  const { jobs } = useJobs();
  if (!jobs.length) return null;
  const running = jobs.filter((job) => job.state === "running").length;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="sm"
          className="h-8 gap-1.5 px-2 text-xs text-muted-foreground"
          aria-label={running ? `${running} running` : "Recent work"}
          data-testid="jobs-indicator"
        >
          {running ? ICON.running : ICON.done}
          <span className="tabular max-sm:sr-only">{running ? `${running} running` : "Done"}</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0">
        <ul className="divide-y text-sm">
          {jobs.map((job) => (
            <li key={job.id} className="flex gap-2.5 px-3 py-2.5">
              <span className="mt-0.5">{ICON[job.state]}</span>
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{job.label}</p>
                <p className="text-xs text-muted-foreground">
                  {job.state === "running" ? "Running…" : job.summary}
                </p>
                {job.href && job.state === "done" && (
                  <Link href={job.href} className="text-xs text-primary hover:underline">
                    Open
                  </Link>
                )}
              </div>
            </li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  );
}
