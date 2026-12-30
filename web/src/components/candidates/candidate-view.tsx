"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  BriefcaseBusiness,
  ChevronDown,
  ChevronUp,
  Maximize2,
  MoreHorizontal,
  Plus,
  RotateCw,
  Trash2,
  Users,
  X,
  MessagesSquare,
  Lock,
  LockOpen,
  UserX,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { cn } from "cn";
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
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { candidateHref, listHref, useFilters } from "@/hooks/use-filters";
import { HiddenHere, hiddenFrom } from "@/components/hiring/hidden-here";
import { type ApiError, api, unwrap } from "@/lib/api/client";
import type { Candidate } from "@/lib/api/types";
import { candidateFacts, indexPositions } from "@/lib/present";
import {
  useCandidate,
  useCandidates,
  useCandidateTags,
  useEmployment,
  usePositions,
  useDemo,
  useRetag,
  useSession,
} from "@/lib/queries";
import { StartCaseDialog } from "@/components/hiring/cases-page";
import { ProcessTab } from "@/components/hiring/process-tab";
import { UnitsLine } from "@/components/units/units-line";
import { EraseDialog } from "@/components/erasure/erase-dialog";
import { HeldBadge, HoldDialog, useHoldsOn } from "@/components/erasure/hold-dialog";
import { CandidateBadges } from "./badges";
import { ContactLine, Documents, Overview, Scores } from "./detail-tabs";
import { FactsLine } from "./facts";
import { Investigate } from "./investigate";
import { handOver } from "@/lib/chat";
import { typing } from "./query-bar";
import { ScoreFigure } from "./score-bar";
import { TagPicker } from "./tag-picker";

export type Mode = "panel" | "page";

/**
 * Where this candidate sits in the list it was opened from, and who is either side -- across a
 * page boundary too, so stepping through a shortlist does not stop at the end of a page.
 */
function useNeighbours(id: string) {
  const { filters } = useFilters();
  const here = useCandidates(filters);
  const items = here.data?.items ?? [];
  const index = items.findIndex((one) => one.id === id);
  const total = here.data?.total ?? 0;
  const pages = Math.ceil(total / filters.pageSize);
  const before = useCandidates(
    { ...filters, page: filters.page - 1 },
    index === 0 && filters.page > 1,
  );
  const after = useCandidates(
    { ...filters, page: filters.page + 1 },
    index >= 0 && index === items.length - 1 && filters.page < pages,
  );
  if (index < 0) return null;
  const prev =
    index > 0
      ? { id: items[index - 1].id, page: filters.page }
      : before.data?.items.length
        ? { id: before.data.items[before.data.items.length - 1].id, page: filters.page - 1 }
        : null;
  const next =
    index < items.length - 1
      ? { id: items[index + 1].id, page: filters.page }
      : after.data?.items.length
        ? { id: after.data.items[0].id, page: filters.page + 1 }
        : null;
  return { position: (filters.page - 1) * filters.pageSize + index + 1, total, prev, next };
}

function TagsLine({ candidate }: { candidate: Candidate }) {
  const tags = useCandidateTags(candidate.id);
  const retag = useRetag();
  const demo = useDemo();
  const change = async (tag: string, on: boolean) => {
    const outcome = await retag([candidate.id], tag, on);
    if (outcome.failed.length)
      toast.error("The tag could not be changed", { description: outcome.failed[0].message });
  };
  return (
    <ul className="flex flex-wrap items-center gap-1.5" aria-label="Tags">
      {(tags.data ?? []).map((tag) => (
        <li
          key={tag}
          className="inline-flex h-6 items-center gap-0.5 rounded-md border bg-card pr-0.5 pl-2 text-xs"
        >
          {tag}
          {!demo && (
            <button
              type="button"
              onClick={() => change(tag, false)}
              aria-label={`Remove the tag ${tag}`}
              className="relative rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground pointer-coarse:after:absolute pointer-coarse:after:-inset-2.5"
            >
              <X className="size-3" />
            </button>
          )}
        </li>
      ))}
      {!demo && (
        <li>
          <TagPicker
            onPick={(tag) => change(tag, true)}
            trigger={
              <Button variant="ghost" size="xs" className="h-6 text-xs text-muted-foreground">
                <Plus data-icon="inline-start" />
                Tag
              </Button>
            }
          />
        </li>
      )}
    </ul>
  );
}

