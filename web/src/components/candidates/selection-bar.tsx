"use client";

import { Download, MessagesSquare, MoreHorizontal, Tag, TagsIcon, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useJobs } from "@/components/jobs";
import { useSelection } from "@/components/selection";
import { IconButton } from "@/components/icon-button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { Candidate } from "@/lib/api/types";
import type { Filters } from "@/lib/filters";
import { allMatchingIds, csvHref, useDemo, useMatchingIds, useRetag } from "@/lib/queries";
import { DemoNote } from "@/components/demo";
import { leavingOut, PartlyFailed, reconcile } from "@/lib/bulk";
import { handOver, SCOPE_CEILING, type AskScope } from "@/lib/chat";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { TagCommand, TagPicker } from "./tag-picker";

interface Pending {
  tag: string;
  on: boolean;
  /** "all" for every match of the list, else the selected ids. */
  scope: "all" | string[];
  count: number;
  /** The list "all" means, as it was when the reviewer chose: it is what gets tagged, even if
   * the filters change (by Back, say) while the confirmation is open. */
  filters: Filters;
  /** Left out of "all" one by one, as they were when the reviewer chose. */
  excluded?: string[];
}

const plural = (count: number, one: string) =>
  `${count.toLocaleString()} ${one}${count === 1 ? "" : "s"}`;

/** Start a conversation about a set of candidates: the Conversations page takes it from here. */
function askAbout(router: ReturnType<typeof useRouter>, scope: AskScope) {
  handOver(scope);
  router.push("/conversations?new=1");
}

