"use client";

import { CircleSlash, Globe, GraduationCap, Star, Tag } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "cn";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Candidate } from "@/lib/api/types";
import { gateFlags, sourcedNote, type PositionIndex } from "@/lib/present";

const BASE =
  "inline-flex h-5 items-center gap-1 rounded-md px-1.5 text-[11px] font-medium whitespace-nowrap [&_svg]:size-3 [&_svg]:shrink-0";

/** Two accents only: Featured, and the positions a candidate fits. Everything else is neutral. */
const TONES = {
  featured: "bg-amber-50 text-amber-900 ring-1 ring-amber-200/80 ring-inset",
  position: "bg-primary/8 text-primary ring-1 ring-primary/15 ring-inset",
  neutral: "bg-muted text-muted-foreground",
};

function Pill({
  tone,
  why,
  children,
}: {
  tone: keyof typeof TONES;
  why?: string;
  children: ReactNode;
}) {
  const pill = (
    <span className={cn(BASE, TONES[tone])} tabIndex={why ? 0 : undefined}>
      {children}
    </span>
  );
  if (!why) return pill;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{pill}</TooltipTrigger>
      <TooltipContent className="max-w-sm">{why}</TooltipContent>
    </Tooltip>
  );
}

/** "Featured", with what made it so one click away rather than printed on every card. */
function FeaturedBadge({ reasons }: { reasons: string[] }) {
  return (
    <Popover>
      <PopoverTrigger
        className={cn(BASE, TONES.featured, "cursor-pointer outline-none focus-visible:ring-2")}
        aria-label="Featured: why"
      >
        <Star className="fill-current" aria-hidden />
        Featured
      </PopoverTrigger>
      <PopoverContent className="w-72 text-sm" align="start">
        <p className="font-medium">Featured</p>
        <p className="mt-1 text-muted-foreground">
          A rule in the profiles file fired:{" "}
          {reasons.length ? reasons.join(", ") : "a top-tier institution or employer"}. It marks a
          strong signal, not a recommendation.
        </p>
      </PopoverContent>
    </Popover>
  );
}

/**
 * The verdicts cvscan made about this record, beside the name: featured, the positions it fits
 * (or that it fits none), that it was built from a web search, and why an education is zero.
 */
export function CandidateBadges({
  candidate,
  positions,
}: {
  candidate: Candidate;
  positions: PositionIndex;
}) {
  const roles = candidate.fits_roles ?? [];
  return (
    <>
      {candidate.featured && <FeaturedBadge reasons={candidate.featured_for ?? []} />}
      {roles.map((role) => (
        <Pill key={role} tone="position">
          {positions.get(role)?.label ?? role}
        </Pill>
      ))}
      {!roles.length && (
        <Pill
          tone="neutral"
          why="A doctorate closes the engineering ladder, and this one is not in computing or mathematics."
        >
          <CircleSlash aria-hidden />
          No open position
        </Pill>
      )}
      {candidate.from_search && (
        <Pill tone="neutral" why={sourcedNote(candidate)}>
          <Globe aria-hidden />
          No CV · from the web
        </Pill>
      )}
      {gateFlags(candidate).map((flag) => (
        <Pill key={flag.label} tone="neutral" why={flag.why}>
          {flag.label === "academic only" ? (
            <GraduationCap aria-hidden />
          ) : (
            <CircleSlash aria-hidden />
          )}
          {flag.label.charAt(0).toUpperCase() + flag.label.slice(1)}
        </Pill>
      ))}
    </>
  );
}

/** The reviewer's own tags: outlined, so they never read as words lifted off the CV. */
export function TagChips({ tags }: { tags: string[] }) {
  if (!tags.length) return null;
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Tags">
      {tags.map((tag) => (
        <li key={tag} className={cn(BASE, "border border-border bg-card text-foreground/80")}>
          <Tag className="text-muted-foreground" aria-hidden />
          {tag}
        </li>
      ))}
    </ul>
  );
}

/** Words off the CV, quiet and filled, with a count for the rest. */
export function Chips({ values, limit = 10 }: { values: string[]; limit?: number }) {
  if (!values.length) return null;
  const shown = values.slice(0, limit);
  return (
    <ul className="flex flex-wrap gap-1">
      {shown.map((value, index) => (
        <li
          key={`${value}-${index}`}
          className="rounded bg-muted px-1.5 py-px text-xs text-muted-foreground"
        >
          {value}
        </li>
      ))}
      {values.length > limit && (
        <li
          className="px-1 py-px text-xs text-muted-foreground"
          title={values.slice(limit).join(", ")}
        >
          +{values.length - limit}
        </li>
      )}
    </ul>
  );
}
