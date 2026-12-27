"use client";

// "Not independent": what cvscan showed an evaluator, before they submitted, that their stage
// withholds. Shown to everyone on the stage, beside the evaluator's name and on their evaluation,
// so a reader weighs the evaluation knowing what it may have been anchored on.
import { TriangleAlert } from "lucide-react";
import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { components } from "@/lib/api/schema";
import { moment } from "./words";

export type IndependenceNote = components["schemas"]["IndependenceNote"];

function NoteList({ notes }: { notes: IndependenceNote[] }) {
  return (
    <ul className="space-y-1.5">
      {notes.map((one, index) => (
        <li key={index} className="text-sm leading-snug">
          {one.text}
          <span className="text-muted-foreground">
            {" "}
            · {moment(one.at)}
            {one.before_case ? ", before this case opened" : ""}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** A badge that opens the reasons. Nothing when the evaluation is independent. */
export function NotIndependent({ notes, who }: { notes: IndependenceNote[]; who: string }) {
  if (notes.length === 0) return null;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" className="rounded-md focus-visible:ring-2 focus-visible:ring-ring">
          <Badge
            variant="outline"
            className="gap-1 border-amber-400 font-normal text-amber-900 dark:text-amber-200"
          >
            <TriangleAlert className="size-3" aria-hidden />
            Not independent
          </Badge>
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-80 space-y-2" align="start">
        <p className="text-sm font-medium">Before submitting here, {who}:</p>
        <NoteList notes={notes} />
        <p className="text-xs text-muted-foreground">
          This stage would have withheld these. The evaluation still counts; read it knowing what it
          may rest on. cvscan knows only what it showed, from when it began keeping track.
        </p>
      </PopoverContent>
    </Popover>
  );
}

/** For whoever assigns: what assigning this person would mean, before they do it. */
export function IndependenceWarning({ notes, who }: { notes: IndependenceNote[]; who: string }) {
  if (notes.length === 0) return null;
  return (
    <div
      role="status"
      className="space-y-1.5 rounded-md border border-amber-300 bg-amber-50 p-3 text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100"
    >
      <p className="flex items-center gap-1.5 text-sm font-medium">
        <TriangleAlert className="size-4" aria-hidden />
        {who}&apos;s evaluation here would be marked not independent
      </p>
      <NoteList notes={notes} />
      <p className="text-xs opacity-80">
        You can still assign them. Everyone on the stage will see this note beside their evaluation.
      </p>
    </div>
  );
}

type Overlap = components["schemas"]["Overlap"];

/** In the assign form: the person's parts in other open cases about the same candidate. */
export function OtherCasesNote({ overlap, who }: { overlap: Overlap; who: string }) {
  const { cases, unseen } = overlap;
  const count = cases.length + unseen;
  if (count === 0) return null;
  return (
    <div role="status" className="space-y-1.5 rounded-md border bg-muted/40 p-3 text-sm">
      <p className="font-medium">
        {who} already has a part in{" "}
        {count === 1 ? "another open case" : `${count} other open cases`} about this candidate
      </p>
      {cases.length > 0 && (
        <ul className="space-y-0.5 text-xs">
          {cases.map((one) => (
            <li key={one.id}>
              <Link href={`/cases/${one.id}`} className="font-medium hover:underline">
                {one.title}
              </Link>
              <span className="text-muted-foreground"> · {one.parts.join(", ")}</span>
            </li>
          ))}
        </ul>
      )}
      {unseen > 0 && (
        <p className="text-xs">
          {cases.length > 0 ? `And ${unseen} more` : unseen === 1 ? "It is" : "They are"} outside
          the cases you can read.
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        Whatever they read here that a stage there withholds marks their evaluation there not
        independent, and evaluating blind there hides the candidate from them in the CV database.
      </p>
    </div>
  );
}