/** Tagging or untagging many: confirmed when it reaches past the page in view. */
function useBulkTag() {
  const retag = useRetag();
  const { start } = useJobs();
  const [pending, setPending] = useState<Pending | null>(null);

  async function run(job: Pending) {
    const verb = job.on
      ? `Tagging ${plural(job.count, "candidate")} “${job.tag}”`
      : `Removing “${job.tag}” from ${plural(job.count, "candidate")}`;
    await start(verb, async () => {
      const ids =
        job.scope === "all"
          ? leavingOut(await allMatchingIds(job.filters), job.excluded ?? [])
          : job.scope;
      const outcome = await retag(ids, job.tag, job.on);
      const line = `${plural(outcome.done, "candidate")} ${job.on ? "tagged" : "untagged"}`;
      if (outcome.failed.length) throw new PartlyFailed(outcome, line);
      return { summary: `${line}.` };
    });
  }

  const confirm = (
    <AlertDialog open={pending !== null} onOpenChange={(open) => !open && setPending(null)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {pending?.on ? "Tag" : "Untag"} {pending && plural(pending.count, "candidate")}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            {pending?.on ? "Adds" : "Removes"} the tag “{pending?.tag}”{" "}
            {pending?.scope === "all"
              ? pending.excluded?.length
                ? `on every candidate matching the list but the ${plural(pending.excluded.length, "one")} you unticked, not only the page in view.`
                : "on every candidate matching the list, not only the page in view."
              : "on the selected candidates, including some not on this page."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction
            onClick={() => {
              if (pending) void run(pending);
              setPending(null);
            }}
          >
            {pending?.on ? "Tag" : "Untag"} {pending && plural(pending.count, "candidate")}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
  return { ask: setPending, run, confirm };
}

/**
 * The bar that appears once something is selected: how many, widening to every match, and what
 * can be done to them. Sticks to the bottom of the screen so it is there wherever the list is read.
 */
export function SelectionBar({
  filters,
  total,
  pageIds,
  query,
  stale = false,
  version = 0,
}: {
  filters: Filters;
  total: number;
  pageIds: string[];
  query: string;
  /** The list on screen is still the last query's while this one loads. */
  stale?: boolean;
  /** When the list was last fetched: what was left out is reconciled with it each time. */
  version?: number;
}) {
  const router = useRouter();
  const selection = useSelection();
  const bulk = useBulkTag();
  const demo = useDemo();
  const all = selection.allMatching === query;
  const matching = useMatchingIds(filters, all && selection.excluded.size > 0, version);
  // One count for the bar, the confirmation and the chat scope: only those left out who still match.
  const reconciled = all ? reconcile(total, selection.excluded, matching.data) : null;
  const left = reconciled?.leftOut.length ?? 0;
  const counting = reconciled !== null && reconciled.count === null;
  const count = reconciled ? (reconciled.count ?? total) : selection.ids.size;
  if (!count) return bulk.confirm;
  const pageAll = pageIds.length > 0 && pageIds.every((id) => selection.ids.has(id));
  const offPage = [...selection.ids].some((id) => !pageIds.includes(id));

  function tag(tagName: string, on: boolean) {
    const job: Pending = {
      tag: tagName,
      on,
      scope: all ? "all" : [...selection.ids],
      count,
      excluded: reconciled?.leftOut,
      filters,
    };
    if (all || offPage) bulk.ask(job);
    else void bulk.run(job);
  }

  return (
    <>
      <div
        className="sticky bottom-3 z-20 mx-auto flex w-full max-w-3xl flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-popover px-3 py-2 shadow-[0_6px_24px_-8px_rgb(15_30_60/0.25)]"
        role="region"
        aria-label="Selection"
        data-testid="selection-bar"
      >
        <span className="tabular text-sm font-medium">
          {!all
            ? `${count.toLocaleString()} selected`
            : counting
              ? "Counting…"
              : left
                ? `${count.toLocaleString()} of ${total.toLocaleString()} matching`
                : `All ${total.toLocaleString()} matching`}
        </span>
        {!all && !stale && pageAll && total > pageIds.length && (
          <Button
            variant="link"
            size="sm"
            className="h-auto px-0"
            onClick={() => selection.selectAllMatching(query)}
          >
            Select all {total.toLocaleString()} matching
          </Button>
        )}
        <div className="ml-auto flex items-center gap-1">
          {demo ? (
            <DemoNote className="px-1">tagging and asking about a selection are off</DemoNote>
          ) : (
            <>
              <TagPicker
                onPick={(name) => tag(name, true)}
                trigger={
                  <Button variant="ghost" size="sm" disabled={all && (stale || counting)}>
                    <Tag data-icon="inline-start" />
                    Tag
                  </Button>
                }
              />
              <TagPicker
                heading="Remove"
                onPick={(name) => tag(name, false)}
                trigger={
                  <Button variant="ghost" size="sm" disabled={all && (stale || counting)}>
                    <TagsIcon data-icon="inline-start" />
                    Untag
                  </Button>
                }
              />
              <Button
                variant="ghost"
                size="sm"
                disabled={all && (stale || counting)}
                onClick={async () => {
                  const ids = all
                    ? leavingOut(
                        await allMatchingIds(filters, undefined, SCOPE_CEILING + left),
                        reconciled?.leftOut ?? [],
                        SCOPE_CEILING,
                      )
                    : [...selection.ids];
                  askAbout(router, {
                    ids,
                    label: all ? "the list" : "the selected candidates",
                    matched: all ? count : undefined,
                  });
                }}
              >
                <MessagesSquare data-icon="inline-start" />
                Ask about these
              </Button>
            </>
          )}
          <IconButton label="Clear the selection" size="icon-sm" onClick={selection.clear}>
            <X />
          </IconButton>
        </div>
      </div>
      {bulk.confirm}
    </>
  );
}

/** What can be done with the whole list, from a quiet menu beside the count. */
export function ListActions({
  filters,
  total,
  items,
  stale = false,
}: {
  filters: Filters;
  total: number;
  items: Candidate[];
  /** The list on screen is still the last query's: whole-list actions wait for this one. */
  stale?: boolean;
}) {
  const router = useRouter();
  const bulk = useBulkTag();
  const demo = useDemo();
  // The list as it was when "Add all" was chosen, so the count asked about is the list tagged.
  const [picking, setPicking] = useState<{ filters: Filters; total: number } | null>(null);

  function download() {
    // The API writes it, from the same search, so its columns are the ones every interface uses.
    const link = document.createElement("a");
    link.href = csvHref(filters);
    link.download = `cvscan-page-${filters.page}.csv`;
    link.click();
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <IconButton label="List actions" size="icon-sm" data-testid="list-actions">
            <MoreHorizontal />
          </IconButton>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-64">
          <DropdownMenuItem onSelect={download} disabled={stale || !items.length}>
            <Download />
            Download this page as CSV ({items.length})
          </DropdownMenuItem>
          {!demo && <DropdownMenuSeparator />}
          {!demo && (
            <DropdownMenuItem
              onSelect={() => setPicking({ filters, total })}
              disabled={stale || !total}
            >
              <Tag />
              Add all {total.toLocaleString()} to a tag…
            </DropdownMenuItem>
          )}
          {!demo && (
            <DropdownMenuItem
              disabled={stale || !total}
              onSelect={async () =>
                askAbout(router, {
                  ids: await allMatchingIds(filters, undefined, SCOPE_CEILING),
                  label: "the list",
                  matched: total,
                })
              }
            >
              <MessagesSquare />
              Ask about this list
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={picking !== null} onOpenChange={(open) => !open && setPicking(null)}>
        <DialogContent className="gap-3 p-0 sm:max-w-sm">
          <DialogHeader className="px-4 pt-4">
            <DialogTitle>Add all {plural(picking?.total ?? 0, "candidate")} to a tag</DialogTitle>
            <DialogDescription>
              Every candidate matching the list, not only this page.
            </DialogDescription>
          </DialogHeader>
          <div className="border-t">
            <TagCommand
              onPick={(tag) => {
                if (picking)
                  bulk.ask({
                    tag,
                    on: true,
                    scope: "all",
                    count: picking.total,
                    filters: picking.filters,
                  });
                setPicking(null);
              }}
            />
          </div>
        </DialogContent>
      </Dialog>
      {bulk.confirm}
    </>
  );
}
