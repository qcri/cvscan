"use client";

import { ChevronsUpDown, Info, X } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { cn } from "cn";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Match } from "@/lib/filters";

/** A small "about this" mark whose tooltip opens on focus as well as hover. */
export function Help({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={`About ${label}`}
          className="relative rounded text-muted-foreground/80 outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50 pointer-coarse:after:absolute pointer-coarse:after:-inset-3"
        >
          <Info className="size-3.5" />
        </button>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{children}</TooltipContent>
    </Tooltip>
  );
}

export function CheckRow({
  label,
  checked,
  onChange,
  help,
  disabled,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  help?: ReactNode;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div className="flex min-h-7 items-center gap-2 pointer-coarse:min-h-11">
      <Checkbox
        id={id}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(value) => onChange(value === true)}
      />
      <Label htmlFor={id} className="text-sm font-normal">
        {label}
      </Label>
      {help && <Help label={label}>{help}</Help>}
    </div>
  );
}

/** One labelled control in the filters dialog. */
export function Field({
  label,
  help,
  children,
  className,
}: {
  label: string;
  help?: ReactNode;
  children: (id: string) => ReactNode;
  className?: string;
}) {
  const id = useId();
  return (
    <div className={cn("space-y-1.5", className)}>
      <div className="flex items-center gap-1.5">
        <Label htmlFor={id} className="text-[13px] font-normal text-muted-foreground">
          {label}
        </Label>
        {help && <Help label={label}>{help}</Help>}
      </div>
      {children(id)}
    </div>
  );
}

/** A number input that holds null for "no bound", and ignores what does not parse. */
export function NumberInput({
  id,
  value,
  onChange,
  min,
  max,
  step,
  placeholder,
  prefix,
}: {
  id?: string;
  value: number | null;
  onChange: (value: number | null) => void;
  min?: number;
  max?: number;
  step?: number;
  placeholder?: string;
  prefix?: string;
}) {
  return (
    <div className="relative">
      {prefix && (
        <span className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-sm text-muted-foreground">
          {prefix}
        </span>
      )}
      <Input
        id={id}
        type="number"
        inputMode="decimal"
        min={min}
        max={max}
        step={step}
        placeholder={placeholder ?? "Any"}
        value={value ?? ""}
        onChange={(event) => {
          const raw = event.target.value;
          if (raw === "") return onChange(null);
          const parsed = Number(raw);
          if (Number.isFinite(parsed)) onChange(parsed);
        }}
        className={cn("tabular h-9 bg-card", prefix && "pl-8")}
      />
    </div>
  );
}

export function TextInput({
  id,
  value,
  onChange,
  placeholder,
}: {
  id?: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
}) {
  return (
    <Input
      id={id}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      placeholder={placeholder}
      className="h-9 bg-card"
    />
  );
}

export function MatchToggle({
  value,
  onChange,
  label,
}: {
  value: Match;
  onChange: (value: Match) => void;
  label: string;
}) {
  return (
    <ToggleGroup
      type="single"
      size="sm"
      variant="outline"
      value={value}
      onValueChange={(next) => next && onChange(next as Match)}
      aria-label={label}
    >
      <ToggleGroupItem value="any" className="h-7 px-2.5 text-xs">
        Any
      </ToggleGroupItem>
      <ToggleGroupItem value="all" className="h-7 px-2.5 text-xs">
        All
      </ToggleGroupItem>
    </ToggleGroup>
  );
}

export interface Option {
  value: string;
  label: string;
  count?: number;
  group?: string;
}

/**
 * Several values from a known vocabulary: a searchable list in a popover, with the chosen ones
 * below as removable chips. Only values the store holds are offered, so nothing typed can quietly
 * filter on a name nobody has.
 */
export function MultiPick({
  id,
  options,
  value,
  onChange,
  placeholder,
  empty = "Nothing to choose from yet.",
}: {
  id?: string;
  options: Option[] | undefined;
  value: string[];
  onChange: (value: string[]) => void;
  placeholder: string;
  empty?: string;
}) {
  const [open, setOpen] = useState(false);
  const toggle = (one: string) =>
    onChange(value.includes(one) ? value.filter((item) => item !== one) : [...value, one]);
  const labelOf = (one: string) => options?.find((option) => option.value === one)?.label ?? one;
  const groups = new Map<string, Option[]>();
  for (const option of options ?? []) {
    const group = option.group ?? "";
    groups.set(group, [...(groups.get(group) ?? []), option]);
  }
  return (
    <div className="space-y-1.5">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            id={id}
            variant="outline"
            className="h-9 w-full justify-between bg-card font-normal"
            disabled={!options?.length}
          >
            <span className={cn("truncate", !value.length && "text-muted-foreground")}>
              {!options?.length && !value.length
                ? empty
                : value.length
                  ? `${value.length} chosen`
                  : placeholder}
            </span>
            <ChevronsUpDown className="text-muted-foreground" />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-(--radix-popover-trigger-width) min-w-64 p-0" align="start">
          <Command>
            {(options?.length ?? 0) > 7 && <CommandInput placeholder="Find…" />}
            <CommandList>
              <CommandEmpty>Nothing by that name.</CommandEmpty>
              {[...groups].map(([group, items]) => (
                <CommandGroup key={group} heading={group || undefined}>
                  {items.map((option) => (
                    <CommandItem
                      key={option.value}
                      value={`${option.label} ${option.value}`}
                      onSelect={() => toggle(option.value)}
                      data-checked={value.includes(option.value)}
                    >
                      <span className="flex-1 truncate">{option.label}</span>
                      {option.count !== undefined && (
                        <span className="tabular text-xs text-muted-foreground">
                          {option.count}
                        </span>
                      )}
                    </CommandItem>
                  ))}
                </CommandGroup>
              ))}
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
      {value.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {value.map((one) => (
            <li
              key={one}
              className="inline-flex h-6 items-center gap-0.5 rounded-md border bg-card pr-0.5 pl-2 text-xs"
            >
              {labelOf(one)}
              <button
                type="button"
                onClick={() => toggle(one)}
                aria-label={`Remove ${labelOf(one)}`}
                className="relative rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground pointer-coarse:after:absolute pointer-coarse:after:-inset-2.5"
              >
                <X className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Facet pairs as options. */
export function optionsOf(
  pairs: unknown,
  label: (value: string) => string = (v) => v,
): Option[] | undefined {
  if (!Array.isArray(pairs)) return undefined;
  return (pairs as [string, number][]).map(([value, count]) => ({
    value,
    label: label(value),
    count,
  }));
}
