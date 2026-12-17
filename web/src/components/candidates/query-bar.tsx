"use client";

import { Briefcase, ChevronDown, FilePlus2, LayoutList, Rows3, Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { cn } from "cn";
import { IconButton } from "@/components/icon-button";
import { Button } from "@/components/ui/button";
import {
  Command,
  CommandGroup,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useMedia, WIDE } from "@/hooks/use-media";
import type { PositionView, SavedPositionView } from "@/lib/api/types";
import {
  effectiveSort,
  hasPosition,
  SORT_OPTIONS,
  type Filters,
  type Match,
  type View,
} from "@/lib/filters";
import type { PositionIndex } from "@/lib/present";
import { MatchToggle } from "./controls";

/**
 * Whether a key press is the reader typing into something, where shortcuts must not fire. A
 * dialog or menu takes the keys too, unless it is marked `data-shortcuts` (the candidate panel).
 */
export function typing(event: KeyboardEvent): boolean {
  const target = event.target as HTMLElement | null;
  if (!target) return false;
  return (
    target.isContentEditable ||
    ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) ||
    Boolean(target.closest("[role=dialog]:not([data-shortcuts]), [role=listbox], [role=menu]"))
  );
}

/** The search box, which writes to the URL a moment after typing stops. "/" focuses it. */
export function SearchBox({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const [draft, setDraft] = useState(value);
  const [seen, setSeen] = useState(value);
  const input = useRef<HTMLInputElement>(null);
  const wide = useMedia(WIDE);
  // Follows the URL when it changes from elsewhere: Back, Reset all, a shared link.
  if (value !== seen) {
    setSeen(value);
    setDraft(value);
  }
  useEffect(() => {
    if (draft.trim() === value.trim()) return;
    const timer = setTimeout(() => onChange(draft), 300);
    return () => clearTimeout(timer);
  }, [draft, value, onChange]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || typing(event)) return;
      // Not while a candidate panel covers the list.
      if (document.querySelector("[data-shortcuts]")) return;
      event.preventDefault();
      input.current?.focus();
      input.current?.select();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div className="relative min-w-0 flex-1">
      <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
      <Input
        ref={input}
        type="search"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") onChange(draft);
          if (event.key === "Escape") input.current?.blur();
        }}
        placeholder={wide ? "Search the whole CV" : "Search CVs"}
        aria-label="Search"
        aria-keyshortcuts="/"
        className="h-9 bg-card pr-14 pl-8 [&::-webkit-search-cancel-button]:hidden"
      />
      {draft ? (
        <IconButton
          label="Clear the search"
          size="icon-xs"
          className="absolute top-1/2 right-1.5 -translate-y-1/2 text-muted-foreground"
          onClick={() => {
            setDraft("");
            onChange("");
          }}
        >
          <X />
        </IconButton>
      ) : (
        <kbd className="pointer-events-none absolute top-1/2 right-2 hidden -translate-y-1/2 rounded border bg-muted px-1.5 font-mono text-[11px] text-muted-foreground sm:block">
          /
        </kbd>
      )}
    </div>
  );
}

/** Positions grouped by ladder, in the profiles file's order. */
function byLadder(positions: PositionView[]): [string, PositionView[]][] {
  const groups = new Map<string, PositionView[]>();
  for (const position of positions) {
    groups.set(position.ladder, [...(groups.get(position.ladder) ?? []), position]);
  }
  return [...groups];
}

/**
 * The primary control: which position(s) the list is a shortlist for. One is the common case;
 * several (any or all of them) are there for a post that straddles rungs.
 */