function DeleteDialog({
  candidate,
  open,
  onOpenChange,
  onDeleted,
}: {
  candidate: Candidate;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDeleted: () => void;
}) {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete {candidate.display_name}?</AlertDialogTitle>
          <AlertDialogDescription>
            Removes the record from cvscan with its tags, research, virtual interviews, scores and
            cvscan&rsquo;s copy of the PDF. Hiring cases keep their own record. The original file in
            your CV folder is not touched, so importing it again brings the record back, without the
            tags and research. This cannot be undone here.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            disabled={busy}
            onClick={async (event) => {
              event.preventDefault();
              setBusy(true);
              try {
                unwrap(
                  await api.DELETE("/candidates/{candidate_id}", {
                    params: { path: { candidate_id: candidate.id } },
                  }),
                );
                toast.success(`Deleted ${candidate.display_name}`, {
                  description: "The original file in your CV folder is still there.",
                });
                await client.invalidateQueries({ queryKey: ["candidates"] });
                await client.invalidateQueries({ queryKey: ["facets"] });
                onOpenChange(false);
                onDeleted();
              } catch (error) {
                toast.error("Could not delete", { description: (error as Error).message });
              } finally {
                setBusy(false);
              }
            }}
          >
            Delete {candidate.display_name}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** A tab of the candidate's tab row: never squeezed, and its underline inside the row. */
const tab_ = "flex-none group-data-horizontal/tabs:after:bottom-[-4px]";

function ViewSkeleton() {
  return (
    <div className="space-y-4 p-6">
      <Skeleton className="h-6 w-56" />
      <Skeleton className="h-3 w-96 max-w-full" />
      <Skeleton className="h-3 w-72 max-w-full" />
      <Skeleton className="mt-6 h-40 w-full" />
    </div>
  );
}

/**
 * A candidate, read in full: the same view as a panel over the list and as a page of its own.
 * The panel steps through the list (buttons, j / k) and can open the full page; the page leads
 * back to the list it came from.
 */
export function CandidateView({
  id,
  mode,
  onClose,
}: {
  id: string;
  mode: Mode;
  onClose?: () => void;
}) {
  const router = useRouter();
  const { query } = useFilters();
  const candidate = useCandidate(id);
  const positions = usePositions();
  const positionIndex = useMemo(() => indexPositions(positions.data), [positions.data]);
  const employment = useEmployment([id]);
  const neighbours = useNeighbours(id);
  const [tab, setTab] = useState("overview");
  const [shownFor, setShownFor] = useState(id);
  const [deleting, setDeleting] = useState(false);
  const [erasing, setErasing] = useState(false);
  const [erased, setErased] = useState(false);
  const [holding, setHolding] = useState<"place" | "release" | null>(null);
  const [starting, setStarting] = useState(false);
  // Hiring cases need accounts: a case's coordinator is a person. Staff and admins open them.
  const role = useSession().data?.user?.role;
  const hires = role === "admin" || role === "staff";
  const admin = role === "admin";
  const holds = useHoldsOn({ candidate: id }, admin);
  const held = Boolean(holds.data?.length);
  // The demo has nothing for this menu: a new conversation and a delete are both changes.
  const demo = useDemo();
  const askAbout = () => {
    if (!candidate.data) return;
    handOver({ ids: [id], label: candidate.data.display_name });
    router.push("/conversations?new=1");
  };
  if (shownFor !== id) {
    // Each candidate opens on the tab the reviewer was reading, except Documents and Investigate,
    // which load work of their own.
    setShownFor(id);
    if (tab === "documents" || tab === "investigate") setTab("overview");
  }

  const step = (to: { id: string; page: number } | null) => {
    if (!to) return;
    const params = new URLSearchParams(query);
    if (to.page > 1) params.set("page", String(to.page));
    else params.delete("page");
    // Replace, so Back still leaves the panel rather than walking back through every step. In the
    // panel only the address changes: a router navigation from one candidate's route to another
    // is not intercepted, so it would draw the full page under a panel still showing the first.
    if (mode === "panel") window.history.replaceState(null, "", candidateHref(to.id, params));
    else router.replace(candidateHref(to.id, params), { scroll: false });
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (typing(event) || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.key === "j") step(neighbours?.next ?? null);
      if (event.key === "k") step(neighbours?.prev ?? null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const back = listHref(query);
  const close = onClose ?? (() => router.push(back));

  const toolbar = (
    <div className="flex items-center gap-1">
      {mode === "page" ? (
        <Button variant="ghost" size="sm" asChild className="-ml-2 text-muted-foreground">
          <Link href={back}>
            <ArrowLeft data-icon="inline-start" />
            Candidates
          </Link>
        </Button>
      ) : (
        <IconButton label="Close" size="icon-sm" onClick={close} data-testid="panel-close">
          <X />
        </IconButton>
      )}
      {neighbours && (
        <div className="ml-1 flex items-center gap-0.5" data-testid="neighbours">
          <IconButton
            label="Previous candidate (k)"
            size="icon-sm"
            disabled={!neighbours.prev}
            onClick={() => step(neighbours.prev)}
          >
            <ChevronUp />
          </IconButton>
          <IconButton
            label="Next candidate (j)"
            size="icon-sm"
            disabled={!neighbours.next}
            onClick={() => step(neighbours.next)}
          >
            <ChevronDown />
          </IconButton>
          <span className="tabular px-1 text-xs text-muted-foreground">
            {neighbours.position} of {neighbours.total}
          </span>
        </div>
      )}
      <div className="ml-auto flex items-center gap-0.5">
        {candidate.data && (
          <Button variant="ghost" size="sm" asChild className="text-muted-foreground">
            <Link href={`/?similar=${encodeURIComponent(id)}`} data-testid="find-similar">
              <Users data-icon="inline-start" />
              <span className="max-sm:sr-only">Find similar</span>
            </Link>
          </Button>
        )}
        {mode === "panel" && (
          <IconButton label="Open as a full page" size="icon-sm" className="max-md:hidden" asChild>
            <a href={candidateHref(id, query)} data-testid="open-full-page">
              <Maximize2 />
            </a>
          </IconButton>
        )}
        {candidate.data && !demo && (
          // On the toolbar rather than in the menu, so it is found. Under a hold it stays in place,
          // dimmed, and its tooltip says why: a disabled button would show no tooltip at all.
          <IconButton
            label={held ? "Under a legal hold, so it cannot be deleted" : "Delete this CV"}
            size="icon-sm"
            aria-disabled={held || undefined}
            className={cn(
              "text-muted-foreground hover:bg-destructive/10 hover:text-destructive",
              held &&
                "cursor-not-allowed opacity-50 hover:bg-transparent hover:text-muted-foreground",
            )}
            onClick={() => {
              if (!held) setDeleting(true);
            }}
            data-testid="delete-cv"
          >
            <Trash2 />
          </IconButton>
        )}
        {candidate.data && !demo && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton label="More actions" size="icon-sm">
                <MoreHorizontal />
              </IconButton>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-56">
              <DropdownMenuItem onSelect={askAbout}>
                <MessagesSquare />
                Ask about this candidate
              </DropdownMenuItem>
              {hires && (
                <DropdownMenuItem onSelect={() => setStarting(true)}>
                  <BriefcaseBusiness />
                  Start a hiring case…
                </DropdownMenuItem>
              )}
              {admin && (
                <DropdownMenuItem onSelect={() => setHolding("place")}>
                  <Lock />
                  Place a legal hold…
                </DropdownMenuItem>
              )}
              {admin && held && (
                <DropdownMenuItem onSelect={() => setHolding("release")}>
                  <LockOpen />
                  Release a legal hold…
                </DropdownMenuItem>
              )}
              {admin && <DropdownMenuSeparator />}
              {admin && (
                <DropdownMenuItem
                  variant="destructive"
                  disabled={held}
                  onSelect={() => setErasing(true)}
                  data-testid="erase-menu"
                >
                  <UserX />
                  Erase on request…
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    </div>
  );

  // At the same place in every branch below (`framed`), so the erasure's result survives the page
  // underneath it changing: once the record is erased, nothing of it is shown again.
  const eraseDialog = admin ? (
    <EraseDialog
      open={erasing}
      onOpenChange={(open) => {
        setErasing(open);
        // The record is gone: the dialog stays open on its result, and closing it leaves.
        if (!open && erased) router.replace(back);
      }}
      initial={{ candidates: [id], cases: [] }}
      onErased={() => setErased(true)}
    />
  ) : null;
  const framed = (page: ReactNode) => (
    <>
      {page}
      {eraseDialog}
    </>
  );

  if (erased)
    return framed(
      <div className="p-6 text-sm text-muted-foreground" data-testid="candidate-erased">
        This record was erased.
      </div>,
    );
  if (candidate.isPending)
    return framed(
      <div>
        <div className="border-b px-4 py-2 sm:px-6">{toolbar}</div>
        <ViewSkeleton />
      </div>,
    );
  if (candidate.isError && hiddenFrom(candidate.error))
    return framed(
      <div>
        <div className="border-b px-4 py-2 sm:px-6">{toolbar}</div>
        <div className="p-6">
          <HiddenHere error={candidate.error as ApiError} />
        </div>
      </div>,
    );
  if (candidate.isError)
    return framed(
      <div>
        <div className="border-b px-4 py-2 sm:px-6">{toolbar}</div>
        <div className="space-y-3 p-6">
          <h1 className="text-lg font-semibold">This candidate could not be loaded</h1>
          <p className="text-sm text-muted-foreground">{candidate.error.message}</p>
          <Button variant="outline" onClick={() => candidate.refetch()}>
            <RotateCw data-icon="inline-start" />
            Try again
          </Button>
        </div>
      </div>,
    );

  const data = candidate.data;
  return framed(
    <div className="flex min-h-full flex-col" data-testid="candidate-view">
      {/* Sticky: on a phone it keeps the way back and the name in reach while the CV scrolls. */}
      <div
        className={cn(
          "sticky z-20 h-[49px] border-b bg-popover px-4 py-2 sm:px-6",
          mode === "page" ? "top-12" : "top-0",
        )}
      >
        {toolbar}
      </div>
      <header className="space-y-2.5 bg-popover px-4 pt-4 pb-4 sm:px-7 sm:pt-5">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <h1 className="text-xl font-semibold tracking-tight" id="candidate-name">
            {data.display_name}
          </h1>
          <CandidateBadges candidate={data} positions={positionIndex} />
          <HeldBadge holds={holds.data} />
        </div>
        <FactsLine facts={candidateFacts(data, positionIndex, employment.data?.get(id))} />
        <ContactLine candidate={data} />
        <UnitsLine candidateId={id} />
        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <TagsLine candidate={data} />
          <div className="flex gap-5">
            <ScoreFigure label="Education" value={data.education_score.total} className="w-28" />
            <ScoreFigure label="Experience" value={data.experience_score.total} className="w-28" />
          </div>
        </div>
      </header>
      <Tabs value={tab} onValueChange={setTab} className="flex-1 gap-0">
        <div
          className={cn(
            "sticky z-10 border-b bg-popover px-4 sm:px-7",
            mode === "page" ? "top-[97px]" : "top-[49px]",
          )}
        >
          {/* Five tabs are wider than a phone: the row scrolls sideways rather than widening the
              page. Its underline is raised a pixel so the scrolling row does not clip it. */}
          <TabsList
            variant="line"
            className="h-10 max-w-full [scrollbar-width:none] justify-start overflow-x-auto"
          >
            <TabsTrigger value="overview" className={tab_}>
              Overview
            </TabsTrigger>
            <TabsTrigger value="scores" className={tab_}>
              Scores
            </TabsTrigger>
            <TabsTrigger value="documents" className={tab_}>
              Documents
            </TabsTrigger>
            <TabsTrigger value="investigate" className={tab_}>
              Investigate
            </TabsTrigger>
            {hires && (
              <TabsTrigger value="process" className={tab_}>
                Process
              </TabsTrigger>
            )}
          </TabsList>
        </div>
        <div className="px-4 py-5 sm:px-7 sm:py-6">
          <TabsContent value="overview">
            <Overview candidate={data} />
          </TabsContent>
          <TabsContent value="scores">
            <Scores candidate={data} />
          </TabsContent>
          <TabsContent value="documents">
            <Documents candidate={data} active={tab === "documents"} />
          </TabsContent>
          <TabsContent value="investigate">
            <Investigate candidate={data} active={tab === "investigate"} onAsk={askAbout} />
          </TabsContent>
          {hires && (
            <TabsContent value="process">
              <ProcessTab
                candidateId={id}
                active={tab === "process"}
                onStart={() => setStarting(true)}
              />
            </TabsContent>
          )}
        </div>
      </Tabs>
      <DeleteDialog
        candidate={data}
        open={deleting}
        onOpenChange={setDeleting}
        onDeleted={() => router.replace(back)}
      />
      {admin && (
        <>
          <HoldDialog
            open={holding !== null}
            onOpenChange={(open) => !open && setHolding(null)}
            mode={holding ?? "place"}
            kind="candidate"
            subjectId={id}
            subjectName={data.display_name}
            covering={holds.data}
          />
        </>
      )}
      {hires && (
        <StartCaseDialog
          candidateId={id}
          candidateName={data.display_name}
          open={starting}
          onClose={() => setStarting(false)}
        />
      )}
    </div>,
  );
}
