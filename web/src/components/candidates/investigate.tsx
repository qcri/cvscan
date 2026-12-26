"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  CircleAlert,
  CircleCheck,
  CircleHelp,
  ExternalLink,
  Info,
  Loader2,
  Play,
  RotateCw,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { cn } from "cn";
import { DemoNote } from "@/components/demo";
import { IconButton } from "@/components/icon-button";
import { useJobs, useRunning } from "@/components/jobs";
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
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { api, ApiError, unwrap } from "@/lib/api/client";
import type {
  Candidate,
  Dossier,
  DossierReading,
  Exchange,
  Finding,
  Interview,
  InterviewBasisView,
  ResearchView,
} from "@/lib/api/types";
import {
  useCapabilities,
  useDemo,
  useChatsAbout,
  useInterview,
  useInterviewBasis,
  usePositions,
  useInterviewVersions,
  useResearch,
  useResearchVersions,
  useSession,
} from "@/lib/queries";
import { Heading } from "./detail-tabs";

export function when(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** A small neutral status: a word with an icon, never a colour alone. */
function State({ kind, children }: { kind: "checked" | "open" | "against"; children: ReactNode }) {
  const icon = {
    checked: <CircleCheck className="text-tone-strong" />,
    open: <CircleHelp className="text-muted-foreground" />,
    against: <CircleAlert className="text-tone-fair" />,
  }[kind];
  return (
    <span className="inline-flex h-5 items-center gap-1 rounded-md bg-muted px-1.5 text-[11px] font-medium text-foreground/80 [&_svg]:size-3">
      {icon}
      {children}
    </span>
  );
}

const VERDICT: Record<
  string,
  { kind: "checked" | "open" | "against"; label: string; why: string }
> = {
  stated: {
    kind: "checked",
    label: "Linked from the CV",
    why: "The CV gives this exact profile or handle.",
  },
  corroborated: { kind: "checked", label: "Corroborated", why: "A detail beyond the name agrees." },
  unconfirmed: {
    kind: "open",
    label: "Unconfirmed",
    why: "Only the name matches; it may be someone else.",
  },
  unrelated: { kind: "against", label: "Someone else", why: "Judged to be a different person." },
};

/** A notice: a sentence a reviewer should read before going on. Neutral, with an icon. */
function Notice({ tone = "info", children }: { tone?: "info" | "warn"; children: ReactNode }) {
  return (
    <p
      className={cn(
        "flex gap-2 rounded-md border px-3 py-2 text-[13px] leading-relaxed",
        tone === "warn"
          ? "border-tone-fair/40 bg-tone-fair/5"
          : "bg-muted/40 text-muted-foreground",
      )}
    >
      {tone === "warn" ? (
        <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-tone-fair" aria-hidden />
      ) : (
        <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      )}
      <span>{children}</span>
    </p>
  );
}

/**
 * One kind of investigation's versions: a picker, when each ran, delete, and run. The run is a
 * background job, so the reviewer can carry on while it takes its minute or two.
 */
/** What the demo says where the run button would be. */
const RUNS_A_MODEL = "running one calls a model, so this shows only what was prepared";

function Versions({
  title,
  versions,
  showing,
  onShow,
  runLabel,
  againLabel,
  running,
  onRun,
  onDelete,
  ready,
  extra,
}: {
  title: string;
  versions: { version: number; label: string }[];
  showing: number | null;
  onShow: (version: number) => void;
  runLabel: string;
  againLabel: string;
  running: boolean;
  onRun: () => void;
  onDelete: (version: number) => void;
  ready: boolean;
  /** Beside the run button: the interview's position picker. */
  extra?: ReactNode;
}) {
  const [deleting, setDeleting] = useState<number | null>(null);
  // The demo shows what is stored and offers nothing that writes or calls a model.
  const demo = useDemo();
  return (
    <div className="flex flex-wrap items-center gap-2">
      <h3 className="mr-auto text-sm font-semibold">{title}</h3>
      {versions.length > 0 && showing !== null && (
        <Select value={String(showing)} onValueChange={(value) => onShow(Number(value))}>
          <SelectTrigger
            className="h-8! w-auto max-w-full min-w-44 bg-card text-xs"
            aria-label={`${title} version`}
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent position="popper" align="end">
            {versions.map((one, index) => (
              <SelectItem key={one.version} value={String(one.version)}>
                {one.label}
                {index === 0 ? " · newest" : ""}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      {!demo && showing !== null && versions.length > 0 && (
        <IconButton
          label={`Delete version ${showing}`}
          size="icon-sm"
          onClick={() => setDeleting(showing)}
        >
          <Trash2 />
        </IconButton>
      )}
      {!demo && extra}
      {!demo && (
        <Button size="sm" variant="outline" onClick={onRun} disabled={running || !ready}>
          {running ? (
            <Loader2 className="animate-spin" data-icon="inline-start" />
          ) : versions.length ? (
            <RotateCw data-icon="inline-start" />
          ) : (
            <Play data-icon="inline-start" />
          )}
          {running ? "Running…" : versions.length ? againLabel : runLabel}
        </Button>
      )}
      <AlertDialog open={deleting !== null} onOpenChange={(open) => !open && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete version {deleting}?</AlertDialogTitle>
            <AlertDialogDescription>
              Only this version of the {title.toLowerCase()} goes. The other versions, and the
              candidate, stay.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (deleting !== null) onDelete(deleting);
                setDeleting(null);
              }}
            >
              Delete version {deleting}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** A link to a page a stranger wrote: only http(s), and never trusted with our referrer. */
function Outbound({ href, children }: { href: string; children: ReactNode }) {
  if (!/^https?:\/\//i.test(href)) return <span>{children}</span>;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer nofollow"
      className="inline-flex items-center gap-1 font-medium hover:underline"
    >
      {children}
      <ExternalLink className="size-3 shrink-0 text-muted-foreground" />
    </a>
  );
}

/** One public page and how firmly it is tied to the person. Shared with web-built profiles. */
export function SourceRow({
  state,
  label,
  kind,
  url,
  title,
  says,
  signals,
  against,
}: {
  state: "checked" | "open" | "against";
  label: string;
  kind: string;
  url: string;
  title: string;
  says: string;
  signals?: string[] | null;
  against?: string[] | null;
}) {
  return (
    <li className="space-y-1 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <State kind={state}>{label}</State>
        <span className="text-xs text-muted-foreground">{kind}</span>
      </div>
      <p className="text-sm">
        <Outbound href={url}>{title || url || "(no title)"}</Outbound>
      </p>
      {says && <p className="text-[13px] leading-relaxed text-foreground/85">{says}</p>}
      {(signals?.length ?? 0) > 0 && (
        <p className="text-xs text-muted-foreground">Because: {signals!.join("; ")}</p>
      )}
      {(against?.length ?? 0) > 0 && (
        <p className="text-xs text-muted-foreground">Against: {against!.join("; ")}</p>
      )}
    </li>
  );
}

function FindingRow({ finding }: { finding: Finding }) {
  const verdict = VERDICT[finding.verdict] ?? VERDICT.unconfirmed;
  return (
    <SourceRow
      state={verdict.kind}
      label={verdict.label}
      kind={finding.kind}
      url={finding.url}
      title={finding.title}
      says={finding.says}
      signals={finding.signals}
      against={finding.against}
    />
  );
}

const TONE_STATE: Record<string, "checked" | "open" | "against"> = {
  good: "checked",
  doubt: "against",
  plain: "open",
};

function GitHubSection({ github }: { github: NonNullable<Dossier["github"]> }) {
  const facts = [
    `${github.public_repos} public repositories`,
    `${github.followers} followers`,
    (github.languages?.length ?? 0) > 0 ? github.languages!.slice(0, 4).join(", ") : "",
    github.last_active ? `last push ${github.last_active.slice(0, 10)}` : "",
    github.organisation ? "an organisation, not a personal account" : "",
  ].filter(Boolean);
  return (
    <section>
      <Heading>GitHub</Heading>
      <p className="text-sm">
        <Outbound href={github.url ?? ""}>{github.login}</Outbound>
      </p>
      <p className="text-xs text-muted-foreground">{facts.join(" · ")}</p>
      {(github.notable?.length ?? 0) > 0 && (
        <ul className="mt-1.5 space-y-1 text-[13px]">
          {github.notable!.map((repo) => (
            <li key={repo.name}>
              <Outbound href={repo.url ?? ""}>{repo.name}</Outbound>
              <span className="text-muted-foreground">
                {" "}
                · {repo.stars}★{repo.description ? ` — ${repo.description}` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function FrontierSection({ dossier, reading }: { dossier: Dossier; reading: DossierReading }) {
  const fit = dossier.frontier!;
  const read = reading.frontier;
  return (
    <section data-testid="frontier">
      <Heading>At a frontier AI lab</Heading>
      {fit.unjudgeable || !read ? (
        <p className="text-[13px] text-muted-foreground">
          <span className="font-medium text-foreground">Not scored.</span> {fit.unjudgeable}
        </p>
      ) : (
        <div className="space-y-2">
          <p className="flex flex-wrap items-baseline gap-x-2">
            <span className="tabular text-lg font-semibold">{read.score ?? "no score"}</span>
            <span className="text-[13px] text-muted-foreground">out of 10 · {read.track}</span>
          </p>
          {read.band && <p className="text-[13px] text-muted-foreground">{read.band}</p>}
          {read.scored.length > 0 && (
            <p className="text-xs text-muted-foreground">
              {read.scored.map((one) => `${one.label} ${one.score}/10`).join(" · ")}
            </p>
          )}
          {fit.verdict && <p className="max-w-[75ch] text-sm leading-relaxed">{fit.verdict}</p>}
          {read.scored
            .filter((one) => one.rests_on.length)
            .map((one) => (
              <div key={one.track}>
                <p className="text-xs text-muted-foreground">What the score {one.label} rests on</p>
                <ul className="mt-1 list-disc space-y-1 pl-5 text-[13px]">
                  {one.rests_on.map((evidence, index) => (
                    <li key={index}>
                      {evidence.shows}
                      <span className="block text-xs text-muted-foreground">{evidence.source}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          {(fit.gaps?.length ?? 0) > 0 && (
            <div>
              <p className="text-xs text-muted-foreground">
                What a lab would look for and this does not show
              </p>
              <ul className="mt-1 list-disc space-y-1 pl-5 text-[13px]">
                {fit.gaps!.map((gap) => (
                  <li key={gap}>{gap}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function PublicationsSection({ dossier, reading }: { dossier: Dossier; reading: DossierReading }) {
  const record = dossier.publications!;
  const read = reading.publications!;
  return (
    <section className="space-y-2" data-testid="publications">
      <Heading>Published work</Heading>
      {read.doubted && <Notice tone="warn">{read.doubted}</Notice>}
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-sm font-semibold">{read.shown_as}</span>
        <span className="text-[13px] text-muted-foreground">{read.counted}</span>
      </p>
      {read.withdrawal && (
        <div>
          <Notice tone="warn">{read.withdrawal}</Notice>
          {read.retracted_works.length > 0 && (
            <ul className="mt-1 list-disc pl-5 text-[13px]">
              {read.retracted_works.map((work) => (
                <li key={work}>{work}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {(record.assessment || record.field_note || (record.concerns?.length ?? 0) > 0) && (
        <p className="text-xs text-muted-foreground">{read.reading_note}</p>
      )}
      {record.assessment && (
        <p className="max-w-[75ch] text-sm leading-relaxed">{record.assessment}</p>
      )}
      {record.field_note && (
        <p className="text-xs text-muted-foreground">
          {read.field_label} — {record.field_note}
        </p>
      )}
      {(record.concerns?.length ?? 0) > 0 && (
        <ul className="list-disc space-y-1 pl-5 text-[13px]">
          {record.concerns!.map((concern) => (
            <li key={concern}>{concern}</li>
          ))}
        </ul>
      )}
      {(record.claims?.length ?? 0) > 0 && (
        <div>
          <p className="mt-2 text-[13px] font-medium">What this CV claims</p>
          {read.checked && <p className="text-xs text-muted-foreground">{read.checked}</p>}
          <ul className="mt-1 divide-y rounded-lg border bg-card px-3">
            {record.claims!.map((claim, index) => (
              <li key={index} className="space-y-0.5 py-2 text-[13px]">
                <State kind={TONE_STATE[read.claims[index]?.tone ?? "plain"]}>
                  {read.claims[index]?.said ?? claim.outcome}
                </State>
                <p>
                  {claim.doi?.startsWith("https://") ? (
                    <Outbound href={claim.doi}>{claim.title}</Outbound>
                  ) : (
                    claim.title
                  )}
                </p>
                {read.claims[index]?.described && (
                  <p className="text-xs text-muted-foreground">{read.claims[index].described}</p>
                )}
                {(claim.authors?.length ?? 0) > 0 && (
                  <p className="text-xs text-muted-foreground">
                    the register credits: {claim.authors!.slice(0, 5).join(", ")}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {(record.top?.length ?? 0) > 0 && (
        <div>
          <p className="mt-2 text-[13px] font-medium">{read.chosen_heading}</p>
          <ul className="mt-1 divide-y rounded-lg border bg-card px-3">
            {record.top!.map((work, index) => (
              <li key={index} className="space-y-0.5 py-2 text-[13px]">
                <p>
                  {work.doi?.startsWith("https://") ? (
                    <Outbound href={work.doi}>{work.title}</Outbound>
                  ) : (
                    work.title
                  )}
                </p>
                <p className="text-xs text-muted-foreground">{read.works[index]}</p>
                {work.did && (
                  <p className="text-[13px] text-foreground/85">
                    <span className="text-xs text-muted-foreground">{read.reads_as}</span>{" "}
                    {work.did}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function DossierView({ dossier }: { dossier: ResearchView }) {
  const identity = VERDICT[dossier.identity ?? "unconfirmed"] ?? VERDICT.unconfirmed;
  const reading = dossier.reading;
  const findings = dossier.findings ?? [];
  return (
    <div className="space-y-5" data-testid="dossier">
      {reading.different_name && <Notice tone="warn">{reading.different_name}</Notice>}
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
          <State kind={identity.kind}>{identity.label}</State>
          <span>{Math.round((dossier.confidence ?? 0) * 100)}% confident</span>
        </div>
        <p className="text-xs text-muted-foreground">
          {[
            reading.counted,
            dossier.computed_at && `researched ${when(dossier.computed_at)}`,
            dossier.model,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      </div>
      {dossier.summary && <p className="max-w-[75ch] text-sm leading-relaxed">{dossier.summary}</p>}
      {(dossier.adds?.length ?? 0) > 0 && (
        <section>
          <Heading>What the record adds</Heading>
          <ul className="list-disc space-y-1 pl-5 text-[13px]">
            {dossier.adds!.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </section>
      )}
      {(dossier.contradicts?.length ?? 0) > 0 && (
        <section>
          <Heading>Where it disagrees with the CV</Heading>
          <ul className="space-y-1 text-[13px]">
            {dossier.contradicts!.map((line) => (
              <li key={line} className="flex gap-1.5">
                <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-tone-fair" aria-hidden />
                {line}
              </li>
            ))}
          </ul>
        </section>
      )}
      {dossier.github && <GitHubSection github={dossier.github} />}
      {dossier.frontier && <FrontierSection dossier={dossier} reading={reading} />}
      {dossier.publications ? (
        <PublicationsSection dossier={dossier} reading={reading} />
      ) : reading.no_publications ? (
        <section>
          <Heading>Published work</Heading>
          <p className="text-[13px] text-muted-foreground">{reading.no_publications}</p>
        </section>
      ) : null}
      {findings.length > 0 && (
        <section>
          <Heading>Sources</Heading>
          <ul className="divide-y">
            {findings.map((finding) => (
              <FindingRow key={finding.url + finding.title} finding={finding} />
            ))}
          </ul>
        </section>
      )}
      {(dossier.unavailable ?? []).map((missing) => (
        <Notice key={missing} tone="warn">
          {missing}
        </Notice>
      ))}
      {(dossier.queries?.length ?? 0) > 0 && (
        <Collapsible>
          <CollapsibleTrigger className="text-xs text-muted-foreground underline decoration-dotted underline-offset-4">
            {dossier.queries!.length} {dossier.queries!.length === 1 ? "search" : "searches"} run
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul className="mt-1 space-y-0.5 text-xs text-muted-foreground">
              {dossier.queries!.map((query) => (
                <li key={query}>{query}</li>
              ))}
            </ul>
          </CollapsibleContent>
        </Collapsible>
      )}
    </div>
  );
}

const COVERAGE: Record<string, { kind: "checked" | "open" | "against"; label: string }> = {
  "from-the-record": { kind: "checked", label: "From the record" },
  partly: { kind: "open", label: "Partly" },
  "not-in-the-record": { kind: "open", label: "Not in the record" },
  withdrawn: { kind: "against", label: "Withdrawn" },
};

function ExchangeView({ one, interview }: { one: Exchange; interview: Interview }) {
  const state = one.withdrawn ? "withdrawn" : (one.covered ?? "partly");
  const coverage = COVERAGE[state] ?? COVERAGE.partly;
  const decided = one.number === interview.strongest || one.number === interview.weakest;
  const why = interview.set_aside?.[String(one.number)];
  return (
    <li className="space-y-1.5 rounded-lg border bg-card p-3">
      {one.false_premise ? (
        <p className="flex gap-1.5 text-[13px] text-foreground">
          <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-tone-fair" aria-hidden />
          This question assumes something the record does not support: {one.false_premise}
        </p>
      ) : !one.checked ? (
        <p className="text-xs text-muted-foreground">
          Nothing checked this question&apos;s premise against the record.
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <State kind={coverage.kind}>{coverage.label}</State>
        <span className="text-xs text-muted-foreground">
          evidence {one.mark}
          {decided ? " · the exchange that decided it" : ""}
        </span>
      </div>
      <p className="text-sm font-medium">
        <span className="tabular mr-1.5 text-muted-foreground">{one.number}.</span>
        {one.ask}
      </p>
      {(one.probes || one.because) && (
        <p className="text-xs text-muted-foreground">
          {[one.probes && `Testing: ${one.probes}`, one.because && `asked because ${one.because}`]
            .filter(Boolean)
            .join(" — ")}
        </p>
      )}
      {one.withdrawn_text && (
        <Collapsible>
          {one.beyond_its_sources && (
            <p className="flex gap-1.5 text-[13px]">
              <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-tone-fair" aria-hidden />
              The answer claims what the record does not support: {one.beyond_its_sources}
            </p>
          )}
          <CollapsibleTrigger className="text-xs text-muted-foreground underline decoration-dotted underline-offset-4">
            Show the unsupported text cvscan generated for this question
          </CollapsibleTrigger>
          <CollapsibleContent className="mt-1 space-y-1 rounded bg-muted/50 p-2 text-[13px]">
            {why && <p className="text-xs text-muted-foreground">{why}</p>}
            <p className="text-muted-foreground">{one.withdrawn_text}</p>
          </CollapsibleContent>
        </Collapsible>
      )}
      {one.answer && <p className="text-[13px] leading-relaxed text-foreground/85">{one.answer}</p>}
      {(one.sources?.length ?? 0) > 0 && (
        <p className="text-xs text-muted-foreground">drawn from: {one.sources!.join(" · ")}</p>
      )}
      {one.note && (
        <p className="text-xs text-muted-foreground">
          {one.mark} — {one.note}
        </p>
      )}
    </li>
  );
}

const HIRING: Record<string, string> = {
  hire: "Hire",
  "no-hire": "No hire",
  "cannot-judge": "Cannot judge",
};

function InterviewView({ interview, shown }: { interview: Interview; shown: string }) {
  return (
    <div className="space-y-3" data-testid="interview">
      {(interview.notices ?? [])
        .filter((notice) => notice !== shown)
        .map((notice) => (
          <Notice key={notice}>{notice.charAt(0).toUpperCase() + notice.slice(1)}</Notice>
        ))}
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-sm font-semibold">
          {HIRING[interview.verdict ?? ""] ?? interview.verdict}
        </span>
        <span className="text-[13px] text-muted-foreground">
          virtual interview for {interview.role_label}
        </span>
      </div>
      {interview.covered && (
        <p className="text-[13px] text-muted-foreground">{interview.covered}</p>
      )}
      <p className="rounded-md border border-dashed bg-muted/40 px-3 py-2 text-[13px] text-muted-foreground">
        <span className="font-medium text-foreground">A simulation, not an interview.</span>{" "}
        {interview.reconstruction}
      </p>
      {interview.because && (
        <p className="max-w-[75ch] text-sm leading-relaxed">{interview.because}</p>
      )}
      {interview.caveat && <Notice tone="warn">{interview.caveat}</Notice>}
      <ol className="space-y-2">
        {(interview.exchanges ?? []).map((one) => (
          <ExchangeView key={one.number} one={one} interview={interview} />
        ))}
      </ol>
    </div>
  );
}

function unreadable(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 409 || error.status === 404);
}

function ResearchPanel({ candidate, active }: { candidate: Candidate; active: boolean }) {
  const client = useQueryClient();
  const { start } = useJobs();
  const capabilities = useCapabilities();
  const versions = useResearchVersions(candidate.id, active);
  const [picked, setPicked] = useState<number | null>(null);
  const showing = picked ?? versions.data?.[0]?.version ?? null;
  const row = versions.data?.find((one) => one.version === showing);
  const dossier = useResearch(candidate.id, row?.readable === false ? null : showing);
  const label = `Research ${candidate.display_name}`;
  const running = useRunning(label);
  const capability = capabilities.data?.research;
  const demo = useDemo();

  async function run() {
    await start(label, async () => {
      const made = unwrap(
        await api.POST("/candidates/{candidate_id}/research", {
          params: { path: { candidate_id: candidate.id } },
        }),
      );
      await client.invalidateQueries({ queryKey: ["research-versions", candidate.id] });
      await client.invalidateQueries({ queryKey: ["interview-basis", candidate.id] });
      setPicked(made.version ?? null);
      return { summary: `Version ${made.version}: ${(made.findings ?? []).length} sources.` };
    });
  }
  async function remove(version: number) {
    unwrap(
      await api.DELETE("/candidates/{candidate_id}/research/{version}", {
        params: { path: { candidate_id: candidate.id, version } },
      }),
    );
    setPicked(null);
    await client.invalidateQueries({ queryKey: ["research-versions", candidate.id] });
    await client.invalidateQueries({ queryKey: ["interview-basis", candidate.id] });
  }

  const stuck = (
    <Notice tone="warn">
      Version {showing} is stored but will not read as a dossier — most likely written by an older
      build of cvscan. Delete it above, or research again to make a fresh one.
    </Notice>
  );
  return (
    <section className="space-y-3" aria-label="Research">
      <Versions
        title="Research"
        runLabel="Research this candidate"
        againLabel="Research again"
        versions={(versions.data ?? []).map((one) => ({
          version: one.version,
          label:
            one.readable === false
              ? `v${one.version} · will not read`
              : `v${one.version} · ${when(one.computed_at)} · ${one.identity} (${Math.round((one.confidence ?? 0) * 100)}%)`,
        }))}
        showing={showing}
        onShow={setPicked}
        running={running}
        onRun={run}
        onDelete={remove}
        ready={capability?.ready !== false}
      />
      {demo ? (
        <DemoNote>{RUNS_A_MODEL}</DemoNote>
      ) : (
        capability && !capability.ready && <Notice>{capability.detail}</Notice>
      )}
      {versions.isPending ? (
        <Skeleton className="h-24 w-full" />
      ) : !versions.data?.length && demo ? (
        <p className="text-[13px] text-muted-foreground">
          None in the demo: research searches the web for the person, and these people are
          fictional.
        </p>
      ) : !versions.data?.length ? (
        <p className="text-[13px] text-muted-foreground">
          No research yet. Nothing is looked up until you ask. Research searches the web and GitHub
          for this person, then judges whether what it found is them; it runs in the background.
        </p>
      ) : row?.readable === false ? (
        stuck
      ) : dossier.isPending ? (
        <Skeleton className="h-40 w-full" />
      ) : dossier.isError ? (
        unreadable(dossier.error) ? (
          stuck
        ) : (
          <Notice tone="warn">{(dossier.error as Error).message}</Notice>
        )
      ) : (
        <DossierView dossier={dossier.data} />
      )}
    </section>
  );
}

const CHOOSE = "choose";

function InterviewPanel({ candidate, active }: { candidate: Candidate; active: boolean }) {
  const client = useQueryClient();
  const { start } = useJobs();
  const positions = usePositions();
  const basis = useInterviewBasis(candidate.id, active);
  const versions = useInterviewVersions(candidate.id, active);
  const [picked, setPicked] = useState<number | null>(null);
  const [role, setRole] = useState<string | null>(null);
  const readable = versions.data?.find((one) => one.readable !== false);
  const showing = picked ?? readable?.version ?? versions.data?.[0]?.version ?? null;
  const row = versions.data?.find((one) => one.version === showing);
  const interview = useInterview(candidate.id, row?.readable === false ? null : showing);
  const label = `Virtual interview of ${candidate.display_name}`;
  const running = useRunning(label);
  const chosen = role ?? basis.data?.position ?? CHOOSE;
  const capability = useCapabilities().data?.interview;
  const demo = useDemo();

  async function run() {
    await start(label, async () => {
      // Confirmed by the click: whatever the basis warns of is on the panel, above the button,
      // before it is pressed -- the same informed choice the API's `anyway` stands for.
      const made = unwrap(
        await api.POST("/candidates/{candidate_id}/interview", {
          params: {
            path: { candidate_id: candidate.id },
            query: {
              anyway: true,
              ...(chosen !== CHOOSE
                ? { role: chosen as NonNullable<InterviewBasisView["position"]> }
                : {}),
            },
          },
        }),
      );
      await client.invalidateQueries({ queryKey: ["interview-versions", candidate.id] });
      setPicked(made.version ?? null);
      return {
        summary: `Version ${made.version}: ${HIRING[made.verdict ?? ""] ?? made.verdict}.`,
      };
    });
  }
  async function remove(version: number) {
    unwrap(
      await api.DELETE("/candidates/{candidate_id}/interview/{version}", {
        params: { path: { candidate_id: candidate.id, version } },
      }),
    );
    setPicked(null);
    await client.invalidateQueries({ queryKey: ["interview-versions", candidate.id] });
  }

  const picker = (
    <Select value={chosen} onValueChange={setRole}>
      <SelectTrigger className="h-8! w-auto min-w-40 bg-card text-xs" aria-label="Position">
        <SelectValue />
      </SelectTrigger>
      <SelectContent position="popper" align="end">
        <SelectItem value={CHOOSE}>Let cvscan choose</SelectItem>
        {(positions.data ?? []).map((one) => (
          <SelectItem key={one.role} value={one.role}>
            {one.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
  const stuck = (
    <Notice tone="warn">
      Version {showing} is stored but will not read — most likely written by an older build of
      cvscan. Delete it above, or interview again to make a fresh one.
    </Notice>
  );
  const told = basis.data?.told ?? "";
  return (
    <section className="space-y-3" aria-label="Virtual interview">
      <Versions
        title="Virtual interview"
        runLabel="Run a virtual interview"
        againLabel="Interview again"
        versions={(versions.data ?? []).map((one) => ({
          version: one.version,
          label:
            one.readable === false
              ? `v${one.version} · will not read`
              : `v${one.version} · ${when(one.computed_at)} · ${HIRING[one.verdict ?? ""] ?? one.verdict}`,
        }))}
        showing={showing}
        onShow={setPicked}
        running={running}
        onRun={run}
        onDelete={remove}
        ready={capability?.ready !== false}
        extra={picker}
      />
      {demo ? (
        <DemoNote>{RUNS_A_MODEL}</DemoNote>
      ) : (
        capability && !capability.ready && <Notice>{capability.detail}</Notice>
      )}
      <p className="text-xs text-muted-foreground">
        Writes the questions a frontier lab would ask for this position, answers them from
        everything cvscan has gathered, and grades the evidence behind each answer. Nobody is
        contacted. Kept as a new version; nothing is overwritten.
      </p>
      {basis.data?.warning && <Notice tone="warn">{basis.data.warning}</Notice>}
      {told && <Notice>{told}</Notice>}
      {versions.isPending ? (
        <Skeleton className="h-24 w-full" />
      ) : !versions.data?.length && demo ? (
        <p className="text-[13px] text-muted-foreground">None prepared for this candidate.</p>
      ) : !versions.data?.length ? (
        <p className="text-[13px] text-muted-foreground">
          No virtual interview yet. Nothing is asked until you ask for it.
        </p>
      ) : row?.readable === false ? (
        stuck
      ) : interview.isPending ? (
        <Skeleton className="h-40 w-full" />
      ) : interview.isError ? (
        unreadable(interview.error) ? (
          stuck
        ) : (
          <Notice tone="warn">{(interview.error as Error).message}</Notice>
        )
      ) : (
        <InterviewView interview={interview.data} shown={told} />
      )}
    </section>
  );
}

/** The questions written at ingest, for a person to ask with the candidate on the phone. */
function OwnQuestions({ candidate }: { candidate: Candidate }) {
  const positions = usePositions();
  const questions = candidate.cv.interview_questions ?? [];
  const labels = new Map((positions.data ?? []).map((one) => [one.role as string, one.label]));
  const aimedAt =
    (candidate.fits_roles ?? []).map((role) => labels.get(role) ?? role).join(" or ") ||
    "candidate with no open position";
  return (
    <section className="space-y-2" aria-label="Questions to ask them yourself">
      <h3 className="text-sm font-semibold">Questions to ask them yourself</h3>
      {!questions.length ? (
        <p className="text-[13px] text-muted-foreground">
          No interview questions were written for this CV. They are produced when it is ingested;
          re-ingesting writes them, and <code>CVSCAN_ANALYSIS=0</code> turns them off.
        </p>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            Aimed at what the record leaves unsettled, for a {aimedAt}.
          </p>
          <ol className="space-y-1.5 text-sm">
            {questions.map((question, index) => (
              <li key={index} className="flex gap-2">
                <span className="tabular text-muted-foreground">{index + 1}.</span>
                {question}
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}

/** Every conversation of yours about this candidate alone, which the Conversations list also holds. */
function TheirConversations({ candidate, onAsk }: { candidate: Candidate; onAsk: () => void }) {
  const chats = useChatsAbout(candidate.id);
  const demo = useDemo();
  // With accounts these are the reader's own: colleagues' conversations about this person are
  // theirs, and the heading should not suggest the list is everything anybody asked.
  const heading = useSession().data?.accounts
    ? "Your conversations about them"
    : "Conversations about them";
  return (
    <section className="space-y-2" aria-label={heading}>
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{heading}</h3>
        {!demo && (
          <Button size="sm" variant="outline" onClick={onAsk}>
            Ask about {candidate.display_name}
          </Button>
        )}
      </div>
      {chats.isPending ? (
        <Skeleton className="h-10 w-full" />
      ) : chats.isError ? (
        <Notice tone="warn">{chats.error.message}</Notice>
      ) : !chats.data.length && demo ? (
        <p className="text-[13px] text-muted-foreground">None prepared for this candidate.</p>
      ) : !chats.data.length ? (
        <p className="text-[13px] text-muted-foreground">
          None yet. Answered from this candidate&apos;s record, their CV text and the rest of the
          library, so <em>how do their publications compare to the other candidates here?</em> is a
          fair question.
        </p>
      ) : (
        <ul className="divide-y rounded-md border bg-card" data-testid="their-conversations">
          {chats.data.map((chat) => (
            <li key={chat.id}>
              <Link
                href={`/conversations?c=${encodeURIComponent(chat.id)}`}
                className="flex items-baseline justify-between gap-3 px-3 py-2 text-sm hover:bg-muted pointer-coarse:py-3"
              >
                <span className="truncate">{chat.title || "New conversation"}</span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {when(chat.updated_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Research and the virtual interview: work that is run on demand and kept in versions. */
export function Investigate({
  candidate,
  active,
  onAsk,
}: {
  candidate: Candidate;
  active: boolean;
  onAsk: () => void;
}) {
  return (
    <div className="space-y-8">
      <ResearchPanel candidate={candidate} active={active} />
      <div className="border-t" />
      <InterviewPanel candidate={candidate} active={active} />
      <div className="border-t" />
      <OwnQuestions candidate={candidate} />
      <div className="border-t" />
      <TheirConversations candidate={candidate} onAsk={onAsk} />
    </div>
  );
}
