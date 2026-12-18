"use client";

import { useMutation } from "@tanstack/react-query";
import { Loader2, MessageSquareText, X } from "lucide-react";
import { useState } from "react";
import { DemoNote } from "@/components/demo";
import { useDemo } from "@/lib/queries";
import { IconButton } from "@/components/icon-button";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import type { Capability } from "@/lib/api/types";
import {
  changeFromReading,
  interpretCurrent,
  readingPart,
  readingPreview,
  sameReading,
  type Applied,
  type Filters,
  type Labels,
} from "@/lib/filters";
import type { PositionIndex } from "@/lib/present";

/** Two requests that show the range: positions joined, then a doctorate, a rank and an exclusion. */
const EXAMPLES = [
  "a software or senior software engineer with experience in good companies",
  "AI researchers with a doctorate from a top-100 university, no telecom people",
];

/**
 * "Describe who you are looking for": a sentence read into filters by a model, shown as
 * "Read as…" with each filter it would set as a chip that can be dropped, and applied only when
 * the reviewer says so. The list never changes behind their back.
 */
export function DescribeComposer({
  filters,
  onApply,
  positions,
  labels,
  capability,
  onClose,
}: {
  filters: Filters;
  onApply: (change: Partial<Filters>) => void;
  positions: PositionIndex;
  labels: Labels;
  capability: Capability | undefined;
  onClose: () => void;
}) {
  const [words, setWords] = useState("");
  /** The filters a reading was made against, and what applying it would make of them. */
  const [proposal, setProposal] = useState<{ basis: Filters; filters: Filters } | null>(null);
  const read = useMutation({
    mutationFn: async ({ said, basis }: { said: string; basis: Filters }) =>
      unwrap(
        await api.POST("/interpret", {
          body: { words: said, current: interpretCurrent(basis) as never },
        }),
      ),
    onSuccess: (reading, { basis }) =>
      setProposal({
        basis,
        filters: { ...basis, ...changeFromReading(reading.filters as Record<string, unknown>) },
      }),
  });
  const ask = (said: string) => read.mutate({ said, basis: filters });
  const demo = useDemo();
  const ready = capability?.ready !== false && !demo;
  const preview = proposal
    ? readingPreview(
        filters,
        proposal.filters,
        (role) => positions.get(role)?.label ?? role,
        labels,
      )
    : { adds: [], drops: [] };
  // Judged on what the list would ask, not on how many chips there are: a reading that only
  // clears a filter changes the list too.
  const unchanged = proposal !== null && sameReading(filters, proposal.filters);
  // The filters moved since the reading was made: applying it would undo that, so read again.
  const outdated = proposal !== null && !sameReading(filters, proposal.basis);
  const leaveOut = (chip: Applied) =>
    proposal && setProposal({ ...proposal, filters: { ...proposal.filters, ...chip.remove } });

  return (
    <section
      className="rounded-lg border bg-card p-3 sm:p-4"
      aria-label="Describe who you are looking for"
      data-testid="describe"
    >
      <div className="flex items-start gap-2">
        <MessageSquareText className="mt-2 size-4 shrink-0 text-muted-foreground" aria-hidden />
        <form
          className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-start"
          onSubmit={(event) => {
            event.preventDefault();
            if (words.trim()) ask(words.trim());
          }}
        >
          <Textarea
            value={words}
            onChange={(event) => setWords(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                if (words.trim()) ask(words.trim());
              }
            }}
            placeholder="e.g. a senior engineer with Python, five or more years, not from telecom"
            aria-label="Describe who you are looking for"
            disabled={!ready}
            rows={1}
            className="min-h-9 flex-1 resize-none bg-background py-2 text-sm"
            autoFocus
          />
          <Button
            type="submit"
            variant="outline"
            className="h-9"
            disabled={!ready || !words.trim() || read.isPending}
          >
            {read.isPending && <Loader2 className="animate-spin" data-icon="inline-start" />}
            Read it
          </Button>
        </form>
        <IconButton label="Close" size="icon-sm" className="mt-0.5" onClick={onClose}>
          <X />
        </IconButton>
      </div>

      {ready && !proposal && !read.isPending && (
        <div className="mt-2 flex flex-wrap items-center gap-x-1 gap-y-1 pl-6 text-[13px]">
          <span className="text-muted-foreground">Try</span>
          {EXAMPLES.map((example, index) => (
            <span key={example} className="inline-flex items-center gap-1">
              <button
                type="button"
                className="text-left text-muted-foreground italic underline decoration-dotted underline-offset-4 hover:text-foreground"
                onClick={() => {
                  setWords(example);
                  ask(example);
                }}
              >
                {example}
              </button>
              {index < EXAMPLES.length - 1 && <span className="text-muted-foreground">or</span>}
            </span>
          ))}
        </div>
      )}
      {!ready &&
        (demo ? (
          <DemoNote className="mt-2 pl-6">
            reading a request calls a model, so it is off. Use the position and Filters instead
          </DemoNote>
        ) : (
          <p className="mt-2 pl-6 text-[13px] text-muted-foreground">
            Reading a request needs a model, and this deployment calls none. Use the position and
            Filters instead.
          </p>
        ))}
      {read.isError && (
        <p className="mt-2 pl-6 text-[13px] text-destructive" role="alert">
          {read.error.message}
        </p>
      )}

      {proposal && read.data && (
        <div className="mt-3 space-y-2.5 border-t pt-3 pl-6" data-testid="reading">
          <p className="text-sm">
            <span className="text-muted-foreground">Read as </span>
            {read.data.reading}
          </p>
          {preview.adds.length > 0 && (
            <ChipList label="Filters it would set" chips={preview.adds} onLeaveOut={leaveOut} />
          )}
          {preview.drops.length > 0 && (
            <ChipList
              label="Filters it would clear"
              heading="Clears"
              chips={preview.drops}
              onLeaveOut={leaveOut}
              keep
            />
          )}
          {unchanged && (
            <p className="text-[13px] text-muted-foreground">
              It changes nothing in the filters already set.
            </p>
          )}
          {[...read.data.conflicts, ...read.data.could_not].length > 0 && (
            <ul className="space-y-0.5 text-[13px] text-muted-foreground">
              {read.data.conflicts.map((line) => (
                <li key={line}>Replaces: {line}</li>
              ))}
              {read.data.could_not.map((line) => (
                <li key={line}>Not filtered on — {line}</li>
              ))}
            </ul>
          )}
          {outdated && (
            <p className="text-[13px] text-muted-foreground" role="status">
              The filters changed since this was read. Read it again to apply it to them.
            </p>
          )}
          <div className="flex gap-2 pt-1">
            <Button
              size="sm"
              disabled={unchanged || outdated}
              onClick={() => {
                // Only what a reading may set: the order, page size and view stay as they are now.
                onApply({ ...readingPart(proposal.filters), page: 1 });
                setProposal(null);
                read.reset();
                onClose();
              }}
            >
              Apply
            </Button>
            <Button size="sm" variant="ghost" onClick={() => (setProposal(null), read.reset())}>
              Discard
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}

function ChipList({
  label,
  heading,
  chips,
  onLeaveOut,
  keep = false,
}: {
  label: string;
  heading?: string;
  chips: Applied[];
  onLeaveOut: (chip: Applied) => void;
  /** These are filters it would clear: dismissing one keeps it. */
  keep?: boolean;
}) {
  return (
    <ul className="flex flex-wrap items-center gap-1.5" aria-label={label}>
      {heading && <li className="text-[13px] text-muted-foreground">{heading}</li>}
      {chips.map((chip) => (
        <li
          key={chip.id}
          className={
            keep
              ? "inline-flex h-7 items-center gap-0.5 rounded-md border border-dashed pr-0.5 pl-2 text-xs text-muted-foreground line-through decoration-muted-foreground/50"
              : "inline-flex h-7 items-center gap-0.5 rounded-md border border-primary/25 bg-primary/5 pr-0.5 pl-2 text-xs text-foreground"
          }
        >
          {chip.label}
          <button
            type="button"
            onClick={() => onLeaveOut(chip)}
            aria-label={keep ? `Keep ${chip.label}` : `Leave out ${chip.label}`}
            className="relative rounded p-1 text-muted-foreground no-underline hover:bg-muted hover:text-foreground pointer-coarse:after:absolute pointer-coarse:after:-inset-2"
          >
            <X className="size-3" />
          </button>
        </li>
      ))}
    </ul>
  );
}
