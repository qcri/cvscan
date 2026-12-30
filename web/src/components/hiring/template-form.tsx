"use client";

// The template as a form. It edits the YAML document in place rather than regenerating it, so the
// comments, the order and the inline style of whatever the form does not touch are kept: an admin
// can switch between the form and the YAML at any point and lose nothing. The server's check stays
// the only judge of validity; the form only makes the common edits hard to get wrong.
import { ArrowDown, ArrowUp, ChevronRight, Plus, Trash2 } from "lucide-react";
import { useId, useMemo, useState } from "react";
import {
  type Document,
  isCollection,
  isScalar,
  isSeq,
  parseDocument,
  Scalar,
  visit,
  type YAMLSeq,
} from "yaml";

import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { IconButton } from "@/components/icon-button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { sentence } from "./words";

type Path = (string | number)[];
type Json = Record<string, unknown>;

/** The values a template stage reads with, when the YAML leaves them out (the server's defaults). */
const STAGE_DEFAULTS = {
  reveal: "all_submitted",
  ai_visibility: "after_reveal",
  chair_access: "status_only",
  earlier_stages: "decision_only",
  recommendation: ["strong yes", "yes", "no", "strong no"],
  decision: { rule: "single", decider: "chair", outcomes: ["advance", "reject", "hold"] },
};
const CASE_OUTCOMES = ["hired", "not hired"];

const REVEAL = [
  { value: "all_submitted", label: "When everyone has submitted" },
  { value: "quorum_or_close", label: "When the coordinator closes it, after a quorum" },
  { value: "deadline", label: "At the deadline" },
  { value: "sealed", label: "Never to evaluators (sealed)" },
];
const AI = [
  { value: "after_reveal", label: "After the reveal" },
  { value: "after_submission", label: "After each evaluator submits" },
  { value: "always", label: "From the start" },
  { value: "never", label: "Not in this stage" },
];
const CHAIR = [
  { value: "status_only", label: "Who has submitted, not what" },
  { value: "after_own_submission", label: "Evaluations, after submitting their own" },
  { value: "as_submitted", label: "Each evaluation as it arrives (chair does not evaluate)" },
];
const EARLIER = [
  { value: "nothing", label: "Nothing" },
  { value: "decision_only", label: "Their decisions only" },
  { value: "full", label: "Everything, once decided" },
];
const DECISION_RULE = [
  { value: "single", label: "One person decides" },
  { value: "vote", label: "Recommendations are counted" },
  { value: "consensus", label: "The panel reaches consensus" },
];
const DECIDER = [
  { value: "chair", label: "The stage's chair" },
  { value: "coordinator", label: "The case's coordinator" },
];
/** A stage's rules in a few words, for its line when folded. */
function revealShort(reveal: string, quorum: number | undefined): string {
  if (reveal === "quorum_or_close")
    // Closing reveals; the quorum is how many submissions let the coordinator close without a
    // reason (closing earlier needs one), not a condition for revealing.
    return `blind until the coordinator closes it (quorum ${quorum ?? "not set"})`;
  return (
    {
      all_submitted: "blind until everyone submits",
      deadline: "blind until the deadline",
      sealed: "sealed: only the decider reads",
    }[reveal] ?? reveal
  );
}
function decidesShort(decision: Json): string {
  const who =
    (str(decision.decider) || STAGE_DEFAULTS.decision.decider) === "chair"
      ? "chair"
      : "coordinator";
  const rule = str(decision.rule) || STAGE_DEFAULTS.decision.rule;
  if (rule === "vote") return `vote, recorded by the ${who}`;
  if (rule === "consensus") return `consensus, recorded by the ${who}`;
  return `the ${who} decides`;
}
/** A question in a few words: its kind and what it needs. */
function questionShort(field: Json): string {
  const type = str(field.type) || "scale";
  const kind =
    type === "scale"
      ? `Scale 1–${num(field.scale) ?? 5}`
      : type === "choice"
        ? `Choice of ${strs(field.options, []).length}`
        : type === "pass_fail"
          ? "Pass / fail"
          : "Text";
  const required = typeof field.required === "boolean" ? field.required : type !== "text";
  return required ? kind : `${kind} · optional`;
}
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The chevron of a fold, turned while open. Its trigger carries `group`. */
function Fold() {
  return (
    <ChevronRight
      aria-hidden
      className="size-4 shrink-0 text-muted-foreground transition-transform group-data-[state=open]:rotate-90"
    />
  );
}

