"use client";

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

/**
 * Which candidates are selected, kept above the pages so it survives opening a candidate and
 * coming back. Two kinds: candidates picked one by one (or a page at a time), and "every one
 * matching", which is tied to the query it was made on and lapses the moment that changes. In
 * the second, unticking someone leaves them out (`excluded`) rather than shrinking the choice to
 * the page in view.
 */
interface Selection {
  ids: ReadonlySet<string>;
  /** The list query "every one matching" was chosen on, or null. */
  allMatching: string | null;
  /** Left out of "every one matching", one by one. */
  excluded: ReadonlySet<string>;
  toggle: (id: string, on?: boolean) => void;
  setMany: (ids: string[], on: boolean) => void;
  /** Choose "every one matching" on this query, or (null) leave it. */
  selectAllMatching: (query: string | null) => void;
  /** While every one matching is chosen: leave these out (or put them back). */
  exclude: (ids: string[], out: boolean) => void;
  clear: () => void;
}

const SelectionContext = createContext<Selection | null>(null);

export function SelectionProvider({ children }: { children: ReactNode }) {
  const [ids, setIds] = useState<ReadonlySet<string>>(new Set());
  const [allMatching, setAllMatching] = useState<string | null>(null);
  const [excluded, setExcluded] = useState<ReadonlySet<string>>(new Set());

  const leaveAll = useCallback(() => {
    setAllMatching(null);
    setExcluded(new Set());
  }, []);
  const toggle = useCallback(
    (id: string, on?: boolean) => {
      leaveAll();
      setIds((current) => {
        const next = new Set(current);
        if (on ?? !next.has(id)) next.add(id);
        else next.delete(id);
        return next;
      });
    },
    [leaveAll],
  );
  const setMany = useCallback(
    (many: string[], on: boolean) => {
      leaveAll();
      setIds((current) => {
        const next = new Set(current);
        for (const id of many) {
          if (on) next.add(id);
          else next.delete(id);
        }
        return next;
      });
    },
    [leaveAll],
  );
  const selectAllMatching = useCallback((query: string | null) => {
    setAllMatching(query);
    setExcluded(new Set());
  }, []);
  const exclude = useCallback((many: string[], out: boolean) => {
    setExcluded((current) => {
      const next = new Set(current);
      for (const id of many) {
        if (out) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }, []);
  const clear = useCallback(() => {
    leaveAll();
    setIds(new Set());
  }, [leaveAll]);

  const value = useMemo(
    () => ({ ids, allMatching, excluded, toggle, setMany, selectAllMatching, exclude, clear }),
    [ids, allMatching, excluded, toggle, setMany, selectAllMatching, exclude, clear],
  );
  return <SelectionContext.Provider value={value}>{children}</SelectionContext.Provider>;
}

export function useSelection(): Selection {
  const selection = useContext(SelectionContext);
  if (!selection) throw new Error("useSelection outside SelectionProvider");
  return selection;
}
