"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { api, unwrap } from "@/lib/api/client";
import type { Facets, FieldView } from "@/lib/api/types";
import {
  DEFAULT_ADVANCED,
  degreeLabel,
  searchQuery,
  type Advanced,
  type Filters,
} from "@/lib/filters";
import { useFeaturedOn, type CandidateQuery } from "@/lib/queries";
import {
  CheckRow,
  Field,
  MatchToggle,
  MultiPick,
  NumberInput,
  optionsOf,
  TextInput,
} from "./controls";

function Section({
  title,
  onReset,
  dirty,
  children,
}: {
  title: string;
  onReset: () => void;
  dirty: boolean;
  children: ReactNode;
}) {
  return (
    <section className="break-inside-avoid space-y-3 pb-6" aria-label={title}>
      <div className="flex h-6 items-center justify-between border-b pb-1">
        <h3 className="text-[13px] font-semibold">{title}</h3>
        {dirty && (
          <Button
            variant="link"
            size="xs"
            className="h-5 px-0 text-xs text-muted-foreground"
            onClick={onReset}
          >
            Reset
          </Button>
        )}
      </div>
      {children}
    </section>
  );
}

/** The keys each section owns, for its own Reset. */
const SECTIONS = {
  shortlist: [
    "tag",
    "tags_match",
    "untagged_only",
    "featured_only",
    "flagged_only",
    "exclude_field",
    "keep_also_ai",
  ],
  scores: ["education_score_min", "experience_score_min"],
  education: [
    "degree",
    "university",
    "country",
    "max_world_rank",
    "include_unranked",
    "gpa_min",
    "gpa_max",
    "doctorate_only",
  ],
  experience: ["years_min", "years_max", "employer", "title", "current_role_only"],
  research: ["publications_min", "h_index_min"],
  contact: ["location", "email", "phone", "link"],
  text: ["headline", "skill", "skills_match", "language", "certification"],
} satisfies Record<string, (keyof Advanced)[]>;

function useDraftCount(draft: Filters, open: boolean) {
  const [settled, setSettled] = useState(draft);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(draft), 250);
    return () => clearTimeout(timer);
  }, [draft]);
  const query = { ...searchQuery(settled), limit: 0, offset: 0 } as CandidateQuery;
  return useQuery({
    queryKey: ["candidates", "count", query],
    enabled: open,
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/candidates", { params: { query }, signal })).total,
  });
}

/**
 * Every filter the list supports, grouped as a reviewer thinks of them, applied together.
 * Full screen on a phone, with the count of what the choices would show on the button.
 */