const FIELD_TYPES = [
  { value: "scale", label: "Scale" },
  { value: "choice", label: "Choice" },
  { value: "pass_fail", label: "Pass / fail" },
  { value: "text", label: "Text" },
];

/** Applies one change to a fresh parse of `source` and returns the new YAML. */
export function edited(source: string, change: (doc: Document) => void): string {
  const doc = parseDocument(source) as unknown as Document;
  if (doc.contents === null) doc.contents = doc.createNode({});
  change(doc);
  return doc.toString({ lineWidth: 0 });
}

/** Sets a value, keeping the node's style when it is a plain value; removes it when `undefined`. */
export function put(doc: Document, path: Path, value: unknown) {
  if (value === undefined) {
    if (doc.hasIn(path)) doc.deleteIn(path);
    return;
  }
  // A missing (or empty) parent is made a mapping. Left to the library, a numeric key such as a
  // scale point would make it a list, padded with nulls ("anchors: [null, …, Excellent]"). Lists
  // the form indexes into (stages, questions) always exist by the time it does.
  for (let depth = 1; depth < path.length; depth++) {
    const parent = path.slice(0, depth);
    if (!isCollection(doc.getIn(parent, true)))
      doc.setIn(parent, doc.createNode({}, { flow: true }));
  }
  const node = doc.getIn(path, true);
  if (isScalar(node) && (value === null || typeof value !== "object")) {
    node.value = value;
    if (multiline(value) && !String(node.type).startsWith("BLOCK")) node.type = "BLOCK_LITERAL";
    return;
  }
  if (isSeq(node) && Array.isArray(value) && value.every((one) => !isObject(one))) {
    reconcile(doc, node, value);
    return;
  }
  if (multiline(value)) {
    const block = new Scalar(value);
    block.type = "BLOCK_LITERAL";
    doc.setIn(path, block);
    return;
  }
  doc.setIn(path, isObject(value) ? doc.createNode(value, { flow: true }) : value);
}

const isObject = (value: unknown) => typeof value === "object" && value !== null;
const multiline = (value: unknown) => typeof value === "string" && value.includes("\n");

/** Makes a list of words read `wanted` while keeping its items' nodes, and so their comments and
 * style: an item kept or moved keeps its own node, a renamed one (the word at that place no longer
 * wanted anywhere) is edited in place, and only a new word gets a new node. */
function reconcile(doc: Document, seq: YAMLSeq, wanted: unknown[]) {
  const old = [...seq.items];
  const used = new Set<number>();
  const keep = new Set(wanted);
  const next: unknown[] = wanted.map((value) => {
    const at = old.findIndex((item, k) => !used.has(k) && isScalar(item) && item.value === value);
    if (at < 0) return null;
    used.add(at);
    return old[at];
  });
  next.forEach((item, k) => {
    if (item) return;
    const there = old[k];
    if (there && !used.has(k) && isScalar(there) && !keep.has(there.value)) {
      used.add(k);
      there.value = wanted[k];
      next[k] = there;
    } else next[k] = doc.createNode(wanted[k]);
  });
  seq.items = next;
}

/** Moves, removes or appends an item of the list at `path`, keeping its comments with it. */
export function moveItem(doc: Document, path: Path, from: number, to: number) {
  const seq = doc.getIn(path, true);
  if (!isSeq(seq) || to < 0 || to >= seq.items.length) return;
  const [item] = seq.items.splice(from, 1);
  seq.items.splice(to, 0, item);
}
export function removeItem(doc: Document, path: Path, at: number) {
  const seq = doc.getIn(path, true);
  if (isSeq(seq)) seq.items.splice(at, 1);
}
export function appendItem(doc: Document, path: Path, value: unknown, flow: boolean) {
  const seq = doc.getIn(path, true);
  const node = doc.createNode(value, { flow });
  if (isSeq(seq)) seq.items.push(node);
  else doc.setIn(path, doc.createNode([value], { flow }));
}

