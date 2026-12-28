"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CalendarClock, LoaderCircle, ShieldAlert, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { LoadFailed, Rows } from "@/components/people/records-page";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { ApiError, api, detailOf, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useSession } from "@/lib/queries";

type PolicyView = components["schemas"]["PolicyView"];
type PreviewView = components["schemas"]["PreviewView"];
type RunView = components["schemas"]["RunView"];
type Period = number | "keep" | null;
type Mode = "unset" | "keep" | "days";

/** What each setting is called on this page: what people recognise, not the stored name. */
const NAMES: Record<string, string> = {
  records: "Candidate records",
  case_content: "Case content",
  case_history: "Case history",
  research: "Research and interviews",
  chats: "Conversations",
  events: "Events and logs",
  backups: "Backups kept for",
};

/** The chosen option, plainly marked: a faint tint is easy to miss across seven rows. */
const ON =
  "px-3 data-[state=on]:border-primary data-[state=on]:bg-primary data-[state=on]:text-primary-foreground";

/** What a run invalidates in the browser: anything that can list a person or a case. */
const AFTER_RUN = ["candidates", "candidate", "facets", "cases", "case", "chats", "chat", "holds"];

function modeOf(period: Period): Mode {
  return period === null ? "unset" : period === "keep" ? "keep" : "days";
}

function describe(period: Period): string {
  if (period === null) return "not set";
  if (period === "keep") return "keep";
  return period === 1 ? "1 day" : `${period} days`;
}

type Periods = Record<string, Period>;

function periodsOf(policy: PolicyView): Periods {
  return Object.fromEntries(policy.settings.map((one) => [one.name, one.period ?? null]));
}

function same(one: Periods, other: Periods): boolean {
  return Object.keys({ ...one, ...other }).every((name) => one[name] === other[name]);
}