export function PositionPicker({
  positions,
  value,
  match,
  onChange,
  unavailable,
  saved,
  savedValue,
  draftLabel,
  onPickSaved,
  onDraft,
  className,
}: {
  positions: PositionView[] | undefined;
  value: string[];
  match: Match;
  onChange: (value: string[], match?: Match) => void;
  unavailable: boolean;
  /** The positions saved in the database, listed after the file's. */
  saved?: SavedPositionView[];
  /** The saved position the list is for, if one is. */
  savedValue?: string | null;
  /** The label of the unsaved draft the list is ranked with, if it is. */
  draftLabel?: string | null;
  onPickSaved?: (id: string) => void;
  /** Open "draft a position from a job ad". */
  onDraft?: () => void;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const labels = new Map<string, string>(
    (positions ?? []).map((position) => [position.role, position.label]),
  );
  const savedLabel = savedValue
    ? (saved?.find((one) => one.id === savedValue)?.position.label ?? savedValue)
    : null;
  const own = savedLabel ?? (draftLabel ? `Draft: ${draftLabel}` : null);
  const said = own
    ? own
    : value.length === 0
      ? "Any position"
      : value.length === 1
        ? (labels.get(value[0]) ?? value[0])
        : `${labels.get(value[0]) ?? value[0]} ${match === "all" ? "and" : "or"} ${value.length - 1} more`;
  const toggle = (role: string) =>
    onChange(value.includes(role) ? value.filter((one) => one !== role) : [...value, role]);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          className={cn(
            "h-9 justify-between gap-2 bg-card font-normal",
            (value.length > 0 || own) && "border-primary/30 text-foreground",
            className,
          )}
          aria-label={`Shortlist for: ${said}`}
          disabled={!positions}
          data-testid="position-picker"
        >
          <span className="flex min-w-0 items-center gap-2">
            <Briefcase className="text-muted-foreground" />
            <span className="text-muted-foreground max-sm:hidden">Shortlist for</span>
            <span className={cn("truncate", value.length || own ? "font-medium" : "")}>
              {positions ? said : unavailable ? "Positions unavailable" : "Loading…"}
            </span>
          </span>
          <ChevronDown className="text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 p-0" align="start">
        <Command>
          <CommandList className="max-h-96">
            <CommandGroup>
              <CommandItem
                value="any position"
                onSelect={() => onChange([])}
                data-checked={!value.length && !own}
              >
                Any position
              </CommandItem>
            </CommandGroup>
            {byLadder(positions ?? []).map(([ladder, rungs]) => (
              <CommandGroup key={ladder} heading={ladder}>
                {rungs.map((position) => (
                  <CommandItem
                    key={position.role}
                    value={position.label}
                    onSelect={() => toggle(position.role)}
                    data-checked={value.includes(position.role)}
                  >
                    {position.label}
                  </CommandItem>
                ))}
              </CommandGroup>
            ))}
            {saved && saved.length > 0 && (
              <CommandGroup heading="Saved positions">
                {saved.map((one) => (
                  <CommandItem
                    key={one.id}
                    value={`saved ${one.position.label}`}
                    onSelect={() => {
                      onPickSaved?.(one.id);
                      setOpen(false);
                    }}
                    data-checked={savedValue === one.id}
                  >
                    {one.position.label}
                  </CommandItem>
                ))}
              </CommandGroup>
            )}
            {onDraft && (
              <>
                <CommandSeparator />
                <CommandGroup>
                  <CommandItem
                    value="draft a position from a job ad"
                    onSelect={() => {
                      onDraft();
                      setOpen(false);
                    }}
                    data-testid="draft-open-picker"
                  >
                    <FilePlus2 className="text-muted-foreground" />
                    Draft a position from a job ad…
                  </CommandItem>
                </CommandGroup>
              </>
            )}
            {value.length > 1 && (
              <>
                <CommandSeparator />
                <div className="flex items-center justify-between gap-2 px-3 py-2 text-xs text-muted-foreground">
                  Fit
                  <MatchToggle
                    label="Fit any or all of the positions"
                    value={match}
                    onChange={(next) => onChange(value, next)}
                  />
                </div>
              </>
            )}
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
}

/**
 * The order. A position decides its own, so then this says so -- with the rule a click away --
 * instead of showing a dropdown that cannot be used.
 */
export function OrderControl({
  filters,
  positions,
  onSort,
  own,
  className,
}: {
  filters: Filters;
  positions: PositionIndex;
  onSort: (sort: Filters["sort"]) => void;
  /** With a saved position or a draft: its name, its rule as the API put it, and how to edit it. */
  own?: OwnControl;
  className?: string;
}) {
  if (own && hasPosition(filters) && !filters.position.length) {
    return <OwnOrder own={own} className={className} />;
  }
  if (filters.position.length) {
    const chosen = filters.position
      .map((role) => positions.get(role))
      .filter(Boolean) as PositionView[];
    return (
      <Popover>
        <PopoverTrigger asChild>
          <Button
            variant="ghost"
            className={cn("h-9 gap-1 px-2 font-normal text-muted-foreground", className)}
            data-testid="position-order"
          >
            Ordered by the position&apos;s rule
            <ChevronDown />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-96 max-w-[90vw] space-y-3 text-sm" align="end">
          {chosen.map((position, index) => (
            <div key={position.role}>
              <p className="font-medium">
                {position.label}
                {index === 0 && chosen.length > 1 && (
                  <span className="font-normal text-muted-foreground"> · sets the order</span>
                )}
              </p>
              <p
                className="mt-0.5 leading-relaxed text-muted-foreground"
                data-testid="position-rule"
              >
                {position.rule}
              </p>
            </div>
          ))}
          <p className="border-t pt-2 text-xs text-muted-foreground">
            {chosen[0]?.featured_first && "Featured candidates come first. "}The rules are in the
            profiles file.
          </p>
        </PopoverContent>
      </Popover>
    );
  }
  return (
    <Select
      value={effectiveSort(filters).sort}
      onValueChange={(sort) => onSort(sort as Filters["sort"])}
    >
      <SelectTrigger className={cn("h-9! bg-card", className)} aria-label="Order">
        <SelectValue />
      </SelectTrigger>
      <SelectContent position="popper" align="end">
        {SORT_OPTIONS.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export function ViewToggle({ value, onChange }: { value: View; onChange: (view: View) => void }) {
  return (
    <ToggleGroup
      type="single"
      variant="outline"
      value={value}
      onValueChange={(next) => next && onChange(next as View)}
      aria-label="View"
      className="hidden bg-card md:flex"
    >
      {(
        [
          ["cards", "Cards", <LayoutList key="cards" />],
          ["table", "Table", <Rows3 key="table" />],
        ] as const
      ).map(([view, label, icon]) => (
        <Tooltip key={view}>
          <TooltipTrigger asChild>
            <ToggleGroupItem value={view} aria-label={label} className="h-9 w-9">
              {icon}
            </ToggleGroupItem>
          </TooltipTrigger>
          <TooltipContent>{label}</TooltipContent>
        </Tooltip>
      ))}
    </ToggleGroup>
  );
}

/** A saved position or a draft, as the order control shows it. */
export interface OwnControl {
  label: string;
  /** Its rule as the API put it. */
  rule: string | null | undefined;
  saved: boolean;
  /** Whether its shortlist reads featured candidates first: its own setting, and the label on here. */
  featuredFirst: boolean;
  onEdit: () => void;
}

/** The order control while a saved position or a draft decides the list: its rule, and a way to edit it. */
function OwnOrder({ own, className }: { own: OwnControl; className?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          className={cn("h-9 gap-1 px-2 font-normal text-muted-foreground", className)}
          data-testid="position-order"
        >
          Ordered by the position&apos;s rule
          <ChevronDown />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-96 max-w-[90vw] space-y-3 text-sm" align="end">
        <div>
          <p className="font-medium">
            {own.label}
            <span className="font-normal text-muted-foreground">
              {own.saved ? " · saved position" : " · draft, not saved"}
            </span>
          </p>
          <p className="mt-0.5 leading-relaxed text-muted-foreground" data-testid="position-rule">
            {own.rule ?? "…"}
          </p>
        </div>
        <div className="flex items-center justify-between gap-2 border-t pt-2">
          <p className="text-xs text-muted-foreground">
            {own.featuredFirst && "Featured candidates come first."}
          </p>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              // Closed first: the editor opens where the popover was.
              setOpen(false);
              own.onEdit();
            }}
            data-testid="position-edit"
          >
            {own.saved ? "Edit or delete" : "Edit or save"}
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