/** A field id from its label: lower case, words joined by underscores, unique in the stage. */
export function idFor(label: string, taken: string[]): string {
  const base =
    label
      .toLowerCase()
      .normalize("NFKD")
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .replace(/^[^a-z]+/, "")
      .slice(0, 36) || "question";
  let id = base;
  for (let n = 2; taken.includes(id); n++) id = `${base}_${n}`;
  return id;
}

const isMap = (value: unknown): value is Json =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Why the form cannot show this template yet, if it cannot: a draft written on the YAML tab can be
 * half done (a stage or a question started as an empty list item). That is a normal state of a
 * draft, so the form says where to finish it instead of failing. Whether the template is valid is
 * still the server's call; this only asks whether the form can lay it out. */
/** Whether the document reuses a part through an alias. */
export function usesAliases(doc: Document): boolean {
  let found = false;
  visit(doc, {
    Alias() {
      found = true;
      return visit.BREAK;
    },
  });
  return found;
}

export function shapeProblem(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (!isMap(value)) return "The template should be a set of keys (name, stages, …).";
  if (value.stages === undefined || value.stages === null) return null;
  if (!Array.isArray(value.stages)) return "stages should be a list.";
  for (const [k, stage] of value.stages.entries()) {
    if (!isMap(stage)) return `Stage ${k + 1} is empty or not a set of keys.`;
    if (stage.form === undefined || stage.form === null) continue;
    if (!Array.isArray(stage.form)) return `Stage ${k + 1}: form should be a list of questions.`;
    for (const [q, field] of stage.form.entries())
      if (!isMap(field)) return `Stage ${k + 1}, question ${q + 1} is empty or not a set of keys.`;
  }
  return null;
}

