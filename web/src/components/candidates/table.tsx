"use client";

import { Columns3, Star, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { IconButton } from "@/components/icon-button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { degreeLabel, type Filters } from "@/lib/filters";
import { useFeaturedOn, useTableRows } from "@/lib/queries";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Candidate, EmploymentView } from "@/lib/api/types";
import { roleLine, type PositionIndex } from "@/lib/present";
import { integrityWarnings } from "./badges";
import { wholeScore } from "./score-bar";

/** Columns a reviewer can add, named as the CSV names them, with how each cell is written. */
const EXTRA: { key: string; label: string; numeric?: boolean; digits?: number }[] = [
  { key: "institution", label: "Institution" },
  { key: "world_rank", label: "Uni rank", numeric: true, digits: 0 },
  { key: "gpa_fraction", label: "GPA", numeric: true, digits: 2 },
  { key: "degree", label: "Degree" },
  { key: "featured", label: "Featured for" },
  { key: "h_index", label: "h-index", numeric: true, digits: 0 },
  { key: "publications", label: "Pubs", numeric: true, digits: 0 },
  { key: "ai_years", label: "AI yrs", numeric: true, digits: 1 },
  { key: "leadership_years", label: "Leading", numeric: true, digits: 1 },
  { key: "skills", label: "Skills" },
  { key: "email", label: "Email" },
  { key: "source", label: "Source" },
];
const COLUMNS_KEY = "cvscan:columns";

function storedColumns(): string[] {
  if (typeof window === "undefined") return [];
  try {
    const stored = JSON.parse(localStorage.getItem(COLUMNS_KEY) ?? "[]");
    return Array.isArray(stored)
      ? stored.filter((key) => EXTRA.some((one) => one.key === key))
      : [];
  } catch {
    // A stored value from somewhere else: start with none.
    return [];
  }
}

/** The added columns, kept in this browser. The table renders only once results arrive, so after hydration. */
function useExtraColumns(): [string[], (keys: string[]) => void] {
  const [keys, setKeys] = useState<string[]>(storedColumns);
  const save = (next: string[]) => {
    setKeys(next);
    localStorage.setItem(COLUMNS_KEY, JSON.stringify(next));
  };
  return [keys, save];
}

function cell(value: unknown, digits?: number, key?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  if (key === "degree" && typeof value === "string") return degreeLabel(value);
  if (typeof value === "number" && digits !== undefined) return value.toFixed(digits);
  return String(value);
}

/**
 * The same results as the cards, one row each, for comparing figures down a column. Sorting
 * stays with the order control above, so the table never disagrees with the list's own order.
 */
export function CandidatesTable({
  items,
  filters,
  hrefOf,
  tags,
  positions,
  employment,
  isSelected,
  onSelect,
  pageSelected,
  onSelectPage,
}: {
  items: Candidate[];
  filters: Filters;
  hrefOf: (id: string) => string;
  tags: Record<string, string[]>;
  positions: PositionIndex;
  employment?: Map<string, EmploymentView>;
  isSelected: (id: string) => boolean;
  onSelect: (id: string, on: boolean) => void;
  pageSelected: boolean | "indeterminate";
  onSelectPage: (on: boolean) => void;
}) {
  const [extra, setExtra] = useExtraColumns();
  const featuredOn = useFeaturedOn();
  // No "Featured for" column to offer where the profiles file turns the label off.
  const offered = featuredOn ? EXTRA : EXTRA.filter((one) => one.key !== "featured");
  const shown = offered.filter((one) => extra.includes(one.key));
  const rows = useTableRows(filters, shown.length > 0);
  return (
    <div className="overflow-x-auto rounded-lg border bg-card">
      <Table className="text-[13px]">
        <TableHeader className="bg-muted/40">
          <TableRow className="hover:bg-transparent">
            <TableHead className="w-9">
              <Checkbox
                checked={pageSelected}
                onCheckedChange={(on) => onSelectPage(on === true)}
                aria-label="Select this page"
              />
            </TableHead>
            <TableHead>Name</TableHead>
            <TableHead>Employer · title</TableHead>
            <TableHead>Fit</TableHead>
            <TableHead className="text-right">Edu</TableHead>
            <TableHead className="text-right">Exp</TableHead>
            <TableHead className="text-right">Net yrs</TableHead>
            <TableHead>Tags</TableHead>
            {shown.map((one) => (
              <TableHead key={one.key} className={one.numeric ? "text-right" : undefined}>
                {one.label}
              </TableHead>
            ))}
            <TableHead className="w-9 text-right">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <IconButton label="Columns" size="icon-xs" data-testid="table-columns">
                    <Columns3 />
                  </IconButton>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-48">
                  <DropdownMenuLabel>More columns</DropdownMenuLabel>
                  {offered.map((one) => (
                    <DropdownMenuCheckboxItem
                      key={one.key}
                      checked={extra.includes(one.key)}
                      onSelect={(event) => event.preventDefault()}
                      onCheckedChange={(on) =>
                        setExtra(on ? [...extra, one.key] : extra.filter((key) => key !== one.key))
                      }
                    >
                      {one.label}
                    </DropdownMenuCheckboxItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((candidate) => {
            const job = employment?.get(candidate.id);
            return (
              <TableRow
                key={candidate.id}
                data-state={isSelected(candidate.id) ? "selected" : undefined}
                data-testid="candidate-row"
              >
                <TableCell>
                  <Checkbox
                    checked={isSelected(candidate.id)}
                    onCheckedChange={(on) => onSelect(candidate.id, on === true)}
                    aria-label={`Select ${candidate.display_name}`}
                  />
                </TableCell>
                <TableCell className="font-medium">
                  <Link href={hrefOf(candidate.id)} scroll={false} className="hover:underline">
                    {candidate.display_name}
                  </Link>
                  {featuredOn && candidate.featured && (
                    <Star
                      className="ml-1.5 inline size-3 fill-amber-400 text-amber-500"
                      aria-label="Featured"
                    />
                  )}
                  {!!integrityWarnings(candidate.integrity_flags ?? []).length && (
                    <TriangleAlert
                      className="ml-1.5 inline size-3 text-red-600"
                      aria-label="Integrity warning"
                      data-testid="integrity-mark"
                    >
                      <title>
                        Integrity warning: this CV looks like it tries to game screening
                      </title>
                    </TriangleAlert>
                  )}
                </TableCell>
                <TableCell className="max-w-64 truncate text-muted-foreground">
                  {roleLine(candidate, job)}
                </TableCell>
                <TableCell className="text-muted-foreground">
                  {(candidate.fits_roles ?? [])
                    .map((role) => positions.get(role)?.label ?? role)
                    .join(", ") || "—"}
                </TableCell>
                <TableCell className="tabular text-right">
                  {wholeScore(candidate.education_score.total)}
                </TableCell>
                <TableCell className="tabular text-right">
                  {wholeScore(candidate.experience_score.total)}
                </TableCell>
                <TableCell className="tabular text-right">
                  {candidate.years_experience.toFixed(1)}
                </TableCell>
                <TableCell className="max-w-48 truncate text-muted-foreground">
                  {(tags[candidate.id] ?? []).join(", ")}
                </TableCell>
                {shown.map((one) => (
                  <TableCell
                    key={one.key}
                    className={
                      one.numeric ? "tabular text-right" : "max-w-56 truncate text-muted-foreground"
                    }
                  >
                    {rows.data
                      ? cell(rows.data.get(candidate.id)?.[one.key], one.digits, one.key)
                      : "…"}
                  </TableCell>
                ))}
                <TableCell />
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}
