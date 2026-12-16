"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import type { MouseEvent, ReactNode } from "react";
import { cn } from "cn";
import { Checkbox } from "@/components/ui/checkbox";
import type { Candidate, EmploymentView } from "@/lib/api/types";
import { candidateFacts, type PositionIndex } from "@/lib/present";
import { CandidateBadges, Chips, TagChips } from "./badges";
import { FactsLine } from "./facts";
import { ScoreFigure } from "./score-bar";

/** Clicks on these inside a card do their own thing rather than opening the candidate. */
const OWN_CLICK = "a, button, input, label, [role=checkbox], [data-radix-popper-content-wrapper]";

/**
 * One candidate in the list. The name is the link (one stop per card for keyboard and screen
 * readers); a click anywhere else on the card that is not a control opens it too.
 */
export function CandidateCard({
  candidate,
  href,
  tags,
  positions,
  employment,
  selected,
  onSelect,
  note,
}: {
  candidate: Candidate;
  href: string;
  tags: string[];
  positions: PositionIndex;
  employment?: EmploymentView;
  selected: boolean;
  onSelect: (on: boolean) => void;
  /** A line above the excerpt, e.g. why a look-alike is like the candidate. */
  note?: ReactNode;
}) {
  const router = useRouter();
  const cv = candidate.cv;
  const prose = cv.analysis || cv.headline;

  function open(event: MouseEvent) {
    if ((event.target as HTMLElement).closest(OWN_CLICK)) return;
    if (window.getSelection()?.toString()) return; // selecting text is not a click
    router.push(href, { scroll: false });
  }

  return (
    <article
      onClick={open}
      className={cn(
        "group relative flex cursor-pointer gap-3 rounded-lg border bg-card px-3 py-3 transition-[border-color,box-shadow] hover:border-foreground/20 sm:px-4",
        selected && "border-primary/40 bg-primary/[0.03]",
      )}
      data-testid="candidate-card"
    >
      <div className="pt-0.5">
        <Checkbox
          checked={selected}
          onCheckedChange={(on) => onSelect(on === true)}
          aria-label={`Select ${candidate.display_name}`}
          className="relative pointer-coarse:after:absolute pointer-coarse:after:-inset-3"
        />
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-col gap-2 md:flex-row md:gap-6">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <h3 className="text-[15px] leading-6 font-semibold text-foreground">
                <Link
                  href={href}
                  scroll={false}
                  className="rounded-sm outline-none hover:underline hover:decoration-foreground/30 hover:underline-offset-4 focus-visible:ring-3 focus-visible:ring-ring/50"
                >
                  {candidate.display_name}
                </Link>
              </h3>
              <CandidateBadges candidate={candidate} positions={positions} />
            </div>
            <FactsLine facts={candidateFacts(candidate, positions, employment)} />
          </div>
          <div className="flex shrink-0 gap-4 md:pt-0.5">
            <ScoreFigure label="Edu" name="Education" value={candidate.education_score.total} />
            <ScoreFigure label="Exp" name="Experience" value={candidate.experience_score.total} />
          </div>
        </div>
        {note && <div className="mt-1.5 text-[13px] text-muted-foreground">{note}</div>}
        {prose && (
          <p
            className={cn(
              "mt-1.5 line-clamp-2 max-w-[100ch] text-[13px] leading-relaxed",
              cv.analysis ? "text-foreground/80" : "text-muted-foreground",
            )}
          >
            {prose}
          </p>
        )}
        {((cv.skills?.length ?? 0) > 0 || tags.length > 0) && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
            <Chips values={cv.skills ?? []} limit={4} />
            <TagChips tags={tags} />
          </div>
        )}
      </div>
    </article>
  );
}