export function TemplateForm({
  source,
  onChange,
}: {
  source: string;
  onChange: (next: string) => void;
}) {
  // Stages fold, so a long procedure reads as an outline; the one being worked on opens.
  const [open, setOpen] = useState<number[]>([]);
  // One question is edited at a time, in the whole template; the rest stay one line each.
  const [editing, setEditing] = useState<{ stage: number; question: number } | null>(null);
  const parsed = useMemo(() => {
    const doc = parseDocument(source);
    if (doc.errors.length) return { error: doc.errors[0].message, value: null };
    // The form reads the template resolved, but writes the text; through an alias (`*panel`) a
    // change meant for one stage would rewrite or drop what it points at. Those edits belong on
    // the YAML tab.
    if (usesAliases(doc))
      return {
        error: "it reuses parts with YAML anchors and aliases (&name, *name).",
        value: null,
      };
    const value: unknown = doc.toJS();
    const problem = shapeProblem(value);
    if (problem) return { error: problem, value: null };
    return { error: null, value: (value ?? {}) as Json };
  }, [source]);
  if (parsed.error || !parsed.value)
    return (
      <div role="alert" className="rounded-lg border border-dashed p-6 text-sm">
        <p className="font-medium">The form cannot show this template yet.</p>
        <p className="mt-1 text-muted-foreground">Edit it on the YAML tab: {parsed.error}</p>
      </div>
    );
  const t = parsed.value;
  const change = (fn: (doc: Document) => void) => onChange(edited(source, fn));
  const stages = (Array.isArray(t.stages) ? t.stages : []) as Json[];
  const outcomes = strs(t.outcomes, CASE_OUTCOMES);
  const description = str(t.description);
  // A one-stage template has nothing to outline: it opens.
  const isOpen = (i: number) => stages.length === 1 || open.includes(i);
  const toggle = (i: number, next: boolean) =>
    setOpen((now) => (next ? [...now, i] : now.filter((one) => one !== i)));
  // Open stages move and go with their stage.
  const moveStage = (from: number, to: number) => {
    change((d) => moveItem(d, ["stages"], from, to));
    const swap = (one: number) => (one === from ? to : one === to ? from : one);
    setOpen((now) => now.map(swap));
    setEditing((now) => now && { ...now, stage: swap(now.stage) });
  };
  const removeStage = (at: number) => {
    change((d) => removeItem(d, ["stages"], at));
    setOpen((now) => now.filter((one) => one !== at).map((one) => (one > at ? one - 1 : one)));
    setEditing((now) =>
      !now || now.stage === at
        ? null
        : { ...now, stage: now.stage > at ? now.stage - 1 : now.stage },
    );
  };
  return (
    <div className="space-y-4">
      <Collapsible className="rounded-lg border bg-card">
        <CollapsibleTrigger className="group flex w-full items-start gap-3 rounded-lg p-4 text-left">
          <span className="mt-0.5">
            <Fold />
          </span>
          <span className="min-w-0 flex-1 space-y-1">
            <span className="block text-sm font-medium">Description and outcomes</span>
            <span className="line-clamp-2 block text-sm text-muted-foreground group-data-[state=open]:hidden">
              {description || "No description."}
            </span>
            <span className="block text-xs text-muted-foreground group-data-[state=open]:hidden">
              A case ends as {outcomes.join(", ")} or withdrawn.
            </span>
          </span>
        </CollapsibleTrigger>
        <CollapsibleContent className="space-y-3 px-4 pb-4">
          <TextRow
            label="Name"
            value={str(t.name)}
            onChange={(v) => change((d) => put(d, ["name"], v))}
          />
          <TextRow
            label="Description"
            multiline
            optional
            value={str(t.description)}
            onChange={(v) => change((d) => put(d, ["description"], v || undefined))}
          />
          <OptionList
            label="How a case can end"
            hint="Besides being withdrawn, which is always possible."
            items={strs(t.outcomes, CASE_OUTCOMES)}
            onChange={(items) => change((d) => put(d, ["outcomes"], items))}
          />
        </CollapsibleContent>
      </Collapsible>
      <ol className="space-y-2" aria-label="Stages">
        {stages.map((stage, i) => (
          <StageCard
            key={i}
            index={i}
            count={stages.length}
            stage={stage}
            change={change}
            names={stages.map((one) => str(one.name))}
            open={isOpen(i)}
            onOpenChange={(next) => toggle(i, next)}
            onMove={moveStage}
            onRemove={removeStage}
            editing={editing?.stage === i ? editing.question : null}
            onEdit={(question) => setEditing(question === null ? null : { stage: i, question })}
          />
        ))}
      </ol>
      <Button
        variant="outline"
        onClick={() =>
          change((d) => {
            const taken = stages.map((one) => str(one.name));
            let n = stages.length + 1;
            while (taken.includes(`Stage ${n}`)) n++;
            appendItem(
              d,
              ["stages"],
              {
                name: `Stage ${n}`,
                form: [{ id: "overall", type: "scale", label: "Overall", scale: 5 }],
              },
              false,
            );
            setOpen((now) => [...now, stages.length]);
          })
        }
      >
        <Plus data-icon="inline-start" />
        Add a stage
      </Button>
    </div>
  );
}

