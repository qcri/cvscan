"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText, Loader2, Quote as QuoteIcon, Trash2, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { IconButton } from "@/components/icon-button";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import type { LeftOut, Capability, PositionDraft, Quote, SavedPositionView } from "@/lib/api/types";
import {
  changedSince,
  DOCTORATE_OPTIONS,
  editable,
  MEASURES,
  POSITION_ORDERS,
  positionParam,
  problemWith,
  quoteFor,
  samePosition,
  standingEvidence,
  toPosition,
  type Doctorate,
  type Editable,
} from "@/lib/own-position";
import { useDemo, useFeaturedOn, useUnits } from "@/lib/queries";
import { UnitSelect } from "@/components/units/unit-select";
import { useUnitChoice } from "@/components/units/use-unit-choice";
import { DemoNote } from "@/components/demo";
import { CheckRow, Field, NumberInput, TextInput } from "./controls";

/** The longest advert the API takes, in characters. */
const MOST_OF_AN_ADVERT = 20_000;

/** What the editor is working on: a new draft from an advert, or a position already saved. */
export type EditorSubject =
  | { kind: "new" }
  | { kind: "saved"; saved: SavedPositionView }
  | { kind: "draft"; draft: Editable; context?: DraftContext };

/** What came with a draft besides the position: kept while the reviewer edits it. */
export interface DraftContext {
  evidence: Quote[];
  /** The position as drafted (or as saved), which each quote was evidence for. */
  original: Editable;
  notApplied: string[];
  notAppliedMore: number;
  /** Rules read but not applied -- unquoted, unconfirmed, or unchecked -- with why. */
  leftOut: LeftOut[];
  /** False when the rules could not be checked, so none was applied. */
  verified: boolean;
  /** Skill names the advert writes, offered as filters when the corpus has them. */
  skills: string[];
  problems: string[];
  advert: string;
}

/**
 * "Draft a position from a job ad": an advert read into a position by a model, shown as fields that
 * can be edited, each with the advert's own words beside it. Nothing changes the list until the
 * reviewer ranks with it or saves it. Also the editor for a position already saved.
 */
