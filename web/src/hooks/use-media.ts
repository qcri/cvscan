"use client";

import { useSyncExternalStore } from "react";

/** The width at which the app stops being laid out for a phone: Tailwind's `md`. */
export const WIDE = "(min-width: 768px)";

/** Whether a media query matches, kept current. False on the server, where there is no screen. */
export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    () => false,
  );
}