function StageCard({
  index,
  count,
  stage,
  names,
  change,
  open,
  onOpenChange,
  onMove,
  onRemove,
  editing,
  onEdit,
}: {
  index: number;
  count: number;
  stage: Json;
  names: string[];
  change: (fn: (doc: Document) => void) => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onMove: (from: number, to: number) => void;
  onRemove: (at: number) => void;
  editing: number | null;
  onEdit: (question: number | null) => void;
}) {
  const setEditing = onEdit;
  const at = (...rest: Path): Path => ["stages", index, ...rest];
  const form = (Array.isArray(stage.form) ? stage.form : []) as Json[];
  const decision = (stage.decision ?? {}) as Json;
  const reveal = str(stage.reveal) || STAGE_DEFAULTS.reveal;
  const rule = str(decision.rule) || STAGE_DEFAULTS.decision.rule;
  const ids = form.map((one) => str(one.id));
  const name = str(stage.name);
  const summary = [
    plural(form.length, "question", "questions"),
    revealShort(reveal, num(stage.quorum)),
    decidesShort(decision),
  ].join(" · ");
  return (
    <li className="rounded-lg border bg-card">
      <Collapsible open={open} onOpenChange={onOpenChange}>
        <div className="flex items-center gap-2 py-2 pr-2 pl-4">
          <CollapsibleTrigger className="group flex min-w-0 flex-1 items-center gap-3 py-1 text-left">
            <Fold />
            <span className="w-4 shrink-0 text-sm font-semibold text-muted-foreground tabular-nums">
              {index + 1}
            </span>
            <span className="min-w-0">
              <span className="line-clamp-2 block text-sm font-medium">
                {name || "Untitled stage"}
              </span>
              <span className="block truncate text-xs text-muted-foreground">{summary}</span>
            </span>
          </CollapsibleTrigger>
          <div className="flex shrink-0 gap-0.5">
            <IconButton
              label="Move stage up"
              size="icon-sm"
              variant="ghost"
              disabled={index === 0}
              onClick={() => onMove(index, index - 1)}
            >
              <ArrowUp />
            </IconButton>
            <IconButton
              label="Move stage down"
              size="icon-sm"
              variant="ghost"
              disabled={index === count - 1}
              onClick={() => onMove(index, index + 1)}
            >
              <ArrowDown />
            </IconButton>
            <IconButton
              label="Remove stage"
              size="icon-sm"
              variant="ghost"
              disabled={count === 1}
              onClick={() => onRemove(index)}
            >
              <Trash2 />
            </IconButton>
          </div>
        </div>
        <CollapsibleContent className="space-y-5 border-t p-4">
          <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
            <TextRow
              label="Stage name"
              value={name}
              onChange={(v) => change((d) => put(d, at("name"), v))}
              invalid={names.filter((one) => one === name).length > 1}
            />
            <TextRow
              label="What happens in this stage"
              multiline
              optional
              value={str(stage.description)}
              onChange={(v) => change((d) => put(d, at("description"), v || undefined))}
            />
          </div>

          <fieldset className="min-w-0 space-y-2">
            <legend className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
              What each evaluator fills in
            </legend>
            <ul className="divide-y rounded-md border bg-background">
              {form.map((field, j) => (
                <QuestionItem
                  key={j}
                  field={field}
                  index={j}
                  count={form.length}
                  open={editing === j}
                  onOpenChange={(next) => setEditing(next ? j : null)}
                  onMove={(to) => {
                    change((d) => moveItem(d, at("form"), j, to));
                    // The open question stays open, wherever it now is.
                    if (editing === j) setEditing(to);
                    else if (editing === to) setEditing(j);
                  }}
                  onRemove={() => {
                    change((d) => removeItem(d, at("form"), j));
                    if (editing === j) setEditing(null);
                    else if (editing !== null && editing > j) setEditing(editing - 1);
                  }}
                >
                  <FieldRow field={field} path={at("form", j)} ids={ids} change={change} />
                </QuestionItem>
              ))}
            </ul>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                change((d) =>
                  appendItem(
                    d,
                    at("form"),
                    { id: idFor("question", ids), type: "scale", label: "New question", scale: 5 },
                    true,
                  ),
                );
                setEditing(form.length);
              }}
            >
              <Plus data-icon="inline-start" />
              Add a question
            </Button>
            <OptionList
              label="Overall recommendation"
              hint="Every evaluator picks one, in this order."
              items={strs(stage.recommendation, STAGE_DEFAULTS.recommendation)}
              onChange={(items) => change((d) => put(d, at("recommendation"), items))}
            />
          </fieldset>

          <Collapsible className="rounded-md border">
            <CollapsibleTrigger className="group flex w-full items-start gap-2 rounded-md p-3 text-left">
              <span className="mt-0.5">
                <Fold />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-medium">Who sees what, and the decision</span>
                <span className="block text-xs text-muted-foreground group-data-[state=open]:hidden">
                  {sentence(revealShort(reveal, num(stage.quorum)))}; {decidesShort(decision)}.
                </span>
              </span>
            </CollapsibleTrigger>
            <CollapsibleContent className="space-y-5 px-3 pb-3">
              <fieldset className="grid min-w-0 gap-3 sm:grid-cols-2">
                <legend className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                  Who sees what, when
                </legend>
                <Choice
                  label="Evaluators see each other's evaluations"
                  value={reveal}
                  options={REVEAL}
                  onChange={(v) =>
                    change((d) => {
                      put(d, at("reveal"), v);
                      // A quorum belongs to `quorum_or_close` alone; the check refuses it anywhere else.
                      if (v === "quorum_or_close" && !d.hasIn(at("quorum")))
                        put(d, at("quorum"), 2);
                      if (v !== "quorum_or_close") put(d, at("quorum"), undefined);
                    })
                  }
                />
                {reveal === "quorum_or_close" && (
                  <NumberRow
                    label="Quorum (submissions needed)"
                    value={num(stage.quorum)}
                    min={1}
                    max={50}
                    onChange={(v) => change((d) => put(d, at("quorum"), v))}
                  />
                )}
                <Choice
                  label="cvscan's own assessment is shown"
                  value={str(stage.ai_visibility) || STAGE_DEFAULTS.ai_visibility}
                  options={AI}
                  onChange={(v) => change((d) => put(d, at("ai_visibility"), v))}
                />
                <Choice
                  label="Before the reveal, the chair reads"
                  value={str(stage.chair_access) || STAGE_DEFAULTS.chair_access}
                  options={CHAIR}
                  onChange={(v) => change((d) => put(d, at("chair_access"), v))}
                />
                <Choice
                  label="Of earlier stages, evaluators see"
                  value={str(stage.earlier_stages) || STAGE_DEFAULTS.earlier_stages}
                  options={EARLIER}
                  onChange={(v) => change((d) => put(d, at("earlier_stages"), v))}
                />
              </fieldset>

              <fieldset className="grid min-w-0 gap-3 sm:grid-cols-2">
                <legend className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                  The decision
                </legend>
                <Choice
                  label="How it is reached"
                  value={rule}
                  options={DECISION_RULE}
                  onChange={(v) =>
                    change((d) => {
                      put(d, at("decision", "rule"), v);
                      if (v !== "vote") put(d, at("decision", "at_least"), undefined);
                    })
                  }
                />
                <Choice
                  label="Who records it"
                  value={str(decision.decider) || STAGE_DEFAULTS.decision.decider}
                  options={DECIDER}
                  onChange={(v) => change((d) => put(d, at("decision", "decider"), v))}
                />
                {rule === "vote" && (
                  <NumberRow
                    label="Matching recommendations to carry (blank: simple majority)"
                    value={num(decision.at_least)}
                    min={1}
                    max={50}
                    onChange={(v) => change((d) => put(d, at("decision", "at_least"), v))}
                  />
                )}
                <div className="sm:col-span-2">
                  <OptionList
                    label="Outcomes the decider picks from"
                    items={strs(decision.outcomes, STAGE_DEFAULTS.decision.outcomes)}
                    onChange={(items) => change((d) => put(d, at("decision", "outcomes"), items))}
                  />
                </div>
              </fieldset>
            </CollapsibleContent>
          </Collapsible>
        </CollapsibleContent>
      </Collapsible>
    </li>
  );
}

