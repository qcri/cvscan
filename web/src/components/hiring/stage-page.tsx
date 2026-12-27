"use client";

// One stage of a case, for everyone on it: the candidate on one side and the work on the other --
// the evaluator's own form, who has submitted, and, once the stage's rules allow it, everyone's
// evaluations, the tally for the decider, the decision and the discussion. On a phone the two
// sides become tabs. What a person may not see is never sent by the API; this page only lays out
// what arrives.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  CircleCheck,
  Clock,
  Download,
  Eye,
  FileText,
  History,
  Info,
  LoaderCircle,
  LockKeyhole,
  MessageSquare,
  RotateCcw,
  TriangleAlert,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, BACKEND, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useSession } from "@/lib/queries";
import { cn } from "cn";
import { EvaluationCard, EvaluationForm } from "./evaluation";
import { NotIndependent } from "./independence";
import { StageControls } from "./stage-controls";
import {
  describeRules,
  moment,
  revealedLine,
  ROLE_LABEL,
  sentence,
  STAGE_STATE,
  STAGE_TONE,
} from "./words";

type StageWork = components["schemas"]["StageWork"];
type Packet = components["schemas"]["CandidatePacket"];

function useStage(caseId: string, idx: number) {
  return useQuery({
    queryKey: ["stage", caseId, idx],
    queryFn: async () =>
      unwrap(
        await api.GET("/cases/{case_id}/stages/{idx}", {
          params: { path: { case_id: caseId, idx } },
        }),
      ),
    retry: (count, error) =>
      !(error instanceof ApiError && [403, 404].includes(error.status)) && count < 2,
  });
}

function Notice({
  tone,
  icon,
  children,
}: {
  tone: "info" | "warn" | "stamp";
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <div
      className={cn(
        "flex items-start gap-2.5 rounded-lg border p-3 text-sm",
        tone === "warn" &&
          "border-amber-300 bg-amber-50/70 text-amber-950 dark:border-amber-700/60 dark:bg-amber-950/25 dark:text-amber-100",
        tone === "info" && "bg-muted/40",
        tone === "stamp" &&
          "border-violet-300 bg-violet-50/60 text-violet-950 dark:border-violet-800 dark:bg-violet-950/25 dark:text-violet-100",
      )}
    >
      <span className="mt-0.5 shrink-0 [&_svg]:size-4" aria-hidden>
        {icon}
      </span>
      <div className="space-y-1">{children}</div>
    </div>
  );
}

// The candidate

/** What the candidate side reads: a stage's evidence, or (coordinators only) the record now. */
type Asked = number | "now";

