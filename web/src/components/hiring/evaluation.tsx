"use client";

// An evaluation: the form an evaluator fills in (saved as a private draft as they type, submitted
// once, for good), and the same answers read back -- their own, or, once the stage's rules allow
// it, a colleague's.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, Check, LoaderCircle, LockKeyhole } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { api, ApiError, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { moment, sentence } from "./words";

type StageWork = components["schemas"]["StageWork"];
type FormField = StageWork["form"][number];
type EvaluationView = components["schemas"]["EvaluationView"];
type Answers = Record<string, unknown>;

/** How long typing pauses before the draft is saved. */
const SAVE_AFTER_MS = 900;

function isAnswered(value: unknown): boolean {
  return value !== undefined && value !== null && !(typeof value === "string" && !value.trim());
}

/** The required questions still unanswered, by label, plus the recommendation. */
function missing(form: FormField[], answers: Answers, recommendation: string | null): string[] {
  const left = form
    .filter((one) => one.required && !isAnswered(answers[one.id]))
    .map((one) => one.label);
  return recommendation ? left : [...left, "Recommendation"];
}

function Field({
  field,
  value,
  onChange,
  disabled,
}: {
  field: FormField;
  value: unknown;
  onChange: (value: unknown) => void;
  disabled: boolean;
}) {
  const id = `field-${field.id}`;
  const label = (
    <div className="space-y-0.5">
      <Label htmlFor={field.type === "text" ? id : undefined} id={`${id}-label`}>
        {field.label}
        {field.required ? (
          <span className="text-muted-foreground" aria-hidden>
            {" "}
            *
          </span>
        ) : (
          <span className="font-normal text-muted-foreground"> (optional)</span>
        )}
      </Label>
      {field.help && <p className="text-xs text-muted-foreground">{field.help}</p>}
    </div>
  );
  if (field.type === "scale") {
    const points = Array.from({ length: field.scale }, (_, index) => index + 1);
    const anchors = field.anchors ?? {};
    return (
      <fieldset className="space-y-2" aria-labelledby={`${id}-label`}>
        {label}
        <ToggleGroup
          type="single"
          variant="outline"
          spacing={0}
          value={typeof value === "number" ? String(value) : ""}
          onValueChange={(next) => onChange(next ? Number(next) : null)}
          disabled={disabled}
          aria-labelledby={`${id}-label`}
          className="w-full"
        >
          {points.map((point) => (
            <ToggleGroupItem
              key={point}
              value={String(point)}
              aria-label={anchors[point] ? `${point}, ${anchors[point]}` : String(point)}
              className="h-10 flex-1 tabular-nums data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
            >
              {point}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        {Object.keys(anchors).length > 0 && (
          <div className="flex justify-between gap-2 text-[11px] text-muted-foreground">
            <span>{anchors[1] ? `1 · ${anchors[1]}` : ""}</span>
            <span className="text-right">
              {anchors[field.scale] ? `${field.scale} · ${anchors[field.scale]}` : ""}
            </span>
          </div>
        )}
      </fieldset>
    );
  }
  if (field.type === "choice") {
    return (
      <fieldset className="space-y-2" aria-labelledby={`${id}-label`}>
        {label}
        <RadioGroup
          value={typeof value === "string" ? value : ""}
          onValueChange={onChange}
          disabled={disabled}
          className="gap-1.5"
        >
          {field.options.map((option) => (
            <Label key={option} className="flex items-center gap-2 font-normal">
              <RadioGroupItem value={option} />
              {option}
            </Label>
          ))}
        </RadioGroup>
      </fieldset>
    );
  }
  if (field.type === "pass_fail") {
    return (
      <fieldset className="space-y-2" aria-labelledby={`${id}-label`}>
        {label}
        <ToggleGroup
          type="single"
          variant="outline"
          spacing={0}
          value={value === true ? "pass" : value === false ? "fail" : ""}
          onValueChange={(next) => onChange(next === "" ? null : next === "pass")}
          disabled={disabled}
        >
          <ToggleGroupItem
            value="pass"
            className="h-9 px-4 data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
          >
            Pass
          </ToggleGroupItem>
          <ToggleGroupItem
            value="fail"
            className="h-9 px-4 data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
          >
            Fail
          </ToggleGroupItem>
        </ToggleGroup>
      </fieldset>
    );
  }
  return (
    <div className="space-y-2">
      {label}
      <Textarea
        id={id}
        value={typeof value === "string" ? value : ""}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        maxLength={20000}
        className="field-sizing-content min-h-28"
      />
    </div>
  );
}

type SaveState =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved"; at: string }
  | { kind: "failed"; message: string };

export function EvaluationForm({
  work,
  draft,
  start,
  onSubmitted,
}: {
  work: StageWork;
  /** The draft being edited, if there is one yet. */
  draft: EvaluationView | undefined;
  /** What a new draft starts from: a lapsed draft, for a late evaluation. */
  start?: EvaluationView;
  onSubmitted: (work: StageWork) => void;
}) {
  const client = useQueryClient();
  const origin = draft ?? start;
  const [answers, setAnswers] = useState<Answers>(origin?.answers ?? {});
  const [recommendation, setRecommendation] = useState<string | null>(
    origin?.recommendation ?? null,
  );
  const [save, setSave] = useState<SaveState>(
    draft ? { kind: "saved", at: draft.updated_at } : { kind: "idle" },
  );
  const [confirming, setConfirming] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const dirty = useRef(false);
  const params = { path: { case_id: work.case_id, idx: work.idx } };
  const amending = draft !== undefined && work.mine.some((one) => one.state === "submitted");

  const persist = useMutation({
    mutationFn: async (body: { answers: Answers; recommendation: string | null }) =>
      unwrap(await api.PUT("/cases/{case_id}/stages/{idx}/evaluation", { params, body })),
    onMutate: () => setSave({ kind: "saving" }),
    onSuccess: (saved) => {
      setSave({ kind: "saved", at: saved.updated_at });
      setProblems([]);
    },
    onError: (error) => {
      const detail = error instanceof ApiError ? error.message : String(error);
      setSave({ kind: "failed", message: detail });
    },
  });

  // Save a pause after the last change; never on mount, so opening the page writes nothing.
  useEffect(() => {
    if (!dirty.current) return;
    const timer = window.setTimeout(
      () => persist.mutate({ answers, recommendation }),
      SAVE_AFTER_MS,
    );
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- persist is stable enough; re-arming on it would loop
  }, [answers, recommendation]);

  const submit = useMutation({
    // What is submitted is exactly what is on screen, sent with the submission itself: never
    // whatever autosave last reached the server.
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/stages/{idx}/evaluation/submit", {
          params,
          body: { answers, recommendation },
        }),
      ),
    onSuccess: (updated) => {
      setConfirming(false);
      client.setQueryData(["stage", work.case_id, work.idx], updated);
      void client.invalidateQueries({ queryKey: ["case", work.case_id] });
      void client.invalidateQueries({ queryKey: ["assignments-mine"] });
      toast.success(amending ? "Amendment submitted" : "Evaluation submitted");
      onSubmitted(updated);
    },
    onError: (error) => {
      setConfirming(false);
      if (error instanceof ApiError && error.problems.length) setProblems(error.problems);
      else toast.error(error.message);
    },
  });

  const discard = useMutation({
    mutationFn: async () =>
      unwrap(await api.DELETE("/cases/{case_id}/stages/{idx}/evaluation", { params })),
    onSuccess: (updated) => {
      client.setQueryData(["stage", work.case_id, work.idx], updated);
      toast.success("Amendment discarded");
    },
    onError: (error) => toast.error(error.message),
  });

  function change(id: string, value: unknown) {
    dirty.current = true;
    setAnswers((current) => ({ ...current, [id]: value }));
  }
  const left = useMemo(
    () => missing(work.form, answers, recommendation),
    [work.form, answers, recommendation],
  );
  const busy = submit.isPending;

  return (
    <section aria-labelledby="my-evaluation" className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="my-evaluation" className="text-base font-semibold">
          {amending ? "Amend your evaluation" : "Your evaluation"}
        </h2>
        <SaveLine save={save} onRetry={() => persist.mutate({ answers, recommendation })} />
      </div>
      {amending ? (
        <p className="text-sm text-muted-foreground">
          Your submitted evaluation stays exactly as it was, and everyone who reads the stage sees
          both, with this one marked as amended after the reveal.
        </p>
      ) : (
        <p className="flex items-start gap-2 text-sm text-muted-foreground">
          <LockKeyhole className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          Only you can read this draft. It is saved as you go.
          {start && !draft
            ? " It starts from the draft you had not submitted when the stage revealed."
            : ""}
        </p>
      )}
      <form
        className="space-y-6"
        onSubmit={(event) => {
          event.preventDefault();
          if (left.length === 0) setConfirming(true);
        }}
      >
        {work.form.map((field) => (
          <Field
            key={field.id}
            field={field}
            value={answers[field.id]}
            onChange={(value) => change(field.id, value)}
            disabled={busy}
          />
        ))}
        <fieldset className="space-y-2 border-t pt-5" aria-labelledby="recommendation-label">
          <Label id="recommendation-label">
            Overall recommendation
            <span className="text-muted-foreground" aria-hidden>
              {" "}
              *
            </span>
          </Label>
          <ToggleGroup
            type="single"
            variant="outline"
            spacing={1}
            value={recommendation ?? ""}
            onValueChange={(next) => {
              dirty.current = true;
              setRecommendation(next || null);
            }}
            disabled={busy}
            aria-labelledby="recommendation-label"
            className="grid w-full grid-cols-1 sm:auto-cols-fr sm:grid-flow-col"
          >
            {work.recommendation.map((option) => (
              <ToggleGroupItem
                key={option}
                value={option}
                className="h-10 w-full px-3 data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
              >
                {sentence(option)}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </fieldset>
        {problems.length > 0 && (
          <div
            role="alert"
            className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm"
          >
            <p className="font-medium">Not submitted</p>
            <ul className="mt-1 list-disc pl-5">
              {problems.map((one) => (
                <li key={one}>{one}</li>
              ))}
            </ul>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={busy || left.length > 0}>
            {busy && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            {amending ? "Submit amendment…" : "Submit evaluation…"}
          </Button>
          {amending && (
            <Button
              type="button"
              variant="ghost"
              disabled={discard.isPending}
              onClick={() => discard.mutate()}
            >
              Discard amendment
            </Button>
          )}
          {left.length > 0 && (
            <p className="text-xs text-muted-foreground">Still to answer: {left.join(", ")}</p>
          )}
        </div>
      </form>
      <Dialog open={confirming} onOpenChange={setConfirming}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {amending ? "Submit this amendment?" : "Submit your evaluation?"}
            </DialogTitle>
            <DialogDescription>
              {amending
                ? "It is final. Your earlier version stays visible beside it."
                : "It is final: a submitted evaluation is never changed. After the reveal you may add an amendment, and this version stays visible beside it."}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirming(false)}>
              Keep editing
            </Button>
            <Button disabled={busy} onClick={() => submit.mutate()}>
              {busy && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
              Submit
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}

function SaveLine({ save, onRetry }: { save: SaveState; onRetry: () => void }) {
  if (save.kind === "idle") return null;
  if (save.kind === "saving")
    return (
      <span className="flex items-center gap-1 text-xs text-muted-foreground" aria-live="polite">
        <LoaderCircle className="size-3 animate-spin" aria-hidden /> Saving…
      </span>
    );
  if (save.kind === "failed")
    return (
      <span className="flex items-center gap-1.5 text-xs text-destructive" role="status">
        <CircleAlert className="size-3" aria-hidden /> Not saved: {save.message}
        <button
          type="button"
          className="font-medium underline underline-offset-2"
          onClick={onRetry}
        >
          Retry
        </button>
      </span>
    );
  return (
    <span className="flex items-center gap-1 text-xs text-muted-foreground" aria-live="polite">
      <Check className="size-3" aria-hidden /> Draft saved {moment(save.at)}
    </span>
  );
}

function Answer({ field, value }: { field: FormField; value: unknown }) {
  if (!isAnswered(value)) return <span className="text-muted-foreground">—</span>;
  if (field.type === "scale") {
    const anchor = field.anchors?.[value as number];
    return (
      <span className="tabular-nums">
        <strong className="font-semibold">{String(value)}</strong>
        <span className="text-muted-foreground"> / {field.scale}</span>
        {anchor && <span className="text-muted-foreground"> · {anchor}</span>}
      </span>
    );
  }
  if (field.type === "pass_fail") return <span>{value ? "Pass" : "Fail"}</span>;
  if (field.type === "text")
    return <p className="text-[13.5px] leading-relaxed whitespace-pre-wrap">{String(value)}</p>;
  return <span>{String(value)}</span>;
}

/** One evaluation, read back. */
export function EvaluationCard({
  form,
  evaluation,
  title,
  badges,
}: {
  form: FormField[];
  evaluation: EvaluationView;
  title: string;
  badges?: React.ReactNode;
}) {
  return (
    <article className="space-y-3 rounded-lg border bg-card p-4">
      <header className="flex flex-wrap items-center gap-2">
        <h3 className="font-medium">{title}</h3>
        {evaluation.recommendation && (
          <Badge variant="secondary">{sentence(evaluation.recommendation)}</Badge>
        )}
        {badges}
      </header>
      <dl className="space-y-2.5 text-sm">
        {form.map((field) => (
          <div
            key={field.id}
            className={
              field.type === "text" ? "space-y-0.5" : "flex flex-wrap justify-between gap-x-4"
            }
          >
            <dt className="text-muted-foreground">{field.label}</dt>
            <dd>
              <Answer field={field} value={evaluation.answers[field.id]} />
            </dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-muted-foreground tabular-nums">
        {evaluation.state === "submitted" && evaluation.submitted_at
          ? `Submitted ${moment(evaluation.submitted_at)}`
          : evaluation.state === "lapsed"
            ? `Draft, not submitted before the stage moved on (last saved ${moment(evaluation.updated_at)})`
            : `Draft, saved ${moment(evaluation.updated_at)}`}
        {evaluation.after_reveal && evaluation.state === "submitted" ? " · after the reveal" : ""}
      </p>
    </article>
  );
}