/** One question as a line -- its label, kind and whether it is required -- that opens to edit. */
function QuestionItem({
  field,
  index,
  count,
  open,
  onOpenChange,
  onMove,
  onRemove,
  children,
}: {
  field: Json;
  index: number;
  count: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onMove: (to: number) => void;
  onRemove: () => void;
  children: React.ReactNode;
}) {
  return (
    <li>
      <Collapsible open={open} onOpenChange={onOpenChange}>
        <div className="flex items-center gap-2 py-1 pr-1.5 pl-3">
          <CollapsibleTrigger className="group flex min-w-0 flex-1 items-center gap-2.5 py-1.5 text-left text-sm">
            <Fold />
            <span className="min-w-0 flex-1">
              <span className="block truncate">{str(field.label) || "Untitled question"}</span>
              {/* On a narrow screen the kind goes under the label, so the label keeps its room. */}
              <span className="block truncate text-xs text-muted-foreground sm:hidden">
                {questionShort(field)}
              </span>
            </span>
            <span className="hidden shrink-0 text-xs text-muted-foreground sm:block">
              {questionShort(field)}
            </span>
          </CollapsibleTrigger>
          <div className="flex shrink-0 gap-0.5">
            <IconButton
              label="Move question up"
              size="icon-xs"
              variant="ghost"
              disabled={index === 0}
              onClick={() => onMove(index - 1)}
            >
              <ArrowUp />
            </IconButton>
            <IconButton
              label="Move question down"
              size="icon-xs"
              variant="ghost"
              disabled={index === count - 1}
              onClick={() => onMove(index + 1)}
            >
              <ArrowDown />
            </IconButton>
            <IconButton
              label="Remove question"
              size="icon-xs"
              variant="ghost"
              disabled={count === 1}
              onClick={onRemove}
            >
              <Trash2 />
            </IconButton>
          </div>
        </div>
        <CollapsibleContent className="border-t bg-muted/30 p-3">{children}</CollapsibleContent>
      </Collapsible>
    </li>
  );
}