function Settings({
  policy,
  onDirty,
  onProposal,
}: {
  policy: PolicyView;
  onDirty: (dirty: boolean) => void;
  /** The draft while it differs from what is stored and every period in it is valid. */
  onProposal: (draft: Periods | null) => void;
}) {
  const client = useQueryClient();
  const stored = periodsOf(policy);
  // What the draft was started from. While the form is untouched it follows the server; once
  // edited, a save by another admin leaves the draft alone and shows theirs beside it.
  const [base, setBase] = useState({ revision: policy.revision, periods: stored });
  const [draft, setDraft] = useState<Periods>(stored);
  // Days typed but not yet valid stay as text, so a half-typed number is never saved as another.
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const pristine = same(draft, base.periods) && Object.keys(typed).length === 0;
  const [seen, setSeen] = useState(policy.revision);
  if (seen !== policy.revision) {
    // A newer policy arrived (adjusting state to new props during render, as React documents).
    setSeen(policy.revision);
    if (pristine) {
      setBase({ revision: policy.revision, periods: stored });
      setDraft(stored);
    }
  }
  const conflict = base.revision !== policy.revision;

  const invalid = Object.entries(typed).filter(
    ([, text]) => !/^\d+$/.test(text) || Number(text) < 1 || Number(text) > 36500,
  );
  const changed = !same(draft, stored);

  // Run now waits while the form says something the server does not: a run would apply the
  // stored periods, not the ones on screen.
  useEffect(
    () => onDirty(changed || saving || invalid.length > 0 || conflict),
    [changed, saving, invalid.length, conflict, onDirty],
  );
  useEffect(
    () => onProposal(changed && invalid.length === 0 ? draft : null),
    [changed, invalid.length, draft, onProposal],
  );

  function useTheirs() {
    setBase({ revision: policy.revision, periods: stored });
    setDraft(stored);
    setTyped({});
    setError(null);
  }

  function choose(name: string, mode: Mode) {
    setError(null);
    if (mode === "unset" || mode === "keep") {
      setTyped((now) => Object.fromEntries(Object.entries(now).filter(([key]) => key !== name)));
      setDraft((now) => ({ ...now, [name]: mode === "keep" ? "keep" : null }));
      return;
    }
    const current = draft[name];
    const days = typeof current === "number" ? current : 365;
    setDraft((now) => ({ ...now, [name]: days }));
    setTyped((now) => ({ ...now, [name]: String(days) }));
  }

  function type(name: string, text: string) {
    setError(null);
    setTyped((now) => ({ ...now, [name]: text }));
    if (/^\d+$/.test(text) && Number(text) >= 1 && Number(text) <= 36500)
      setDraft((now) => ({ ...now, [name]: Number(text) }));
  }

  async function save() {
    setSaving(true);
    setError(null);
    try {
      // Saved over the revision on screen: after a conflict, that is theirs, which the admin has
      // now seen beside their own; another save in between is refused again.
      const answer = await api.PUT("/retention", {
        body: { periods: draft, revision: conflict ? policy.revision : base.revision },
      });
      if (answer.response.status === 409) {
        await client.invalidateQueries({ queryKey: ["retention"] });
        return; // the newer periods load; the draft stays, with theirs beside it
      }
      if (!answer.response.ok || !answer.data)
        throw new ApiError(detailOf(answer.error, answer.response.status), answer.response.status);
      toast.success("Retention periods saved");
      const saved = periodsOf(answer.data);
      setBase({ revision: answer.data.revision, periods: saved });
      setDraft(saved);
      setTyped({});
      await client.invalidateQueries({ queryKey: ["retention"] });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section aria-labelledby="retention-periods" className="space-y-3">
      <div>
        <h2 id="retention-periods" className="text-base font-semibold">
          Periods
        </h2>
        <p className="text-sm text-muted-foreground">
          Each counts from the date named. Not set means nothing goes under it.
        </p>
      </div>
      {conflict && (
        <Alert data-testid="retention-conflict">
          <ShieldAlert />
          <AlertTitle>Another admin changed the periods while you were editing</AlertTitle>
          <AlertDescription className="flex flex-wrap items-center gap-3">
            <span>
              Your changes are kept below, each beside what they saved. Save again to apply yours.
            </span>
            <Button variant="outline" size="sm" onClick={useTheirs}>
              Use theirs
            </Button>
          </AlertDescription>
        </Alert>
      )}
      <ul className="divide-y rounded-md border" data-testid="retention-settings">
        {policy.settings.map((one) => {
          const value = draft[one.name];
          const mode = modeOf(value);
          const bad = invalid.some(([name]) => name === one.name);
          return (
            <li
              key={one.name}
              className="grid gap-3 p-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center"
            >
              <div className="min-w-0">
                <div className="text-sm font-medium">{NAMES[one.name] ?? one.name}</div>
                <div className="text-xs text-muted-foreground">{one.covers}</div>
                {conflict && stored[one.name] !== value && (
                  <div className="text-xs font-medium text-amber-700 dark:text-amber-400">
                    They saved: {describe(stored[one.name])}
                  </div>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <ToggleGroup
                  type="single"
                  variant="outline"
                  size="sm"
                  value={mode}
                  disabled={saving}
                  onValueChange={(next) => next && choose(one.name, next as Mode)}
                  aria-label={`${NAMES[one.name] ?? one.name}: how long`}
                >
                  <ToggleGroupItem value="unset" className={ON}>
                    Not set
                  </ToggleGroupItem>
                  <ToggleGroupItem value="keep" className={ON}>
                    Keep
                  </ToggleGroupItem>
                  <ToggleGroupItem value="days" className={ON}>
                    Days
                  </ToggleGroupItem>
                </ToggleGroup>
                {mode === "days" && (
                  <Input
                    inputMode="numeric"
                    aria-label={`${NAMES[one.name] ?? one.name}: days`}
                    aria-invalid={bad || undefined}
                    className="h-8 w-24 tabular-nums"
                    disabled={saving}
                    value={typed[one.name] ?? String(value)}
                    onChange={(event) => type(one.name, event.target.value.trim())}
                  />
                )}
                {mode === "days" && <span className="text-sm text-muted-foreground">days</span>}
              </div>
            </li>
          );
        })}
      </ul>
      {invalid.length > 0 && (
        <p className="text-sm text-destructive">A period is a whole number of days, 1 to 36500.</p>
      )}
      {error && (
        <Alert variant="destructive">
          <ShieldAlert />
          <AlertTitle>Not saved</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      <div className="flex items-center gap-3">
        <Button
          onClick={save}
          disabled={!changed || saving || invalid.length > 0}
          data-testid="retention-save"
        >
          {saving && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
          {conflict ? "Save yours instead" : "Save periods"}
        </Button>
        {changed && !saving && (
          <span className="text-xs text-muted-foreground">Unsaved changes</span>
        )}
      </div>
    </section>
  );
}

function stays(protectedBy: Record<string, number>): string {
  return Object.entries(protectedBy)
    .map(([why, count]) => `${why.charAt(0).toUpperCase()}${why.slice(1)} (${count})`)
    .join(" · ");
}

function Due({
  preview,
  proposed,
  busy,
  problem,
  blocked,
  onRan,
}: {
  preview: PreviewView;
  /** The preview is of unsaved periods: what they would remove if saved. */
  proposed: boolean;
  /** Newer figures are on their way: these are dimmed. */
  busy: boolean;
  /** Why the unsaved periods cannot be saved, if the server says so. */
  problem: string | null;
  blocked: boolean;
  onRan: () => void;
}) {
  // The revision the admin is confirming, fixed when the dialog opens: a newer preview closes it
  // rather than silently changing what the button runs.
  const [confirmed, setConfirmed] = useState<number | null>(null);
  const [running, setRunning] = useState(false);
  const confirming = confirmed !== null && confirmed === preview.policy.revision && !blocked;
  const total = preview.groups.reduce((sum, one) => sum + one.due, 0);
  const due = preview.groups.filter((one) => one.due > 0);

  async function run(revision: number) {
    setRunning(true);
    try {
      const answer = await api.POST("/retention/run", { body: { revision } });
      if (answer.response.status === 409) {
        toast.error("The periods changed", {
          description: "Another admin changed them since this was worked out. Here it is again.",
        });
        return;
      }
      if (!answer.response.ok || !answer.data)
        throw new ApiError(detailOf(answer.error, answer.response.status), answer.response.status);
      const { counts, labels, error } = answer.data;
      const removed = Object.entries(counts).map(
        ([name, count]) => `${labels[name] ?? name}: ${count}`,
      );
      if (error)
        toast.warning("The run stopped", {
          description: `Because ${error}. ${removed.length ? `Removed before it stopped: ${removed.join(" · ")}.` : "Nothing was removed."}`,
        });
      else
        toast.success("Retention ran", { description: removed.join(" · ") || "Nothing was due." });
    } catch (caught) {
      toast.error("The run did not finish", {
        description: `${caught instanceof Error ? caught.message : String(caught)} What it removed before stopping is in the runs below.`,
      });
    } finally {
      setRunning(false);
      setConfirmed(null);
      onRan();
    }
  }

  return (
    <section aria-labelledby="retention-due" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="retention-due" className="text-base font-semibold">
            {proposed ? "If you save these periods" : "Due now"}
          </h2>
          <p className="text-sm text-muted-foreground" data-testid="retention-due-note">
            {proposed
              ? `Not saved yet: what they would remove as of ${preview.at.slice(0, 16).replace("T", " ")} UTC. Once saved, the daily run takes it.`
              : `As of ${preview.at.slice(0, 16).replace("T", " ")} UTC. The daily run takes these by itself.`}
          </p>
          {problem && <p className="text-sm text-destructive">{problem}</p>}
        </div>
        <div className="flex flex-col items-end gap-1">
          <Button
            variant="outline"
            disabled={total === 0 || running || blocked}
            onClick={() => setConfirmed(preview.policy.revision)}
            data-testid="retention-run"
          >
            <Trash2 data-icon="inline-start" />
            Run now
          </Button>
          {blocked && total > 0 && !proposed && (
            <span className="text-xs text-muted-foreground">
              Save or undo the period changes first.
            </span>
          )}
        </div>
      </div>
      <div
        aria-busy={busy || undefined}
        className={busy ? "opacity-60 transition-opacity" : undefined}
      >
        {preview.groups.length === 0 ? (
          <p className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">
            {proposed ? "Nothing would be due." : "Nothing is due."}
          </p>
        ) : (
          <>
            <ul className="divide-y rounded-md border sm:hidden">
              {preview.groups.map((one) => (
                <li key={`${one.kind}-${one.unit_id}`} className="space-y-1 p-3 text-sm">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{one.label}</span>
                    <span className="tabular-nums">{one.due}</span>
                  </div>
                  {one.unit_name && (
                    <div className="text-xs text-muted-foreground">{one.unit_name}</div>
                  )}
                  {Object.keys(one.protected).length > 0 && (
                    <div className="text-xs text-amber-700 dark:text-amber-400">
                      Stays: {stays(one.protected)}
                    </div>
                  )}
                </li>
              ))}
            </ul>
            <div className="hidden rounded-md border sm:block">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>What</TableHead>
                    <TableHead>Unit</TableHead>
                    <TableHead className="text-right">Goes</TableHead>
                    <TableHead>Stays, and why</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {preview.groups.map((one) => (
                    <TableRow key={`${one.kind}-${one.unit_id}`} data-testid="retention-group">
                      <TableCell className="font-medium">{one.label}</TableCell>
                      <TableCell className="text-muted-foreground">
                        {one.unit_name ?? "—"}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{one.due}</TableCell>
                      <TableCell className="text-sm text-amber-700 dark:text-amber-400">
                        {stays(one.protected) || <span className="text-muted-foreground">—</span>}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </>
        )}
      </div>
      <AlertDialog
        open={confirming}
        onOpenChange={(open) => !running && !open && setConfirmed(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Run retention now?</AlertDialogTitle>
            <AlertDialogDescription>
              What goes cannot be brought back. Counted at {preview.at.slice(11, 16)} UTC. The run
              removes what is due when it runs, and checks each item first: anything that has gained
              a hold, an open case or new activity stays.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <ul className="space-y-1 text-sm">
            {due.map((one) => (
              <li key={`${one.kind}-${one.unit_id}`} className="flex justify-between gap-3">
                <span>
                  {one.label}
                  {one.unit_name ? ` · ${one.unit_name}` : ""}
                </span>
                <span className="tabular-nums">{one.due}</span>
              </li>
            ))}
          </ul>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={running}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={running}
              onClick={(event) => {
                event.preventDefault();
                if (confirmed !== null) void run(confirmed);
              }}
              data-testid="retention-confirm"
            >
              {running && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
              Run retention
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

function Runs({ runs }: { runs: RunView[] }) {
  return (
    <section aria-labelledby="retention-runs" className="space-y-3">
      <h2 id="retention-runs" className="text-base font-semibold">
        Runs
      </h2>
      {runs.length === 0 ? (
        <p className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">
          No runs yet.
        </p>
      ) : (
        <ul className="divide-y rounded-md border" data-testid="retention-run-list">
          {runs.map((one) => {
            const removed = Object.entries(one.counts);
            return (
              <li key={one.id} className="space-y-1 p-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <CalendarClock className="size-3.5 text-muted-foreground" aria-hidden />
                  <span className="tabular-nums">
                    {one.started_at.slice(0, 16).replace("T", " ")}
                  </span>
                  <span className="text-muted-foreground">by {one.by}</span>
                  {one.error ? (
                    <Badge variant="destructive">Stopped: {one.error}</Badge>
                  ) : !one.finished_at ? (
                    <Badge variant="secondary">Running or interrupted</Badge>
                  ) : null}
                </div>
                <div className="text-xs text-muted-foreground">
                  {removed.length
                    ? removed
                        .map(([name, count]) => `${one.labels[name] ?? name}: ${count}`)
                        .join(" · ")
                    : one.error
                      ? "Nothing was removed before it stopped."
                      : one.finished_at
                        ? "Nothing was due."
                        : "Nothing removed yet."}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export function RetentionPage() {
  const session = useSession();
  const client = useQueryClient();
  const admin = session.data?.user?.role === "admin";
  const preview = useQuery({
    queryKey: ["retention", "preview"],
    queryFn: async () => unwrap(await api.GET("/retention/preview")),
    enabled: admin,
  });
  const runs = useQuery({
    queryKey: ["retention", "runs"],
    queryFn: async () => unwrap(await api.GET("/retention/runs")),
    enabled: admin,
  });

  const [dirty, setDirty] = useState(false);
  const [proposal, setProposal] = useState<Record<string, Period> | null>(null);
  // What the unsaved periods would remove: shown in place of what is due, so an admin sees the
  // effect of a period before it can act.
  const proposed = useQuery({
    queryKey: ["retention", "proposal", proposal],
    queryFn: async () =>
      unwrap(await api.POST("/retention/preview", { body: { periods: proposal ?? {} } })),
    enabled: admin && proposal !== null,
    placeholderData: keepPreviousData,
    retry: false,
  });

  if (session.data && !admin) {
    return (
      <main className="mx-auto w-full max-w-xl flex-1 px-4 py-16 text-sm text-muted-foreground sm:px-6">
        Only admins see this page.
      </main>
    );
  }

  function ran() {
    for (const key of AFTER_RUN) void client.invalidateQueries({ queryKey: [key] });
    void client.invalidateQueries({ queryKey: ["retention"] });
  }

  const policy = preview.data?.policy;
  // An unsaved proposal's figures, never labelled as what is due now. While a newer proposal is
  // being worked out the last one stays on screen, dimmed, rather than flashing back.
  const showProposal = proposal !== null && Boolean(proposed.data) && !proposed.isError;
  return (
    <main className="mx-auto w-full max-w-[960px] flex-1 space-y-8 px-4 py-6 sm:px-6">
      <div className="space-y-1">
        <Button variant="ghost" size="sm" asChild className="-ml-2 text-muted-foreground">
          <Link href="/people">
            <ArrowLeft data-icon="inline-start" />
            People
          </Link>
        </Button>
        <h1 className="text-lg font-semibold tracking-tight">Data retention</h1>
        <p className="text-sm text-muted-foreground">
          How long cvscan keeps personal data, and what goes by itself once that time is up. Nothing
          on legal hold goes, nor a candidate&apos;s records or research while a case about them is
          open. See{" "}
          <a
            className="underline underline-offset-2"
            href="https://github.com/qcri/cvscan/blob/main/docs/retention.md"
            target="_blank"
            rel="noreferrer"
          >
            how retention works
          </a>
          .
        </p>
      </div>
      {preview.isError && (
        // Above what is already shown, if anything is: never an empty page for a failed refresh.
        <LoadFailed
          what="the retention settings"
          error={preview.error}
          shown={Boolean(preview.data)}
          retry={() => void preview.refetch()}
        />
      )}
      {preview.isPending ? (
        <Rows count={6} />
      ) : !preview.data || !policy ? null : (
        <>
          {!policy.set_up && (
            <Alert data-testid="retention-unset">
              <ShieldAlert />
              <AlertTitle>Retention is not set up</AlertTitle>
              <AlertDescription>
                Nothing is removed by it until you set a period. Expired sign-ins and unused invites
                still go a month after they lapse, and accepted invites a year after use.
              </AlertDescription>
            </Alert>
          )}
          <Settings policy={policy} onDirty={setDirty} onProposal={setProposal} />
          <Due
            preview={showProposal && proposed.data ? proposed.data : preview.data}
            proposed={showProposal}
            busy={showProposal && proposed.isPlaceholderData}
            problem={proposal !== null && proposed.isError ? proposed.error.message : null}
            blocked={dirty}
            onRan={ran}
          />
        </>
      )}
      {runs.isError && (
        <LoadFailed
          what="the runs"
          error={runs.error}
          shown={Boolean(runs.data)}
          retry={() => void runs.refetch()}
        />
      )}
      {runs.isPending ? <Rows count={2} /> : runs.data ? <Runs runs={runs.data} /> : null}
    </main>
  );
}
