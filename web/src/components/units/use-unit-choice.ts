"use client";

import { useState } from "react";
import type { useUnits } from "@/lib/queries";
import type { UnitOption } from "./unit-select";

export type UnitChoice = {
  /** The unit id to send: "" for none (install-wide), null while nothing valid is chosen. */
  unit: string | null;
  /** What the picker shows: the choice while it is still one of the options; null (the
   * placeholder) once it is not, so a gone unit never reads as "no unit". */
  value: string | null;
  choose: (unitId: string) => void;
  /** Whether to show a picker: more than one way to go. */
  pick: boolean;
  /** The only option, when there is exactly one and nothing to choose (scoped staff, one unit). */
  only: UnitOption | null;
  /** Scoped staff with no unit to use here: say so rather than leaving a button disabled. */
  none: boolean;
  /** The earlier choice is no longer an option (archived, its grant taken away): choose again. */
  stale: boolean;
};

type UnitsState = Pick<ReturnType<typeof useUnits>, "on" | "everything" | "ready">;
type Options = { noneAllowed?: boolean; known?: boolean };

/** The choice as things stand: `chosen` is what was picked, perhaps since gone. */
export function resolveUnitChoice(
  units: UnitsState,
  options: UnitOption[],
  chosen: string,
  { noneAllowed = true, known = true }: Options = {},
): Omit<UnitChoice, "choose"> {
  if (!units.ready || !known) {
    return { unit: null, value: null, pick: false, only: null, none: false, stale: false };
  }
  if (!units.on) {
    return { unit: "", value: "", pick: false, only: null, none: false, stale: false };
  }
  const mayLeaveOut = units.everything && noneAllowed;
  const none = !units.everything && options.length === 0;
  if (chosen !== "" && !options.some((one) => one.id === chosen)) {
    // The unit chosen has gone. Nothing is sent until the person chooses again -- not even the
    // one unit left, nor "no unit" -- and the picker stays while there is anything to choose.
    return {
      unit: null,
      value: null,
      pick: options.length > 0 || mayLeaveOut,
      only: null,
      none,
      stale: true,
    };
  }
  const only = !units.everything && options.length === 1 ? options[0] : null;
  return {
    unit: only ? only.id : chosen || (mayLeaveOut ? "" : null),
    value: chosen,
    pick: !only && (units.everything ? options.length > 0 || !noneAllowed : options.length > 1),
    only,
    none,
    stale: false,
  };
}

/**
 * Which unit something goes into, kept honest as the units change underneath an open form.
 *
 * `options` are the units it may go into (often `units.units`; for a case, the units holding the
 * candidate). `noneAllowed`: whether "no unit" is a valid choice for someone who sees every unit.
 * `known`: false while `options` are still loading. Until everything is known, and whenever an
 * earlier choice has gone, `unit` is null so the action waits; a choice that went is never quietly
 * sent as "no unit".
 */
export function useUnitChoice(
  units: UnitsState,
  options: UnitOption[],
  settings: Options = {},
): UnitChoice {
  const [chosen, choose] = useState("");
  return { ...resolveUnitChoice(units, options, chosen, settings), choose };
}
