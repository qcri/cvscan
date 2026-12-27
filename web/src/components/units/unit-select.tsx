"use client";

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";

export type UnitOption = { id: string; name: string };

/** Radix Select keeps no item with an empty value, so "no unit" travels under this key. */
const NONE = "__none__";

/**
 * Which unit something is for: an upload, an invite, a case, a saved position, a template.
 * `none` names the choice of no unit (install-wide), offered only to whoever may make it; without
 * it a unit must be chosen. The value is a unit id, or "" for none.
 */
export function UnitSelect({
  id,
  label,
  units,
  value,
  onChange,
  none,
  disabled,
  className,
}: {
  id?: string;
  label?: string;
  units: UnitOption[];
  /** A unit id, "" for none, or null for nothing chosen (the placeholder shows). */
  value: string | null;
  onChange: (unitId: string) => void;
  none?: string;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <Select
      // Always controlled: "" shows the placeholder (undefined would hand Radix the last value).
      value={value === null ? "" : value === "" ? (none ? NONE : "") : value}
      onValueChange={(next) => onChange(next === NONE ? "" : next)}
      disabled={disabled}
    >
      <SelectTrigger id={id} aria-label={label} className={cn("w-[14rem] max-w-full", className)}>
        <SelectValue placeholder="Choose a unit" />
      </SelectTrigger>
      <SelectContent>
        {none && <SelectItem value={NONE}>{none}</SelectItem>}
        {units.map((unit) => (
          <SelectItem key={unit.id} value={unit.id}>
            {unit.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