function CandidateSide({
  caseId,
  stage,
  manages,
}: {
  caseId: string;
  stage: number | null;
  manages: boolean;
}) {
  // A stage page shows the evidence its own stage opened with: the evaluations beside it were
  // written against that record, whatever other stages the reader is on. `stage` is null when the
  // reader has no part in this stage and does not manage it (someone from a later stage, say);
  // the API then serves the evidence of the stage they are on.
  const [asked, setAsked] = useState<Asked | null>(stage);
  const packet = useQuery({
    queryKey: ["case-candidate", caseId, asked],
    queryFn: async () =>
      unwrap(
        await api.GET("/cases/{case_id}/candidate", {
          params: {
            path: { case_id: caseId },
            query: typeof asked === "number" ? { stage: asked } : {},
          },
        }),
      ),
  });
  if (packet.isPending)
    return (
      <div className="space-y-3">
        <Skeleton className="h-6 w-48" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  if (packet.isError)
    return <p className="text-sm text-muted-foreground">{packet.error.message}</p>;
  return <CandidatePacket packet={packet.data} manages={manages} onAsk={setAsked} />;
}

/** Which version of the record this is: a stage's evidence, fixed as it opened, or the record now. */
function EvidenceLine({
  packet,
  manages,
  onAsk,
}: {
  packet: Packet;
  manages: boolean;
  onAsk: (asked: Asked) => void;
}) {
  const evidence = packet.evidence;
  const reading = evidence?.stage_idx ?? null;
  // The other stages' evidence this reader may open; a coordinator may also read the record now.
  const others = (packet.evidence_stages ?? []).filter((one) => one.idx !== reading);
  const canNow = manages && evidence != null;
  const canChoose = others.length > 0 || canNow;
  return (
    <div className="space-y-1 text-xs text-muted-foreground" data-testid="evidence-line">
      {evidence ? (
        <p className="flex items-start gap-1.5">
          <LockKeyhole className="mt-px size-3.5 shrink-0" aria-hidden />
          <span>
            {evidence.at_upgrade
              ? `As it stood when cvscan was upgraded, ${moment(evidence.taken_at)}, after “${evidence.stage_name}” had opened: everyone in the stage reads this same record from then on.`
              : `As it stood when “${evidence.stage_name}” opened, ${moment(evidence.taken_at)}: everyone in the stage reads this same record.`}
            {evidence.changed_since ? " The record in cvscan has changed since." : ""}
          </span>
        </p>
      ) : (
        (packet.evidence_stages ?? []).length > 0 && <p>The record as it is in cvscan now.</p>
      )}
      {canChoose && (
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span>Read instead:</span>
          {canNow && (
            <button
              type="button"
              className="text-primary hover:underline"
              onClick={() => onAsk("now")}
            >
              the record now
            </button>
          )}
          {others.map((one) => (
            <button
              key={one.idx}
              type="button"
              className="text-primary hover:underline"
              onClick={() => onAsk(one.idx)}
            >
              what “{one.name}” opened with
            </button>
          ))}
        </p>
      )}
    </div>
  );
}

function CandidatePacket({
  packet,
  manages,
  onAsk,
}: {
  packet: Packet;
  manages: boolean;
  onAsk: (asked: Asked) => void;
}) {
  const cv = packet.cv;
  const base = `${BACKEND}/cases/${encodeURIComponent(packet.case_id)}/candidate`;
  const stageQuery = packet.evidence ? `&stage=${packet.evidence.stage_idx}` : "";
  return (
    <div className="space-y-5">
      <header className="space-y-1">
        <h2 className="text-lg font-semibold tracking-tight">{packet.name}</h2>
        {cv.headline && <p className="text-sm text-muted-foreground">{cv.headline}</p>}
        <p className="text-xs text-muted-foreground">
          {[cv.location, cv.email, cv.phone].filter(Boolean).join(" · ")}
        </p>
        <EvidenceLine packet={packet} manages={manages} onAsk={onAsk} />
      </header>
      <div className="flex flex-wrap gap-2">
        {packet.has_pdf && (
          <Button variant="outline" size="sm" asChild>
            <a href={`${base}/pdf?inline=1`} target="_blank" rel="noreferrer">
              <FileText data-icon="inline-start" />
              Open the CV
            </a>
          </Button>
        )}
        {packet.documents.map((doc) => (
          <Button key={doc.digest} variant="outline" size="sm" asChild disabled={!doc.present}>
            <a
              href={`${base}/documents/${doc.digest}?inline=1${stageQuery}`}
              target="_blank"
              rel="noreferrer"
            >
              <Download data-icon="inline-start" />
              {doc.filename}
            </a>
          </Button>
        ))}
      </div>
      {packet.assessment ? (
        <section className="space-y-2 rounded-lg border bg-muted/30 p-3">
          <h3 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Eye className="size-3.5" aria-hidden /> cvscan&apos;s own assessment — an opinion, like
            any evaluator&apos;s
          </h3>
          <p className="text-sm tabular-nums">
            Education {Math.round(packet.assessment.education_score.total)} · Experience{" "}
            {Math.round(packet.assessment.experience_score.total)}
            {packet.assessment.best_world_rank
              ? ` · best institution ranked ${packet.assessment.best_world_rank}`
              : ""}
          </p>
          {cv.analysis && <p className="text-sm leading-relaxed">{cv.analysis}</p>}
        </section>
      ) : (
        <Notice tone="info" icon={<LockKeyhole />}>
          <p>{packet.assessment_note}</p>
        </Notice>
      )}
      <section className="space-y-2">
        <h3 className="text-xs font-medium text-muted-foreground">Education</h3>
        <ul className="space-y-2 text-sm">
          {(cv.education ?? []).map((one, index) => (
            <li key={index}>
              <span className="font-medium">{one.degree || one.degree_level}</span>,{" "}
              {one.institution}
              <span className="text-muted-foreground tabular-nums">
                {" "}
                · {one.start_year ? `${one.start_year}–` : ""}
                {one.end_year ?? "?"}
                {one.gpa_raw ? ` · ${one.gpa_raw}` : ""}
              </span>
            </li>
          ))}
          {!cv.education?.length && <li className="text-muted-foreground">None stated.</li>}
        </ul>
      </section>
      <section className="space-y-2">
        <h3 className="text-xs font-medium text-muted-foreground">Experience</h3>
        <ul className="space-y-2 text-sm">
          {(cv.experience ?? []).map((one, index) => (
            <li key={index}>
              <span className="font-medium">{one.title || "Role"}</span>, {one.employer}
              <span className="text-muted-foreground tabular-nums">
                {" "}
                · {one.start ?? "?"}–{one.end ?? (one.is_current ? "now" : "?")}
              </span>
            </li>
          ))}
          {!cv.experience?.length && <li className="text-muted-foreground">None stated.</li>}
        </ul>
      </section>
      {(cv.skills?.length ?? 0) > 0 && (
        <section className="space-y-2">
          <h3 className="text-xs font-medium text-muted-foreground">Skills</h3>
          <p className="text-sm leading-relaxed">{cv.skills?.join(" · ")}</p>
        </section>
      )}
      {packet.raw_text && (
        <Collapsible>
          <CollapsibleTrigger asChild>
            <Button variant="ghost" size="sm" className="-ml-2">
              <FileText data-icon="inline-start" />
              The CV&apos;s full text
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <pre className="mt-2 max-h-[60vh] overflow-auto rounded-lg border bg-card p-3 font-sans text-[13px] leading-relaxed whitespace-pre-wrap">
              {packet.raw_text}
            </pre>
          </CollapsibleContent>
        </Collapsible>
      )}
    </div>
  );
}

// The work

function Roster({ work }: { work: StageWork }) {
  if (work.roster.length === 0) return null;
  const evaluators = work.roster.filter((one) => one.role === "evaluator");
  const others = work.roster.filter((one) => one.role !== "evaluator");
  return (
    <section aria-labelledby="roster-heading" className="space-y-2">
      <div className="flex items-baseline justify-between gap-2">
        <h2 id="roster-heading" className="text-sm font-semibold">
          Who is evaluating
        </h2>
        {work.roster_size != null && (
          <span className="text-xs text-muted-foreground tabular-nums">
            {work.submitted ?? 0} of {work.roster_size} submitted
          </span>
        )}
      </div>
      <ul className="divide-y rounded-lg border">
        {evaluators.map((one) => (
          <li
            key={one.assignment_id}
            className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-3 py-2 text-sm"
          >
            <span>{one.user_name}</span>
            {one.replaces && (
              <Badge variant="outline" className="font-normal">
                replacement
              </Badge>
            )}
            <NotIndependent notes={one.independence ?? []} who={one.user_name} />
            <span className="ml-auto flex items-center gap-1 text-xs tabular-nums">
              {one.submitted_at ? (
                <>
                  <CircleCheck
                    className="size-3.5 text-emerald-600 dark:text-emerald-400"
                    aria-hidden
                  />
                  <span className="text-muted-foreground">
                    Submitted {moment(one.submitted_at)}
                  </span>
                </>
              ) : one.late ? (
                <>
                  <TriangleAlert className="size-3.5 text-amber-600" aria-hidden />
                  <span className="text-amber-800 dark:text-amber-300">Late</span>
                </>
              ) : (
                <>
                  <Clock className="size-3.5 text-muted-foreground" aria-hidden />
                  <span className="text-muted-foreground">
                    {work.state === "waiting"
                      ? "Waiting for the stage to open"
                      : "Not yet submitted"}
                  </span>
                </>
              )}
            </span>
          </li>
        ))}
        {others.map((one) => (
          <li key={one.assignment_id} className="flex items-center gap-2 px-3 py-2 text-sm">
            <span>{one.user_name}</span>
            <Badge variant="outline" className="font-normal">
              {ROLE_LABEL[one.role]}
            </Badge>
          </li>
        ))}
      </ul>
      {work.departed.length > 0 && (
        <ul className="space-y-0.5 text-xs text-muted-foreground">
          {work.departed.map((one) => (
            <li key={one.assignment_id}>
              <span className="line-through">{one.user_name}</span> left the stage{" "}
              {moment(one.removed_at)}
              {one.reason ? ` — ${one.reason}` : ""}
              {one.replaced
                ? ` · replaced${one.replace_reason ? ` — ${one.replace_reason}` : ""}`
                : " · not replaced"}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Evaluations({ work, me }: { work: StageWork; me: string | undefined }) {
  const [originals, setOriginals] = useState<Record<string, boolean>>({});
  if (work.evaluations.length === 0)
    return (
      <p className="text-sm text-muted-foreground">
        {work.state === "evaluating"
          ? "Nobody has submitted yet."
          : "No evaluations were submitted."}
      </p>
    );
  return (
    <div className="grid gap-3 xl:grid-cols-2">
      {work.evaluations.map((one) => {
        const showOriginal = originals[one.user_id] ?? false;
        const notes = one.independence ?? [];
        const shown = showOriginal ? one.versions[0] : one.current;
        return (
          <div key={one.user_id} className="space-y-1.5">
            <EvaluationCard
              form={work.form}
              evaluation={shown}
              title={one.user_id === me ? `${one.user_name} (you)` : one.user_name}
              badges={
                <>
                  {one.amended ? (
                    <Badge
                      variant="outline"
                      className="border-amber-400 font-normal text-amber-900 dark:text-amber-200"
                    >
                      {showOriginal ? "Original" : "Amended after the reveal"}
                    </Badge>
                  ) : null}
                  <NotIndependent notes={notes} who={one.user_name} />
                </>
              }
            />
            {one.amended && (
              <button
                type="button"
                className="flex items-center gap-1 text-xs font-medium text-muted-foreground underline-offset-2 hover:underline"
                onClick={() => setOriginals((was) => ({ ...was, [one.user_id]: !showOriginal }))}
              >
                <History className="size-3" aria-hidden />
                {showOriginal
                  ? "Show the amended version"
                  : "Show the original, as first submitted"}
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}

function Tally({ work }: { work: StageWork }) {
  const tally = work.tally;
  if (!tally) return null;
  const top = Math.max(1, ...Object.values(tally.current));
  const changed = tally.options.some((one) => tally.current[one] !== tally.original[one]);
  return (
    <section aria-labelledby="tally-heading" className="space-y-2 rounded-lg border p-4">
      <h2 id="tally-heading" className="text-sm font-semibold">
        Recommendations
      </h2>
      <p className="text-xs text-muted-foreground">
        A count for you, the decider. It is not a decision.
      </p>
      <ul className="space-y-1.5">
        {tally.options.map((option) => (
          <li key={option} className="grid grid-cols-[8rem_1fr_2rem] items-center gap-2 text-sm">
            <span>{sentence(option)}</span>
            <span className="h-2 overflow-hidden rounded-full bg-muted">
              <span
                className="block h-full rounded-full bg-primary/70"
                style={{ width: `${(tally.current[option] / top) * 100}%` }}
              />
            </span>
            <span className="text-right tabular-nums">{tally.current[option]}</span>
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted-foreground tabular-nums">
        {tally.submitted} of {tally.roster} counted
        {tally.needed != null &&
          (tally.leading
            ? ` · “${tally.leading}” leads; ${tally.needed} needed to carry — ${tally.carries ? "it does" : "it does not"}`
            : " · no single recommendation leads")}
        {changed &&
          ` · before amendments: ${tally.options
            .filter((one) => tally.original[one])
            .map((one) => `${one} ${tally.original[one]}`)
            .join(", ")}`}
      </p>
    </section>
  );
}

function Decisions({ work }: { work: StageWork }) {
  if (work.decisions.length === 0) return null;
  return (
    <section aria-labelledby="decision-heading" className="space-y-2">
      <h2 id="decision-heading" className="text-sm font-semibold">
        Decision
      </h2>
      <ol className="space-y-2">
        {[...work.decisions].reverse().map((one) => (
          <li
            key={`${one.round}-${one.decided_at}`}
            className={cn(
              "space-y-1 rounded-lg border p-3 text-sm",
              one.superseded_at && "border-dashed text-muted-foreground",
            )}
          >
            <p className="flex flex-wrap items-center gap-2">
              <Badge variant={one.superseded_at ? "outline" : "default"}>
                {sentence(one.outcome)}
              </Badge>
              <span className="text-xs">
                {one.decided_by_name} · {moment(one.decided_at)}
                {one.superseded_at ? ` · superseded ${moment(one.superseded_at)}` : ""}
                {one.evaluations_counted != null
                  ? ` · on ${one.evaluations_counted} evaluation${one.evaluations_counted === 1 ? "" : "s"}`
                  : ""}
              </span>
            </p>
            {one.rationale && (
              <p className="leading-relaxed whitespace-pre-wrap">{one.rationale}</p>
            )}
            {one.reopen_reason && (
              <p className="text-xs text-muted-foreground">Reopened: {one.reopen_reason}</p>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}

function DecideForm({ work }: { work: StageWork }) {
  const client = useQueryClient();
  const [outcome, setOutcome] = useState("");
  const [rationale, setRationale] = useState("");
  // The evidence the decider has read. If the page refreshes with different evaluations (an
  // amendment, a late submission, a recusal), they must say they have read them again; the API
  // refuses a decision sent with an out-of-date basis anyway.
  const [readBasis, setReadBasis] = useState(work.decision_basis ?? "");
  const changed = Boolean(work.decision_basis) && work.decision_basis !== readBasis;
  const decide = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/stages/{idx}/decision", {
          params: { path: { case_id: work.case_id, idx: work.idx } },
          body: { outcome, rationale, basis: readBasis },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(["stage", work.case_id, work.idx], updated);
      void client.invalidateQueries({ queryKey: ["case", work.case_id] });
      toast.success("Decision recorded");
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 412) {
        void client.invalidateQueries({ queryKey: ["stage", work.case_id, work.idx] });
      }
      toast.error(error.message);
    },
  });
  const rule = work.rules.decision.rule;
  return (
    <section aria-labelledby="decide-heading" className="space-y-3 rounded-lg border p-4">
      <h2 id="decide-heading" className="text-sm font-semibold">
        Record the decision
      </h2>
      <p className="text-xs text-muted-foreground">
        {rule === "consensus"
          ? "Record what the panel agreed in the discussion."
          : rule === "vote"
            ? "The count above informs you; the decision and its reasons are yours to record."
            : "You decide this stage. Everyone on it will read the outcome and your reasons."}
      </p>
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (outcome && rationale.trim()) decide.mutate();
        }}
      >
        <RadioGroup value={outcome} onValueChange={setOutcome} className="flex flex-wrap gap-4">
          {work.outcomes.map((one) => (
            <Label key={one} className="flex items-center gap-2 font-normal">
              <RadioGroupItem value={one} />
              {sentence(one)}
            </Label>
          ))}
        </RadioGroup>
        <div className="space-y-1.5">
          <Label htmlFor="decision-rationale">Rationale</Label>
          <Textarea
            id="decision-rationale"
            value={rationale}
            maxLength={10000}
            onChange={(event) => setRationale(event.target.value)}
            className="field-sizing-content min-h-24"
            placeholder="Why, in a few sentences a colleague could check against the evaluations."
          />
        </div>
        {changed && (
          <Notice tone="warn" icon={<RotateCcw />}>
            <p>
              The evaluations changed since you began reading. Read them again above, then confirm.
            </p>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="mt-2"
              onClick={() => setReadBasis(work.decision_basis ?? "")}
            >
              I have read them again
            </Button>
          </Notice>
        )}
        <Button
          type="submit"
          disabled={!outcome || !rationale.trim() || changed || decide.isPending}
        >
          {decide.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
          Record decision
        </Button>
      </form>
    </section>
  );
}

function Discussion({ work }: { work: StageWork }) {
  const client = useQueryClient();
  const [body, setBody] = useState("");
  const post = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/stages/{idx}/comments", {
          params: { path: { case_id: work.case_id, idx: work.idx } },
          body: { body },
        }),
      ),
    onSuccess: (updated) => {
      setBody("");
      client.setQueryData(["stage", work.case_id, work.idx], updated);
    },
    onError: (error) => toast.error(error.message),
  });
  if (!work.discussion) return null;
  return (
    <section aria-labelledby="discussion-heading" className="space-y-3">
      <h2 id="discussion-heading" className="flex items-center gap-1.5 text-sm font-semibold">
        <MessageSquare className="size-4" aria-hidden /> Discussion
      </h2>
      {work.comments.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {work.allowed.comment ? "No messages yet. Start the discussion." : "No messages."}
        </p>
      ) : (
        <ol className="space-y-3">
          {work.comments.map((one) => (
            <li key={one.id} className="space-y-0.5">
              <p className="text-xs text-muted-foreground">
                <span className="font-medium text-foreground">{one.user_name}</span> ·{" "}
                {moment(one.created_at)}
              </p>
              <p className="text-sm leading-relaxed whitespace-pre-wrap">{one.body}</p>
            </li>
          ))}
        </ol>
      )}
      {work.allowed.comment ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (body.trim()) post.mutate();
          }}
        >
          <Label htmlFor="comment" className="sr-only">
            Your message
          </Label>
          <Textarea
            id="comment"
            value={body}
            maxLength={10000}
            onChange={(event) => setBody(event.target.value)}
            placeholder="Messages cannot be edited or deleted."
            className="field-sizing-content min-h-20"
          />
          <Button type="submit" size="sm" disabled={!body.trim() || post.isPending}>
            Post
          </Button>
        </form>
      ) : (
        work.state === "decided" && (
          <p className="text-xs text-muted-foreground">The discussion closed with the decision.</p>
        )
      )}
    </section>
  );
}

function MyWork({ work }: { work: StageWork }) {
  const client = useQueryClient();
  const amend = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/stages/{idx}/evaluation/amend", {
          params: { path: { case_id: work.case_id, idx: work.idx } },
        }),
      ),
    onSuccess: (updated) => client.setQueryData(["stage", work.case_id, work.idx], updated),
    onError: (error) => toast.error(error.message),
  });
  if (!work.my_roles.includes("evaluator")) return null;
  const draft = work.mine.find((one) => one.state === "draft");
  const submitted = work.mine.filter((one) => one.state === "submitted");
  const lapsed = [...work.mine].reverse().find((one) => one.state === "lapsed");
  if (work.state === "waiting")
    return (
      <Notice tone="info" icon={<Clock />}>
        <p>The stage has not opened yet. You can start writing when the coordinator opens it.</p>
      </Notice>
    );
  if (work.allowed.evaluate && (draft || submitted.length === 0)) {
    return (
      <EvaluationForm
        key={draft?.id ?? "new"}
        work={work}
        draft={draft}
        start={draft ? undefined : lapsed}
        onSubmitted={() => undefined}
      />
    );
  }
  if (work.reads_evaluations && submitted.length > 0) {
    // Their own evaluation is in the list below with everyone's; here only what they can do.
    const current = submitted[submitted.length - 1];
    return (
      <section
        aria-labelledby="mine-heading"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 px-4 py-3"
      >
        <div>
          <h2 id="mine-heading" className="text-sm font-semibold">
            Your evaluation
          </h2>
          <p className="text-xs text-muted-foreground">
            {submitted.length > 1 ? `Amended (version ${current.version})` : "Submitted"}{" "}
            {current.submitted_at ? moment(current.submitted_at) : ""} · shown with the others below
          </p>
        </div>
        {work.allowed.amend && (
          <Button
            size="sm"
            variant="outline"
            disabled={amend.isPending}
            onClick={() => amend.mutate()}
          >
            Amend…
          </Button>
        )}
      </section>
    );
  }
  return (
    <section aria-labelledby="mine-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="mine-heading" className="text-base font-semibold">
          Your evaluation
        </h2>
        {work.allowed.amend && (
          <Button
            size="sm"
            variant="outline"
            disabled={amend.isPending}
            onClick={() => amend.mutate()}
          >
            Amend…
          </Button>
        )}
      </div>
      {submitted.length === 0 && lapsed && (
        <EvaluationCard form={work.form} evaluation={lapsed} title="Your unsubmitted draft" />
      )}
      {[...submitted].reverse().map((one, index) => (
        <EvaluationCard
          key={one.id}
          form={work.form}
          evaluation={one}
          title={
            submitted.length === 1
              ? "Submitted"
              : index === 0
                ? `Version ${one.version} (current)`
                : `Version ${one.version}${one.version === 1 ? " (original)" : ""}`
          }
        />
      ))}
      {work.state === "evaluating" && submitted.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Submitted evaluations are final. You will read the others when the stage reveals.
        </p>
      )}
    </section>
  );
}

function WorkSide({ work }: { work: StageWork }) {
  const session = useSession();
  const me = session.data?.user?.id;
  const sealed = work.rules.reveal === "sealed";
  const after = work.state === "revealed" || work.state === "decided";
  const evaluator = work.my_roles.includes("evaluator");
  return (
    <div className="space-y-6">
      <MyWork work={work} />
      <Roster work={work} />
      {work.reads_evaluations ? (
        <section aria-labelledby="evaluations-heading" className="space-y-3">
          <h2 id="evaluations-heading" className="text-sm font-semibold">
            Evaluations
          </h2>
          <Evaluations work={work} me={me} />
        </section>
      ) : (
        after &&
        sealed &&
        evaluator && (
          <Notice tone="info" icon={<LockKeyhole />}>
            <p>
              This stage is sealed: evaluators never read each other&apos;s evaluations. The decider
              and observers read them.
            </p>
          </Notice>
        )
      )}
      {/* Discussion before the decision: a consensus is recorded after it, and a decider reads it. */}
      <Discussion work={work} />
      <Tally work={work} />
      <Decisions work={work} />
      {work.allowed.decide && <DecideForm work={work} />}
    </div>
  );
}

function Banners({ work }: { work: StageWork }) {
  const sealed = work.rules.reveal === "sealed";
  const stamp = revealedLine(work.revealed_how, work.revealed_submitted, work.roster_size, sealed);
  return (
    <div className="space-y-2">
      {work.needs_intervention.map((line) => (
        <Notice key={line} tone="warn" icon={<TriangleAlert />}>
          <p>{line}</p>
        </Notice>
      ))}
      {work.blind_until_submitted && (
        <Notice tone="info" icon={<LockKeyhole />}>
          <p>
            The others&apos; evaluations are revealed, and you read them once you submit yours, so
            your evaluation stays your own. It will be marked as submitted after the reveal.
          </p>
        </Notice>
      )}
      {work.read_early && (
        <Notice tone="warn" icon={<Eye />}>
          <p>
            You are reading evaluations before the reveal, as this stage&apos;s chair rules allow.
            Each time you do is recorded in the case&apos;s history.
          </p>
        </Notice>
      )}
      {stamp && (
        <Notice tone={work.revealed_how === "closed_early" ? "warn" : "stamp"} icon={<Info />}>
          <p>
            {stamp}{" "}
            {work.revealed_at ? (
              <span className="tabular-nums">{moment(work.revealed_at)}</span>
            ) : null}
          </p>
          {work.close_reason && (
            <p className="text-[13px] opacity-90">Reason: {work.close_reason}</p>
          )}
        </Notice>
      )}
      {work.round > 1 && work.reopen_reason && (
        <Notice tone="info" icon={<History />}>
          <p>
            Reopened (round {work.round}): {work.reopen_reason}
          </p>
        </Notice>
      )}
      {work.state === "skipped" && (
        <Notice tone="info" icon={<Info />}>
          <p>This stage was skipped{work.skip_reason ? `: ${work.skip_reason}` : "."}</p>
        </Notice>
      )}
    </div>
  );
}

export function StagePage() {
  const params = useParams<{ id: string; idx: string }>();
  const caseId = decodeURIComponent(params.id);
  const idx = Number(params.idx);
  const stage = useStage(caseId, idx);
  const back = (title?: string) => (
    <Button variant="ghost" size="sm" asChild className="-ml-2 text-muted-foreground">
      <Link href={`/cases/${encodeURIComponent(caseId)}`}>
        <ArrowLeft data-icon="inline-start" />
        {title ?? "The case"}
      </Link>
    </Button>
  );
  if (stage.isPending)
    return (
      <main className="mx-auto w-full max-w-[1400px] flex-1 space-y-4 px-4 py-6 sm:px-6">
        {back()}
        <Skeleton className="h-8 w-72" />
        <Skeleton className="h-64 w-full" />
      </main>
    );
  if (stage.isError)
    return (
      <main className="mx-auto w-full max-w-[1400px] flex-1 space-y-3 px-4 py-6 sm:px-6">
        {back()}
        <h1 className="text-lg font-semibold">This stage is not available</h1>
        <p className="text-sm text-muted-foreground">
          {stage.error instanceof ApiError && stage.error.status === 403
            ? stage.error.message
            : "It does not exist, or you are not part of it."}
        </p>
      </main>
    );
  const work = stage.data;
  const evaluator = work.my_roles.includes("evaluator");
  const evaluators = work.roster.filter((one) => one.role === "evaluator").length;
  return (
    <main className="mx-auto w-full max-w-[1400px] flex-1 space-y-5 px-4 py-6 sm:px-6">
      {back(work.case_title)}
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-xl font-semibold tracking-tight">
            <span className="text-muted-foreground">Stage {work.idx + 1} ·</span> {work.name}
          </h1>
          <Badge variant="outline" className={cn("font-medium", STAGE_TONE[work.state])}>
            {STAGE_STATE[work.state]}
          </Badge>
          {work.my_roles.map((role) => (
            <Badge key={role} variant="secondary" className="font-normal">
              You: {ROLE_LABEL[role].toLowerCase()}
            </Badge>
          ))}
        </div>
        <p className="text-sm text-muted-foreground">
          {work.candidate_name}
          {work.deadline ? (
            <span className="tabular-nums"> · stage deadline {moment(work.deadline)}</span>
          ) : null}
        </p>
        <Collapsible>
          <CollapsibleTrigger className="flex items-center gap-1 text-xs font-medium text-muted-foreground underline-offset-2 hover:underline">
            <Info className="size-3.5" aria-hidden /> How this stage works: who reads what, when
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul className="mt-2 max-w-[75ch] list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
              {describeRules(work.rules).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </CollapsibleContent>
        </Collapsible>
      </header>
      <StageControls
        summary={{
          caseId: work.case_id,
          idx: work.idx,
          name: work.name,
          reveal: work.rules.reveal,
          quorum: work.rules.quorum,
          evaluators,
          submitted: work.submitted,
          rosterSize: work.roster_size,
        }}
        allowed={work.allowed}
      />
      <Banners work={work} />
      <Tabs defaultValue={evaluator ? "work" : "candidate"} className="gap-4">
        <TabsList className="lg:hidden">
          <TabsTrigger value="candidate">Candidate</TabsTrigger>
          <TabsTrigger value="work">{evaluator ? "Your evaluation" : "The stage"}</TabsTrigger>
        </TabsList>
        <div className="grid gap-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
          <TabsContent
            value="candidate"
            forceMount
            className="data-[state=inactive]:hidden lg:sticky lg:top-4 lg:block lg:max-h-[calc(100vh-2rem)] lg:self-start lg:overflow-y-auto lg:pr-2 lg:data-[state=inactive]:block"
          >
            <CandidateSide
              key={work.idx}
              caseId={work.case_id}
              stage={work.my_roles.length > 0 || work.manages ? work.idx : null}
              manages={work.manages}
            />
          </TabsContent>
          <TabsContent
            value="work"
            forceMount
            className="data-[state=inactive]:hidden lg:block lg:data-[state=inactive]:block"
          >
            <WorkSide work={work} />
          </TabsContent>
        </div>
      </Tabs>
    </main>
  );
}
