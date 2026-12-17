"use client";

import {
  CircleSlash,
  FileSearch,
  Globe,
  GraduationCap,
  Star,
  Tag,
  TriangleAlert,
} from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "cn";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Candidate, IntegrityFlag } from "@/lib/api/types";
import { gateFlags, sourcedNote, type PositionIndex } from "@/lib/present";
import { useFeaturedOn } from "@/lib/queries";

const BASE =
  "inline-flex h-5 items-center gap-1 rounded-md px-1.5 text-[11px] font-medium whitespace-nowrap [&_svg]:size-3 [&_svg]:shrink-0";

/**
 * Two accents for verdicts: Featured, and the positions a candidate fits. Everything else is
 * neutral -- except the one warning, which has to read as one at a glance.
 */
const TONES = {
  featured: "bg-amber-50 text-amber-900 ring-1 ring-amber-200/80 ring-inset",
  warning: "bg-red-50 text-red-800 ring-1 ring-red-200 ring-inset",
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

/** How each check is named to a reviewer. */
const FOUND_BY: Record<IntegrityFlag["found_by"], string> = {
  layout: "page layout",
  characters: "characters",
  phrases: "phrase match",
  model: "extraction model",
};

/**
 * The flags that warn of an attempt to game the screening. A `not_checked` flag is not one: it is a
 * neutral note that part of the PDF was too large to check for hidden text and was read as it stands.
 */
export function integrityWarnings(flags: IntegrityFlag[]): IntegrityFlag[] {
  return flags.filter((flag) => flag.kind !== "not_checked");
}

/** The note that part of the PDF was not checked for hidden text, if there is one. */
export function notCheckedNote(flags: IntegrityFlag[]): IntegrityFlag | undefined {
  return flags.find((flag) => flag.kind === "not_checked");
}

/** What was found, one entry per flag, with the text it concerned. Shared by the badge and the view. */
export function IntegrityList({ flags }: { flags: IntegrityFlag[] }) {
  return (
    <ul className="space-y-2">
      {flags.map((flag, index) => (
        <li key={index} className="text-sm">
          <p>
            {flag.detail}{" "}
            <span className="text-xs text-muted-foreground">({FOUND_BY[flag.found_by]})</span>
          </p>
          {flag.excerpt && (
            <blockquote className="mt-1 border-l-2 border-red-200 pl-2 text-xs break-words text-muted-foreground">
              {flag.excerpt}
            </blockquote>
          )}
        </li>
      ))}
    </ul>
  );
}

/** What a reviewer is told above the list of flags: what it means, and what it does not change. */
export function integritySummary(flags: IntegrityFlag[]): string {
  const hidden = flags.some((flag) => flag.kind === "hidden_text");
  return (
    (hidden ? "Hidden text was left out of what the model read. " : "") +
    "These are warnings for you to weigh; none of them changes a score."
  );
}

/**
 * The headline of an account of a CV's integrity flags. Wording matched by phrase alone is not an
 * accusation: a security engineer's CV quotes "ignore all previous instructions" honestly.
 */
export function integrityHeadline(flags: IntegrityFlag[]): string {
  return flags.every((flag) => flag.found_by === "phrases")
    ? "This CV contains wording often aimed at AI screeners"
    : "This CV looks like it tries to manipulate automated screening";
}

/** A small red warning that the CV tried to game the screening, with what it did one click away. */
export function IntegrityBadge({ flags: all }: { flags: IntegrityFlag[] }) {
  const flags = integrityWarnings(all);
  if (!flags.length) return null;
  return (
    <Popover>
      <PopoverTrigger
        className={cn(BASE, TONES.warning, "cursor-pointer outline-none focus-visible:ring-2")}
        aria-label="Integrity warning: what was found"
        data-testid="integrity-badge"
      >
        <TriangleAlert aria-hidden />
        Integrity warning
      </PopoverTrigger>
      <PopoverContent className="w-96 max-w-[calc(100vw-2rem)]" align="start" collisionPadding={12}>
        <p className="text-sm font-medium">{integrityHeadline(flags)}</p>
        <p className="mt-1 mb-3 text-sm text-muted-foreground">{integritySummary(flags)}</p>
        <IntegrityList flags={flags} />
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
  const featuredOn = useFeaturedOn();
  const unchecked = notCheckedNote(candidate.integrity_flags ?? []);
  return (
    <>
      <IntegrityBadge flags={candidate.integrity_flags ?? []} />
      {unchecked && (
        <Pill tone="neutral" why={unchecked.detail}>
          <FileSearch aria-hidden />
          Not checked for hidden text
        </Pill>
      )}
      {featuredOn && candidate.featured && <FeaturedBadge reasons={candidate.featured_for ?? []} />}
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