function FieldRow({
  field,
  path,
  ids,
  change,
}: {
  field: Json;
  path: Path;
  ids: string[];
  change: (fn: (doc: Document) => void) => void;
}) {
  const type = str(field.type) || "scale";
  const at = (...rest: Path): Path => [...path, ...rest];
  const scale = num(field.scale) ?? 5;
  const anchors = (field.anchors ?? {}) as Record<string, unknown>;
  const required = typeof field.required === "boolean" ? field.required : type !== "text";
  const id = str(field.id);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[12rem] flex-1">
          <TextRow
            label="Question"
            value={str(field.label)}
            onChange={(v) =>
              change((d) => {
                put(d, at("label"), v);
                // A question still carrying the id it was made with takes one from its label.
                if (/^question(_\d+)?$/.test(id) && v.trim())
                  put(
                    d,
                    at("id"),
                    idFor(
                      v,
                      ids.filter((one) => one !== id),
                    ),
                  );
              })
            }
          />
        </div>
        <div className="w-36">
          <Choice
            label="Kind"
            value={type}
            options={FIELD_TYPES}
            onChange={(v) =>
              change((d) => {
                put(d, at("type"), v);
                // Each kind's own settings go with it; the check refuses the others' leftovers.
                for (const key of ["scale", "anchors", "options"]) put(d, at(key), undefined);
                if (v === "scale") put(d, at("scale"), 5);
                if (v === "choice") put(d, at("options"), ["first", "second"]);
              })
            }
          />
        </div>
        <label className="flex h-9 items-center gap-2 text-sm">
          <Switch
            checked={required}
            onCheckedChange={(next) =>
              change((d) => put(d, at("required"), next === (type !== "text") ? undefined : next))
            }
          />
          Required
        </label>
      </div>
      {type === "scale" && (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="text-muted-foreground">From 1 to</span>
            <Select
              value={String(scale)}
              onValueChange={(v) =>
                change((d) => {
                  put(d, at("scale"), Number(v));
                  for (const key of Object.keys(anchors))
                    if (Number(key) > Number(v)) d.deleteIn(at("anchors", Number(key)));
                })
              }
            >
              <SelectTrigger className="h-8 w-20" aria-label="Highest point on the scale">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {[2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => (
                  <SelectItem key={n} value={String(n)}>
                    {n}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <span className="text-xs text-muted-foreground">
              Words for any point help evaluators use the scale alike.
            </span>
          </div>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-1.5">
            {Array.from({ length: scale }, (_, k) => k + 1).map((point) => (
              <label key={point} className="flex items-center gap-1.5">
                <span className="w-5 shrink-0 text-right text-xs text-muted-foreground tabular-nums">
                  {point}
                </span>
                <Input
                  aria-label={`Words for ${point}`}
                  placeholder="optional"
                  value={str(anchors[point])}
                  className="h-8 text-xs"
                  onChange={(event) =>
                    change((d) => put(d, at("anchors", point), event.target.value || undefined))
                  }
                />
              </label>
            ))}
          </div>
        </div>
      )}
      {type === "choice" && (
        <OptionList
          label="Options"
          items={strs(field.options, [])}
          onChange={(items) => change((d) => put(d, at("options"), items))}
        />
      )}
      <details className="text-xs">
        <summary className="cursor-pointer text-muted-foreground">More</summary>
        <div className="mt-2 grid gap-2 sm:grid-cols-[12rem_1fr]">
          <TextRow
            label="Id (used in exports)"
            value={id}
            mono
            onChange={(v) => change((d) => put(d, at("id"), v))}
            invalid={
              !/^[a-z][a-z0-9_]{0,39}$/.test(id) || ids.filter((one) => one === id).length > 1
            }
          />
          <TextRow
            label="Help for evaluators"
            optional
            value={str(field.help)}
            onChange={(v) => change((d) => put(d, at("help"), v || undefined))}
          />
        </div>
      </details>
    </div>
  );
}

// Inputs

function TextRow({
  label,
  value,
  onChange,
  multiline,
  optional,
  mono,
  invalid,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  multiline?: boolean;
  optional?: boolean;
  mono?: boolean;
  invalid?: boolean;
}) {
  const id = useId();
  const props = {
    id,
    value,
    "aria-invalid": invalid || undefined,
    className: mono ? "font-mono text-xs" : undefined,
  };
  return (
    <div className="space-y-1">
      <Label htmlFor={id} className="text-xs">
        {label}
        {optional && <span className="font-normal text-muted-foreground"> (optional)</span>}
      </Label>
      {multiline ? (
        <Textarea {...props} rows={2} onChange={(event) => onChange(event.target.value)} />
      ) : (
        <Input {...props} onChange={(event) => onChange(event.target.value)} />
      )}
    </div>
  );
}

function NumberRow({
  label,
  value,
  min,
  max,
  onChange,
}: {
  label: string;
  value: number | undefined;
  min: number;
  max: number;
  onChange: (value: number | undefined) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-1">
      <Label htmlFor={id} className="text-xs">
        {label}
      </Label>
      <Input
        id={id}
        type="number"
        inputMode="numeric"
        min={min}
        max={max}
        value={value ?? ""}
        onChange={(event) =>
          onChange(event.target.value === "" ? undefined : Number(event.target.value))
        }
        className="w-28"
      />
    </div>
  );
}

function Choice({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-1">
      <Label htmlFor={id} className="text-xs">
        {label}
      </Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map((one) => (
            <SelectItem key={one.value} value={one.value}>
              {one.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

/** An ordered list of short labels: edit in place, reorder, remove, add. */
function OptionList({
  label,
  hint,
  items,
  onChange,
}: {
  label: string;
  hint?: string;
  items: string[];
  onChange: (items: string[]) => void;
}) {
  const set = (at: number, value: string) =>
    onChange(items.map((one, i) => (i === at ? value : one)));
  const move = (from: number, to: number) => {
    const next = [...items];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    onChange(next);
  };
  return (
    <div className="space-y-1.5">
      <p className="text-xs font-medium">
        {label}
        {hint && <span className="font-normal text-muted-foreground"> — {hint}</span>}
      </p>
      <ol className="flex flex-wrap gap-1.5">
        {items.map((item, i) => (
          <li key={i} className="flex items-center rounded-md border bg-background">
            <Input
              aria-label={`${label}, ${i + 1}`}
              value={item}
              onChange={(event) => set(i, event.target.value)}
              className="h-7 w-36 border-0 text-xs shadow-none focus-visible:ring-1"
            />
            <IconButton
              label={`Move ${item || "option"} earlier`}
              size="icon-xs"
              variant="ghost"
              disabled={i === 0}
              onClick={() => move(i, i - 1)}
            >
              <ArrowUp className="-rotate-90" />
            </IconButton>
            <IconButton
              label={`Remove ${item || "option"}`}
              size="icon-xs"
              variant="ghost"
              onClick={() => onChange(items.filter((_, k) => k !== i))}
            >
              <Trash2 />
            </IconButton>
          </li>
        ))}
        <li>
          <Button
            variant="ghost"
            size="sm"
            className="h-7"
            onClick={() => onChange([...items, ""])}
          >
            <Plus data-icon="inline-start" />
            Add
          </Button>
        </li>
      </ol>
    </div>
  );
}

// Reading the parsed YAML, which an admin may have written any way at all.

function str(value: unknown): string {
  return typeof value === "string" ? value : typeof value === "number" ? String(value) : "";
}
function num(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}
function strs(value: unknown, fallback: string[]): string[] {
  return Array.isArray(value) ? value.map((one) => str(one)) : fallback;
}