export function PositionEditor({
  subject,
  capability,
  rankingWith,
  onRank,
  onSaved,
  onDeleted,
  onClose,
  knownSkills = [],
  filteredSkills = [],
  onAddSkill,
}: {
  subject: EditorSubject;
  capability: Capability | undefined;
  /** The `custom_position` the list is ranked with now, to say when this draft is it. */
  rankingWith: string | null;
  onRank: (position: Editable, context: DraftContext | undefined) => void;
  onSaved: (saved: SavedPositionView) => void;
  onDeleted: (id: string) => void;
  onClose: () => void;
  /** Skill names the corpus has (from /facets), and how to add one to the list's filters. */
  knownSkills?: string[];
  filteredSkills?: string[];
  onAddSkill?: (skill: string) => void;
}) {
  const client = useQueryClient();
  const saved = subject.kind === "saved" ? subject.saved : null;
  const [advert, setAdvert] = useState(
    subject.kind === "draft" ? (subject.context?.advert ?? "") : "",
  );
  const [context, setContext] = useState<DraftContext | undefined>(
    subject.kind === "draft"
      ? subject.context
      : saved
        ? {
            evidence: saved.evidence ?? [],
            original: editable(saved.position),
            notApplied: [],
            notAppliedMore: 0,
            leftOut: [],
            verified: true,
            skills: [],
            problems: [],
            advert: saved.job_description ?? "",
          }
        : undefined,
  );
  const [edit, setEdit] = useState<Editable | null>(
    subject.kind === "draft" ? subject.draft : saved ? editable(saved.position) : null,
  );
  const [confirmDelete, setConfirmDelete] = useState(false);
  // The demo keeps what reads -- a saved position's rules, ranking with an edit -- and drops
  // drafting, saving and deleting, whether or not the capabilities have answered yet.
  const demo = useDemo();
  const ready = capability?.ready !== false && !demo;
  const featuredOn = useFeaturedOn();

  const drafting = useMutation({
    mutationFn: async (text: string) =>
      unwrap(await api.POST("/positions/draft", { body: { job_description: text } })),
    onSuccess: (draft: PositionDraft, text) => {
      setEdit(editable(draft.position));
      setContext({
        evidence: draft.evidence,
        original: editable(draft.position),
        notApplied: draft.not_applied,
        notAppliedMore: draft.not_applied_more ?? 0,
        leftOut: draft.left_out ?? [],
        verified: draft.verified ?? true,
        skills: draft.skills ?? [],
        problems: draft.problems,
        advert: text,
      });
    },
  });
  const units = useUnits();
  // A new position's unit, with units on: scoped staff with one unit save into it; install-wide
  // staff may save it for every unit. An edit keeps the unit it has, so sends none.
  const unitChoice = useUnitChoice(units, units.units);
  const needsUnit = !saved && unitChoice.unit === null;
  const saving = useMutation({
    mutationFn: async (position: Editable) => {
      const body = {
        position: toPosition(position),
        // Only the quotes for parts left as drafted: the rest no longer say what the position does.
        evidence: context ? standingEvidence(context.evidence, context.original, position) : null,
        job_description: context?.advert || null,
        ...(saved ? {} : { unit_id: unitChoice.unit || null }),
      };
      return saved
        ? unwrap(
            await api.PUT("/saved-positions/{position_id}", {
              params: { path: { position_id: saved.id } },
              body,
            }),
          )
        : unwrap(await api.POST("/saved-positions", { body }));
    },
    onSuccess: (view) => {
      client.invalidateQueries({ queryKey: ["saved-positions"] });
      client.invalidateQueries({ queryKey: ["candidates"] });
      client.invalidateQueries({ queryKey: ["chat-groups"] });
      toast.success(
        saved ? `Saved changes to ${view.position.label}` : `Saved ${view.position.label}`,
      );
    },
  });
  const deleting = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.DELETE("/saved-positions/{position_id}", {
          params: { path: { position_id: id } },
        }),
      ),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["saved-positions"] });
      client.invalidateQueries({ queryKey: ["chat-groups"] });
      toast.success("Position deleted");
    },
  });

  const draftIt = () => advert.trim() && drafting.mutate(advert.trim());
  const problem = edit ? problemWith(edit) : null;
  const ranking = edit !== null && rankingWith === positionParam(edit);
  const unchanged = saved !== null && edit !== null && samePosition(edit, editable(saved.position));
  const title = saved
    ? `${demo ? "" : "Edit "}${saved.position.label}`
    : "Draft a position from a job ad";

  return (
    <section
      className="rounded-lg border bg-card p-3 sm:p-4"
      aria-label={title}
      data-testid="position-editor"
    >
      <div className="flex items-start gap-2">
        <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-medium">{title}</h2>
          {!saved && (
            <p className="text-[13px] text-muted-foreground">
              Paste the advert. A model drafts the position, quoting the advert for every rule; you
              check it, then rank with it or save it.
            </p>
          )}
        </div>
        <IconButton label="Close" size="icon-sm" onClick={onClose}>
          <X />
        </IconButton>
      </div>

      {!saved && (
        <form
          className="mt-3 space-y-2 pl-6"
          onSubmit={(event) => {
            event.preventDefault();
            draftIt();
          }}
        >
          <Textarea
            value={advert}
            onChange={(event) => setAdvert(event.target.value)}
            placeholder="Paste the job description here"
            aria-label="Job description"
            maxLength={MOST_OF_AN_ADVERT}
            disabled={!ready}
            rows={edit ? 3 : 7}
            className="bg-background text-sm"
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="submit"
              variant={edit ? "outline" : "default"}
              size="sm"
              disabled={!ready || !advert.trim() || drafting.isPending}
            >
              {drafting.isPending && <Loader2 className="animate-spin" data-icon="inline-start" />}
              {edit ? "Draft again" : "Draft the position"}
            </Button>
            {!ready &&
              (demo ? (
                <DemoNote>drafting calls a model, so it is off</DemoNote>
              ) : (
                <span className="text-[13px] text-muted-foreground">
                  Drafting needs a model, and this deployment calls none. Positions can still be
                  saved from the command line.
                </span>
              ))}
          </div>
          {drafting.isError && (
            <p className="text-[13px] text-destructive" role="alert">
              {drafting.error.message}
            </p>
          )}
        </form>
      )}

      {edit && (
        <div className="mt-3 space-y-3 border-t pt-3 pl-6" data-testid="position-fields">
          {!saved && (
            <p className="text-[13px]">
              <span className="mr-1.5 rounded bg-amber-500/15 px-1.5 py-0.5 text-xs font-medium text-amber-800 dark:text-amber-300">
                Draft
              </span>
              <span className="text-muted-foreground">
                Check each rule against the advert&apos;s words before you rely on it.
              </span>
            </p>
          )}
          {context && !context.verified && (
            <div
              className="rounded-md border border-amber-500/30 bg-amber-500/5 p-2.5 text-[13px]"
              role="status"
              data-testid="draft-unverified"
            >
              <p className="font-medium">The rules could not be checked, so none is applied.</p>
              <p className="mt-0.5 text-muted-foreground">
                Each rule the model read is shown under its field with the advert&apos;s words. Set
                the ones the advert requires by hand.
              </p>
            </div>
          )}
          {context && context.problems.length > 0 && (
            <div
              className="rounded-md border border-amber-500/30 bg-amber-500/5 p-2.5 text-[13px]"
              role="status"
              data-testid="draft-problems"
            >
              <p className="font-medium">Some of what the model read could not be used:</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
                {context.problems.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name" className="sm:col-span-2">
              {(id) => (
                <>
                  <TextInput
                    id={id}
                    value={edit.label}
                    onChange={(label) => setEdit({ ...edit, label })}
                  />
                  <Said
                    quote={quoteFor(context?.evidence ?? [], "label")}
                    changed={Boolean(context && changedSince(context.original, edit, "label"))}
                  />
                </>
              )}
            </Field>
            <Field
              label="Doctorate"
              help="Required means a finished doctorate in computing or mathematics, as on the science ladder."
            >
              {(id) => (
                <>
                  <Select
                    value={edit.doctorate}
                    onValueChange={(doctorate) =>
                      setEdit({ ...edit, doctorate: doctorate as Doctorate })
                    }
                  >
                    <SelectTrigger id={id} className="h-9! w-full bg-card">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent position="popper">
                      {DOCTORATE_OPTIONS.map((option) => (
                        <SelectItem key={option.value} value={option.value}>
                          {option.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Said
                    quote={quoteFor(context?.evidence ?? [], "doctorate")}
                    set={edit.doctorate !== "any"}
                    changed={Boolean(context && changedSince(context.original, edit, "doctorate"))}
                    drafted={Boolean(context?.advert)}
                  />
                  <LeftOutNotes leftOut={context?.leftOut} field="doctorate" />
                </>
              )}
            </Field>
            <Field label="Ranked by">
              {(id) => (
                <Select
                  value={edit.sort}
                  onValueChange={(sort) => setEdit({ ...edit, sort: sort as Editable["sort"] })}
                >
                  <SelectTrigger id={id} className="h-9! w-full bg-card">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent position="popper">
                    {POSITION_ORDERS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </Field>
            {featuredOn && (
              <CheckRow
                label="Featured candidates first"
                checked={edit.featured_first}
                onChange={(featured_first) => setEdit({ ...edit, featured_first })}
                help="Off ranks this position's list by the order above alone."
              />
            )}
            {MEASURES.map((measure) => (
              <Field
                key={measure.key}
                label={`${measure.label}: more than`}
                help={`${measure.help} Strictly more than: exactly the number stays out.`}
              >
                {(id) => (
                  <>
                    <NumberInput
                      id={id}
                      value={edit.more_than[measure.key]}
                      min={0}
                      step={0.5}
                      placeholder="No minimum"
                      onChange={(value) =>
                        setEdit({ ...edit, more_than: { ...edit.more_than, [measure.key]: value } })
                      }
                    />
                    <Said
                      quote={quoteFor(context?.evidence ?? [], measure.key)}
                      set={edit.more_than[measure.key] !== null}
                      changed={Boolean(
                        context && changedSince(context.original, edit, measure.key),
                      )}
                      drafted={Boolean(context?.advert)}
                    />
                    <LeftOutNotes leftOut={context?.leftOut} field={measure.key} />
                  </>
                )}
              </Field>
            ))}
          </div>

          {context && context.notApplied.length > 0 && (
            <div className="text-[13px]" data-testid="not-applied">
              <p className="text-muted-foreground">
                In the advert, but not something a position can hold, so not applied. Search or
                Filters can narrow by these:
              </p>
              <ul className="mt-1 flex flex-wrap gap-1.5">
                {context.notApplied.map((line) => (
                  <li key={line} className="rounded-md border border-dashed px-2 py-0.5 text-xs">
                    {line}
                  </li>
                ))}
                {context.notAppliedMore > 0 && (
                  <li className="px-1 py-0.5 text-xs text-muted-foreground">
                    and {context.notAppliedMore} more
                  </li>
                )}
              </ul>
            </div>
          )}
          {context && onAddSkill && (
            <SkillFilters
              named={context.skills}
              known={knownSkills}
              filtered={filteredSkills}
              onAdd={onAddSkill}
            />
          )}

          {problem && (
            <p className="text-[13px] text-destructive" role="alert">
              {problem}
            </p>
          )}
          {saving.isError && (
            <p className="text-[13px] text-destructive" role="alert">
              {saving.error.message}
            </p>
          )}
          {ranking && !saved && (
            <p className="text-[13px] text-muted-foreground" role="status">
              The list below is ranked with this draft. Save it to keep it.
            </p>
          )}
          {!saved && !demo && unitChoice.pick && (
            <div className="flex flex-wrap items-center gap-2 text-[13px]">
              <span className="text-muted-foreground">Save it for</span>
              <UnitSelect
                label="The unit the position is for"
                units={units.units}
                value={unitChoice.value}
                onChange={unitChoice.choose}
                none={units.everything ? "Every unit" : undefined}
                className="h-8"
              />
              {unitChoice.stale && (
                <span className="text-muted-foreground" role="status">
                  That unit is no longer available: choose another.
                </span>
              )}
            </div>
          )}
          {!saved && !demo && unitChoice.none && (
            <p className="text-[13px] text-muted-foreground">
              You have no unit to save positions into yet. Ask an admin to grant you one.
            </p>
          )}
          <div className="flex flex-wrap gap-2 pt-1">
            {!saved && (
              <Button
                size="sm"
                variant={ranking ? "outline" : "default"}
                disabled={Boolean(problem) || ranking}
                onClick={() => onRank(edit, context)}
              >
                Rank with it
              </Button>
            )}
            {!demo && (
              <Button
                size="sm"
                variant={saved ? "default" : "outline"}
                disabled={Boolean(problem) || saving.isPending || unchanged || needsUnit}
                // Per call, so a reply arriving after this editor closed (or another opened) moves nothing.
                onClick={() => saving.mutate(edit, { onSuccess: onSaved })}
              >
                {saving.isPending && <Loader2 className="animate-spin" data-icon="inline-start" />}
                {saved ? "Save changes" : "Save as a position"}
              </Button>
            )}
            {saved && !demo && (
              <Button
                size="sm"
                variant="ghost"
                className="text-destructive hover:text-destructive"
                onClick={() => setConfirmDelete(true)}
              >
                <Trash2 data-icon="inline-start" />
                Delete
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={onClose}>
              {demo ? "Close" : saved ? "Cancel" : "Discard"}
            </Button>
            {demo && (
              <DemoNote className="basis-full">saving and deleting positions are off</DemoNote>
            )}
          </div>
        </div>
      )}

      {saved && (
        <AlertDialog open={confirmDelete} onOpenChange={setConfirmDelete}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Delete {saved.position.label}?</AlertDialogTitle>
              <AlertDialogDescription>
                The position&apos;s rules are forgotten. No candidate changes, and the profiles
                file&apos;s positions are untouched.
              </AlertDialogDescription>
            </AlertDialogHeader>
            {deleting.isError && (
              <p className="text-[13px] text-destructive" role="alert">
                {deleting.error.message}
              </p>
            )}
            <AlertDialogFooter>
              <AlertDialogCancel>Keep it</AlertDialogCancel>
              <AlertDialogAction
                onClick={(event) => {
                  event.preventDefault();
                  deleting.mutate(saved.id, { onSuccess: () => onDeleted(saved.id) });
                }}
              >
                Delete
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </section>
  );
}

/** The advert's words for one field, saying whether they still stand behind what the box says. */
function Said({
  quote,
  set = true,
  changed = false,
  drafted = false,
}: {
  quote: string | undefined;
  set?: boolean;
  changed?: boolean;
  drafted?: boolean;
}) {
  if (quote) {
    const lead = !set
      ? "Not applied. The advert says: "
      : changed
        ? "Changed by you. The advert says: "
        : "From the advert: ";
    return (
      <p className="mt-1 flex gap-1 text-xs text-muted-foreground" data-testid="quote">
        <QuoteIcon className="mt-0.5 size-3 shrink-0" aria-hidden />
        <span>
          <span className={set && !changed ? "sr-only" : "italic"}>{lead}</span>
          {quote}
        </span>
      </p>
    );
  }
  if (set && drafted)
    return (
      <p className="mt-1 text-xs text-muted-foreground italic">Set by you, not from the advert.</p>
    );
  return null;
}

/** A rule read from the advert but not applied, under the field it would have set. */
function LeftOutNotes({ leftOut, field }: { leftOut: LeftOut[] | undefined; field: string }) {
  const mine = (leftOut ?? []).filter((one) => one.field === field);
  if (!mine.length) return null;
  return (
    <>
      {mine.map((one) => (
        <p
          key={`${one.rule}|${one.reason}`}
          className="mt-1 flex gap-1 text-xs text-muted-foreground"
          data-testid="left-out"
        >
          <QuoteIcon className="mt-0.5 size-3 shrink-0" aria-hidden />
          <span>
            <span className="italic">Not applied ({one.rule}): </span>
            {one.reason}
            {one.quote && (
              <>
                <span className="italic">. The advert says: </span>
                {one.quote}
              </>
            )}
          </span>
        </p>
      ))}
    </>
  );
}

/**
 * The skills the advert names that the corpus has, each one click from the list's skill filter.
 * Matched by name only, as the Filters panel offers them; a skill no CV lists is not offered.
 */
function SkillFilters({
  named,
  known,
  filtered,
  onAdd,
}: {
  named: string[];
  known: string[];
  filtered: string[];
  onAdd: (skill: string) => void;
}) {
  const byKey = new Map(known.map((skill) => [skill.toLowerCase(), skill]));
  const offered = [
    ...new Set(named.map((one) => byKey.get(one.toLowerCase())).filter(Boolean)),
  ] as string[];
  if (!offered.length) return null;
  const on = new Set(filtered.map((one) => one.toLowerCase()));
  return (
    <div className="text-[13px]" data-testid="skill-filters">
      <p className="text-muted-foreground">Add a skill the advert names as a filter:</p>
      <ul className="mt-1 flex flex-wrap gap-1.5">
        {offered.map((skill) => (
          <li key={skill}>
            <Button
              size="sm"
              variant="outline"
              className="h-6 px-2 text-xs"
              disabled={on.has(skill.toLowerCase())}
              onClick={() => onAdd(skill)}
            >
              {on.has(skill.toLowerCase()) ? `${skill} (filtering)` : `+ ${skill}`}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}