export function FiltersDialog({
  open,
  onOpenChange,
  filters,
  onApply,
  facets,
  fields,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  filters: Filters;
  onApply: (change: Partial<Filters>) => void;
  facets: Facets | undefined;
  fields: Map<string, FieldView> | undefined;
}) {
  const [draft, setDraft] = useState(filters);
  const [openedWith, setOpenedWith] = useState<Filters | null>(null);
  const featuredOn = useFeaturedOn();
  // Each opening starts from what the list shows now.
  if (open && openedWith !== filters) {
    setOpenedWith(filters);
    setDraft(filters);
  }
  if (!open && openedWith !== null) setOpenedWith(null);
  const count = useDraftCount(draft, open);
  const set = (change: Partial<Filters>) => setDraft((current) => ({ ...current, ...change }));
  const dirty = (keys: (keyof Advanced)[]) =>
    keys.some((key) => JSON.stringify(draft[key]) !== JSON.stringify(DEFAULT_ADVANCED[key]));
  const reset = (keys: (keyof Advanced)[]) =>
    set(Object.fromEntries(keys.map((key) => [key, DEFAULT_ADVANCED[key]])) as Partial<Filters>);
  const fieldOptions = fields
    ? [...fields.values()].map((one) => ({
        value: one.field,
        label: one.label,
        count: (facets?.fields_of_work as [string, number][] | undefined)?.find(
          ([name]) => name === one.field,
        )?.[1],
      }))
    : undefined;
  const total = count.data;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="flex max-h-[min(860px,92dvh)] flex-col gap-0 p-0 max-sm:h-dvh max-sm:max-h-dvh max-sm:max-w-none max-sm:rounded-none sm:max-w-4xl"
        data-testid="filters-dialog"
      >
        <DialogHeader className="border-b px-5 py-4 text-left">
          <DialogTitle>Filters</DialogTitle>
          <DialogDescription>
            Narrow the list. Nothing changes until you press Show.
          </DialogDescription>
        </DialogHeader>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pt-5">
          <div className="gap-8 md:columns-2">
            <Section
              title="Shortlist"
              dirty={dirty(SECTIONS.shortlist) || draft.includeOutOfField}
              onReset={() => (reset(SECTIONS.shortlist), set({ includeOutOfField: false }))}
            >
              <Field label="Tags">
                {(id) => (
                  <MultiPick
                    id={id}
                    options={optionsOf(facets?.tags)}
                    value={draft.tag}
                    onChange={(tag) => set({ tag })}
                    placeholder="Any tag"
                    empty="No tags yet"
                  />
                )}
              </Field>
              {draft.tag.length > 1 && (
                <div className="flex items-center justify-between text-[13px] text-muted-foreground">
                  Carry
                  <MatchToggle
                    label="Any or all of the tags"
                    value={draft.tags_match}
                    onChange={(tags_match) => set({ tags_match })}
                  />
                </div>
              )}
              <CheckRow
                label="Untagged only"
                checked={draft.untagged_only && !draft.tag.length}
                disabled={draft.tag.length > 0}
                onChange={(untagged_only) => set({ untagged_only })}
                help="Candidates nobody has tagged yet: what is left to triage. Off while a tag is chosen."
              />
              {featuredOn && (
                <CheckRow
                  label="Featured only"
                  checked={draft.featured_only}
                  onChange={(featured_only) => set({ featured_only })}
                  help="A degree from a top-ranked institution or a role at a well-known technology employer, as the profiles file defines them."
                />
              )}
              <CheckRow
                label="Integrity warnings only"
                checked={draft.flagged_only}
                onChange={(flagged_only) => set({ flagged_only })}
                help="CVs that look like they try to game automated screening: text hidden from a reader, invisible characters splitting words, or wording addressed to an AI. Only CVs read since the check was added are checked."
              />
              <CheckRow
                label="Include CVs left out by the field rule"
                checked={draft.includeOutOfField}
                onChange={(includeOutOfField) => set({ includeOutOfField })}
                help="By default the list leaves out CVs whose education scores zero: no computing or mathematics degree, or a career spent entirely inside a university."
              />
              <Field
                label="Leave out fields of work"
                help="Candidates judged to work mainly in these fields. CVs not yet judged are kept."
              >
                {(id) => (
                  <MultiPick
                    id={id}
                    options={fieldOptions}
                    value={draft.exclude_field}
                    onChange={(exclude_field) => set({ exclude_field })}
                    placeholder="None"
                  />
                )}
              </Field>
              {draft.exclude_field.length > 0 && (
                <CheckRow
                  label="Also leave out those with real ML work"
                  checked={!draft.keep_also_ai}
                  onChange={(on) => set({ keep_also_ai: !on })}
                  help="Normally someone in a left-out field whose CV still shows machine learning work is kept."
                />
              )}
            </Section>

            <Section
              title="Scores"
              dirty={dirty(SECTIONS.scores)}
              onReset={() => reset(SECTIONS.scores)}
            >
              <div className="grid grid-cols-2 gap-3">
                <Field label="Education at least" help="Out of 100.">
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      max={100}
                      value={draft.education_score_min}
                      onChange={(education_score_min) => set({ education_score_min })}
                    />
                  )}
                </Field>
                <Field label="Experience at least" help="Out of 100.">
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      max={100}
                      value={draft.experience_score_min}
                      onChange={(experience_score_min) => set({ experience_score_min })}
                    />
                  )}
                </Field>
              </div>
            </Section>

            <Section
              title="Education"
              dirty={dirty(SECTIONS.education)}
              onReset={() => reset(SECTIONS.education)}
            >
              <Field label="Highest degree">
                {(id) => (
                  <MultiPick
                    id={id}
                    options={optionsOf(facets?.degree_levels, degreeLabel)}
                    value={draft.degree}
                    onChange={(degree) => set({ degree })}
                    placeholder="Any degree"
                  />
                )}
              </Field>
              <Field label="Institution">
                {(id) => (
                  <MultiPick
                    id={id}
                    options={optionsOf(facets?.institutions)}
                    value={draft.university}
                    onChange={(university) => set({ university })}
                    placeholder="Any institution"
                  />
                )}
              </Field>
              <Field label="Country of study">
                {(id) => (
                  <MultiPick
                    id={id}
                    options={optionsOf(facets?.countries)}
                    value={draft.country}
                    onChange={(country) => set({ country })}
                    placeholder="Any country"
                  />
                )}
              </Field>
              <div className="grid grid-cols-2 gap-3">
                <Field
                  label="University rank"
                  help="The world rank (CWTS Leiden 2026) of the best-ranked university where they took a full degree; short certificates do not count. Rank ≤ 100 keeps the world's top hundred; 1 is the top."
                >
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={1}
                      step={1}
                      prefix="≤"
                      value={draft.max_world_rank}
                      onChange={(max_world_rank) => set({ max_world_rank })}
                    />
                  )}
                </Field>
                <div className="flex items-end pb-1">
                  <CheckRow
                    label="Keep unranked universities"
                    checked={draft.include_unranked}
                    onChange={(include_unranked) => set({ include_unranked })}
                    help="Institutions not in the ranking table. Off keeps ranked ones only."
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <Field
                  label="GPA from"
                  help="As a share of its own scale, so grades on different scales compare: 0.90 is 3.6 of 4.0, or 18 of 20."
                >
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      max={1}
                      step={0.05}
                      placeholder="0.00"
                      value={draft.gpa_min}
                      onChange={(gpa_min) => set({ gpa_min })}
                    />
                  )}
                </Field>
                <Field label="to">
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      max={1}
                      step={0.05}
                      placeholder="1.00"
                      value={draft.gpa_max}
                      onChange={(gpa_max) => set({ gpa_max })}
                    />
                  )}
                </Field>
              </div>
              <CheckRow
                label="Computing doctorate"
                checked={draft.doctorate_only}
                onChange={(doctorate_only) => set({ doctorate_only })}
                help="Only candidates holding a computing-related doctorate: those the research ladder applies to."
              />
            </Section>

            <Section
              title="Experience"
              dirty={dirty(SECTIONS.experience)}
              onReset={() => reset(SECTIONS.experience)}
            >
              <div className="grid grid-cols-2 gap-3">
                <Field
                  label="Net years from"
                  help="Work done while studying counts at 10%; internships at half."
                >
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      step={0.5}
                      value={draft.years_min}
                      onChange={(years_min) => set({ years_min })}
                    />
                  )}
                </Field>
                <Field label="to">
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      step={0.5}
                      value={draft.years_max}
                      onChange={(years_max) => set({ years_max })}
                    />
                  )}
                </Field>
              </div>
              <Field label="Employer contains">
                {(id) => (
                  <TextInput
                    id={id}
                    value={draft.employer}
                    onChange={(employer) => set({ employer })}
                  />
                )}
              </Field>
              <Field label="Job title contains">
                {(id) => (
                  <TextInput id={id} value={draft.title} onChange={(title) => set({ title })} />
                )}
              </Field>
              <CheckRow
                label="Employed now"
                checked={draft.current_role_only}
                onChange={(current_role_only) => set({ current_role_only })}
              />
            </Section>

            <Section
              title="Research"
              dirty={dirty(SECTIONS.research)}
              onReset={() => reset(SECTIONS.research)}
            >
              <div className="grid grid-cols-2 gap-3">
                <Field label="Publications at least">
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      step={1}
                      value={draft.publications_min}
                      onChange={(publications_min) => set({ publications_min })}
                    />
                  )}
                </Field>
                <Field
                  label="h-index at least"
                  help="As the CV states it, or as looked up by ORCID. Asking for one keeps only CVs that have one."
                >
                  {(id) => (
                    <NumberInput
                      id={id}
                      min={0}
                      step={1}
                      value={draft.h_index_min}
                      onChange={(h_index_min) => set({ h_index_min })}
                    />
                  )}
                </Field>
              </div>
            </Section>

            <Section
              title="Location and contact"
              dirty={dirty(SECTIONS.contact)}
              onReset={() => reset(SECTIONS.contact)}
            >
              <div className="grid grid-cols-2 gap-3">
                <Field label="Location contains">
                  {(id) => (
                    <TextInput
                      id={id}
                      value={draft.location}
                      onChange={(location) => set({ location })}
                    />
                  )}
                </Field>
                <Field label="Email contains">
                  {(id) => (
                    <TextInput
                      id={id}
                      value={draft.email}
                      onChange={(email) => set({ email })}
                      placeholder="e.g. a domain"
                    />
                  )}
                </Field>
                <Field label="Phone contains">
                  {(id) => (
                    <TextInput
                      id={id}
                      value={draft.phone}
                      onChange={(phone) => set({ phone })}
                      placeholder="e.g. +974"
                    />
                  )}
                </Field>
                <Field label="A link contains">
                  {(id) => (
                    <TextInput
                      id={id}
                      value={draft.link}
                      onChange={(link) => set({ link })}
                      placeholder="e.g. github"
                    />
                  )}
                </Field>
              </div>
            </Section>

            <Section title="Text" dirty={dirty(SECTIONS.text)} onReset={() => reset(SECTIONS.text)}>
              <Field label="Summary line contains">
                {(id) => (
                  <TextInput
                    id={id}
                    value={draft.headline}
                    onChange={(headline) => set({ headline })}
                  />
                )}
              </Field>
              <Field label="Skills">
                {(id) => (
                  <MultiPick
                    id={id}
                    options={optionsOf(facets?.skills)}
                    value={draft.skill}
                    onChange={(skill) => set({ skill })}
                    placeholder="Any skills"
                  />
                )}
              </Field>
              {draft.skill.length > 1 && (
                <div className="flex items-center justify-between text-[13px] text-muted-foreground">
                  Have
                  <MatchToggle
                    label="Any or all of the skills"
                    value={draft.skills_match}
                    onChange={(skills_match) => set({ skills_match })}
                  />
                </div>
              )}
              <Field label="Languages" help="Every one chosen must be on the CV.">
                {(id) => (
                  <MultiPick
                    id={id}
                    options={optionsOf(facets?.languages)}
                    value={draft.language}
                    onChange={(language) => set({ language })}
                    placeholder="Any languages"
                  />
                )}
              </Field>
              <Field label="Certifications" help="Every one chosen must be on the CV.">
                {(id) => (
                  <MultiPick
                    id={id}
                    options={optionsOf(facets?.certifications)}
                    value={draft.certification}
                    onChange={(certification) => set({ certification })}
                    placeholder="Any certifications"
                  />
                )}
              </Field>
            </Section>
          </div>
        </div>
        <DialogFooter className="mx-0 mb-0 flex-row items-center justify-between border-t bg-card px-5 py-3 sm:justify-between">
          <Button
            variant="ghost"
            onClick={() => setDraft({ ...draft, ...DEFAULT_ADVANCED, includeOutOfField: false })}
          >
            Reset all
          </Button>
          <div className="flex gap-2">
            <Button variant="outline" className="max-sm:hidden" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button
              data-testid="filters-apply"
              onClick={() => {
                const change: Partial<Filters> = { includeOutOfField: draft.includeOutOfField };
                for (const key of Object.keys(DEFAULT_ADVANCED) as (keyof Advanced)[])
                  (change as Record<string, unknown>)[key] = draft[key];
                onApply(change);
                onOpenChange(false);
              }}
            >
              {total === undefined
                ? "Show candidates"
                : `Show ${total.toLocaleString()} candidate${total === 1 ? "" : "s"}`}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
