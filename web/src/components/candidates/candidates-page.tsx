"use client";

import Link from "next/link";
import {
  ChevronLeft,
  ChevronRight,
  FilePlus2,
  Loader2,
  MessageSquareText,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { IconButton } from "@/components/icon-button";
import { useSelection } from "@/components/selection";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { candidateHref, useFilters } from "@/hooks/use-filters";
import { useMedia, WIDE } from "@/hooks/use-media";
import {
  appliedFilters,
  DEFAULT_FILTERS,
  effectiveSort,
  hasPosition,
  listKey,
  MOST_CARDS,
  ownPosition,
  PAGE_SIZES,
  withoutAdvanced,
  type Filters,
} from "@/lib/filters";
import { parsePositionParam, positionParam } from "@/lib/own-position";
import { indexPositions, leftOutCount } from "@/lib/present";
import {
  useCandidates,
  useCapabilities,
  useEmployment,
  useFacets,
  useFieldsOfWork,
  useHiddenOutOfField,
  useNotAssessedLeftOut,
  usePositions,
  useSavedPositions,
} from "@/lib/queries";
import { CandidateCard } from "./card";
import { DescribeComposer } from "./describe";
import { FiltersDialog } from "./filters-dialog";
import { PositionEditor, type DraftContext, type EditorSubject } from "./position-editor";
import { OrderControl, PositionPicker, SearchBox, ViewToggle } from "./query-bar";
import { ListActions, SelectionBar } from "./selection-bar";
import { SimilarList } from "./similar-list";
import { CardSkeletons, EmptyStore, LoadError, NoMatches } from "./states";
import { CandidatesTable } from "./table";

function PageSize({
  value,
  max,
  onChange,
}: {
  value: number;
  max: number;
  onChange: (size: number) => void;
}) {
  return (
    <Select value={String(value)} onValueChange={(size) => onChange(Number(size))}>
      <SelectTrigger className="h-8! w-[7.5rem] bg-card text-xs" aria-label="Per page">
        <SelectValue />
      </SelectTrigger>
      <SelectContent position="popper" align="end">
        {PAGE_SIZES.filter((size) => size <= max).map((size) => (
          <SelectItem key={size} value={String(size)}>
            {size} per page
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function Pager({
  page,
  pages,
  onPage,
}: {
  page: number;
  pages: number;
  onPage: (page: number) => void;
}) {
  if (pages <= 1) return null;
  return (
    <div className="flex items-center gap-1">
      <IconButton
        label="Previous page"
        size="icon-sm"
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
      >
        <ChevronLeft />
      </IconButton>
      <span className="tabular px-1 text-xs text-muted-foreground">
        Page {page} of {pages}
      </span>
      <IconButton
        label="Next page"
        size="icon-sm"
        disabled={page >= pages}
        onClick={() => onPage(page + 1)}
      >
        <ChevronRight />
      </IconButton>
    </div>
  );
}

/** "1 more CV left out by the field-of-work rule · Show", with the rule a click away. */
/** How many candidates the list keeps from you because of your part in hiring cases, and why. */
function HiddenForYouLine({ count }: { count: number }) {
  return (
    <p className="text-[13px] text-muted-foreground" data-testid="hidden-for-you">
      {count === 1 ? "1 candidate is" : `${count.toLocaleString()} candidates are`} not shown to you
      because of your part in{" "}
      <Popover>
        <PopoverTrigger className="underline decoration-dotted underline-offset-4 hover:text-foreground">
          hiring cases
        </PopoverTrigger>
        <PopoverContent className="w-80 text-sm" align="start">
          <p className="font-medium">Why some candidates are not here</p>
          <p className="mt-1 text-muted-foreground">
            You evaluate them in a case whose rules hide cvscan&apos;s assessment for now, you still
            owe a conflict-of-interest declaration, or you declared a conflict. Read the ones you
            evaluate through the case; they come back here when its rules allow.
          </p>
        </PopoverContent>
      </Popover>{" "}
      ·{" "}
      <Link href="/cases" className="text-primary underline-offset-4 hover:underline">
        Your cases
      </Link>
    </p>
  );
}

function LeftOutLine({
  count,
  shown,
  onShow,
}: {
  count: number;
  shown: number;
  onShow: () => void;
}) {
  return (
    <p className="text-[13px] text-muted-foreground" data-testid="hidden-line">
      {leftOutCount(count, shown)} left out by the{" "}
      <Popover>
        <PopoverTrigger className="underline decoration-dotted underline-offset-4 hover:text-foreground">
          field-of-work rule
        </PopoverTrigger>
        <PopoverContent className="w-80 text-sm" align="start">
          <p className="font-medium">The field-of-work rule</p>
          <p className="mt-1 text-muted-foreground">
            By default the list leaves out CVs whose education scores zero: those with no computing
            or mathematics degree, and careers spent entirely inside a university. Showing them adds
            them back; the scores do not change.
          </p>
        </PopoverContent>
      </Popover>{" "}
      ·{" "}
      <Button variant="link" className="h-auto p-0 text-[13px]" onClick={onShow}>
        Show
      </Button>
    </p>
  );
}

const NOT_ASSESSED_EXPLAINED =
  "This position asks for more than a number of years of AI work or of leading. These CVs meet " +
  "the rest of it, but no role on them was assessed for at least one of the two, so that figure " +
  "counts as 0 years and misses the requirement. Re-extracting a CV may supply the assessment. " +
  "Showing them changes nobody's place on the shortlist.";

/** "2 more CVs left out because AI work or leading was never assessed · Show". */
function NotAssessedLine({
  count,
  shown,
  onShow,
}: {
  count: number;
  shown: number;
  onShow: () => void;
}) {
  return (
    <p className="text-[13px] text-muted-foreground" data-testid="not-assessed-line">
      {leftOutCount(count, shown)} left out because{" "}
      <Popover>
        <PopoverTrigger className="underline decoration-dotted underline-offset-4 hover:text-foreground">
          AI work or leading was never assessed
        </PopoverTrigger>
        <PopoverContent className="w-80 text-sm" align="start">
          <p className="font-medium">Never assessed</p>
          <p className="mt-1 text-muted-foreground">{NOT_ASSESSED_EXPLAINED}</p>
        </PopoverContent>
      </Popover>{" "}
      ·{" "}
      <Button variant="link" className="h-auto p-0 text-[13px]" onClick={onShow}>
        Show
      </Button>
    </p>
  );
}

/** Said above the list while it shows those CVs instead of the shortlist, with the way back. */
function ShowingNotAssessed({ onBack }: { onBack: () => void }) {
  return (
    <p className="text-[13px] text-muted-foreground" data-testid="not-assessed-showing">
      Showing the CVs this position left out because AI work or leading was never assessed on them,
      not the shortlist ·{" "}
      <Button variant="link" className="h-auto p-0 text-[13px]" onClick={onBack}>
        Back to the shortlist
      </Button>
    </p>
  );
}

export function CandidatesPage() {
  const { filters, update, query, stale: staleAddress } = useFilters();
  const wide = useMedia(WIDE);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [describing, setDescribing] = useState(false);
  /** The position being drafted or edited, if the editor is open. */
  const [editing, setEditing] = useState<EditorSubject | null>(null);
  /** What came with the draft the list is ranked with (its quotes), keyed by that draft. */
  const [drafted, setDrafted] = useState<{ param: string; context: DraftContext } | null>(null);
  const selection = useSelection();
  const saved = useSavedPositions();
  const facets = useFacets();
  const positions = usePositions();
  const capabilities = useCapabilities();
  const featuredOn = capabilities.data?.featured?.ready !== false;
  const fields = useFieldsOfWork();
  const positionIndex = useMemo(() => indexPositions(positions.data), [positions.data]);
  const results = useCandidates(filters);
  const items = useMemo(() => results.data?.items ?? [], [results.data]);
  const ids = useMemo(() => items.map((item) => item.id), [items]);
  const employment = useEmployment(ids);
  const hidden = useHiddenOutOfField(filters, results.data?.total);
  const notAssessed = useNotAssessedLeftOut(filters);
  const showingNotAssessed = filters.notAssessedLeftOut && hasPosition(filters);
  const labels = useMemo(
    () => ({ field: (value: string) => fields.data?.get(value)?.label ?? value }),
    [fields.data],
  );

  const table = filters.view === "table" && wide;
  const total = results.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / filters.pageSize));
  const { fellBack } = effectiveSort(filters);
  const chips = appliedFilters(filters, labels);
  const corpus = facets.data?.total;
  const tags = results.data?.tags ?? {};
  const hrefOf = (id: string) => candidateHref(id, query);
  // "Every one matching" belongs to the query it was chosen on.
  const key = listKey(filters);
  const allMatching = selection.allMatching === key;
  const isSelected = (id: string) =>
    allMatching ? !selection.excluded.has(id) : selection.ids.has(id);
  const selectedOnPage = ids.filter(isSelected).length;
  const pageSelected: boolean | "indeterminate" =
    selectedOnPage === 0 ? false : selectedOnPage === ids.length ? true : "indeterminate";
  // While another query loads, the list shown is the previous one's: nothing that acts on "the
  // list" may run against the new query's filters with the old one's names and count on screen.
  const stale = results.isPlaceholderData;

  // "Every one matching" lapses the moment the query changes, and does not come back with it.
  const { allMatching: chosenOn, selectAllMatching } = selection;
  useEffect(() => {
    if (chosenOn !== null && chosenOn !== key) selectAllMatching(null);
  }, [key, chosenOn, selectAllMatching]);

  // While every match is chosen, unticking someone (or a page) leaves just them out, and ticking
  // puts them back: the choice never shrinks to the page in view.
  const select = (id: string, on: boolean) => {
    if (allMatching) selection.exclude([id], !on);
    else selection.toggle(id, on);
  };
  const selectPage = (on: boolean) => {
    if (allMatching) selection.exclude(ids, !on);
    else selection.setMany(ids, on);
  };

  // A filter the page no longer offers leaves the address too, on the same page of the list.
  useEffect(() => {
    if (staleAddress) update({ page: filters.page });
  }, [staleAddress, filters.page, update]);

  // A page past the end (the list shrank under a bookmark): go to the last one that exists.
  useEffect(() => {
    // Only on this query's own results: a placeholder's page count belongs to the last query.
    if (results.data && !results.isPlaceholderData && filters.page > pages) update({ page: pages });
  }, [results.data, results.isPlaceholderData, filters.page, pages, update]);

  const resetAll = () =>
    update({ ...DEFAULT_FILTERS, view: filters.view, pageSize: filters.pageSize });

  const draft = parsePositionParam(filters.customPosition);
  const savedView = saved.data?.find((one) => one.id === filters.savedPosition);
  const ownControl = filters.savedPosition
    ? {
        label: savedView?.position.label ?? filters.savedPosition,
        rule: results.data?.rule,
        saved: true,
        featuredFirst: featuredOn && savedView?.position.featured_first !== false,
        onEdit: () => savedView && setEditing({ kind: "saved", saved: savedView }),
      }
    : draft
      ? {
          label: draft.label,
          rule: results.data?.rule,
          saved: false,
          featuredFirst: featuredOn && draft.featured_first !== false,
          onEdit: () =>
            setEditing({
              kind: "draft",
              draft,
              context: drafted?.param === filters.customPosition ? drafted.context : undefined,
            }),
        }
      : undefined;

  if (filters.similar)
    return (
      <div className="mx-auto w-full max-w-[1200px] flex-1 space-y-3 px-4 py-4 sm:px-6 lg:py-5">
        <SimilarList
          id={filters.similar}
          positions={positionIndex}
          onClear={() => update({ similar: null })}
        />
      </div>
    );

  return (
    <div className="mx-auto w-full max-w-[1200px] flex-1 space-y-3 px-4 py-4 sm:px-6 lg:py-5">
      <div className="flex flex-col gap-2 md:flex-row md:items-center">
        <PositionPicker
          positions={positions.data}
          value={filters.position}
          match={filters.positionsMatch}
          onChange={(position, positionsMatch) =>
            update({
              position,
              positionsMatch: positionsMatch ?? filters.positionsMatch,
              savedPosition: null,
              customPosition: null,
            })
          }
          unavailable={positions.isError}
          saved={saved.data}
          savedValue={filters.savedPosition}
          draftLabel={draft?.label ?? null}
          onPickSaved={(id) => update(ownPosition({ saved: id }))}
          onDraft={() => setEditing({ kind: "new" })}
          className="w-full md:w-auto md:min-w-72"
        />
        {!editing && (
          <Button
            variant="ghost"
            className="h-9 justify-start px-2 font-normal text-muted-foreground max-md:hidden"
            onClick={() => setEditing({ kind: "new" })}
            data-testid="draft-open"
          >
            <FilePlus2 data-icon="inline-start" />
            Draft from a job ad
          </Button>
        )}
        {!describing && (
          <Button
            variant="ghost"
            className="h-9 justify-start px-2 font-normal text-muted-foreground max-md:hidden"
            onClick={() => setDescribing(true)}
            data-testid="describe-open"
          >
            <MessageSquareText data-icon="inline-start" />
            Describe who you are looking for
          </Button>
        )}
      </div>

      {editing && (
        <PositionEditor
          key={
            editing.kind === "saved"
              ? `saved:${editing.saved.id}`
              : editing.kind === "draft"
                ? `draft:${positionParam(editing.draft)}`
                : "new"
          }
          subject={editing}
          capability={capabilities.data?.extraction}
          rankingWith={filters.customPosition}
          onRank={(position, context) => {
            const param = positionParam(position);
            if (context) setDrafted({ param, context });
            update(ownPosition({ custom: param }));
          }}
          onSaved={(view) => {
            update(ownPosition({ saved: view.id }));
            setEditing(null);
          }}
          onDeleted={(id) => {
            if (filters.savedPosition === id) update({ savedPosition: null });
            setEditing(null);
          }}
          onClose={() => setEditing(null)}
          knownSkills={(facets.data?.skills ?? []).map(([skill]) => skill)}
          filteredSkills={filters.skill}
          onAddSkill={(skill) => update({ skill: [...new Set([...filters.skill, skill])] })}
        />
      )}

      {describing && (
        <DescribeComposer
          filters={filters}
          onApply={(change) =>
            // A reading that names rungs replaces a saved position or a draft, as picking one does.
            update(
              change.position?.length
                ? { ...change, savedPosition: null, customPosition: null }
                : change,
            )
          }
          positions={positionIndex}
          labels={labels}
          capability={capabilities.data?.extraction}
          onClose={() => setDescribing(false)}
        />
      )}

      <div className="flex flex-wrap items-center gap-2">
        <SearchBox value={filters.q} onChange={(q) => update({ q })} />
        <Button
          variant="outline"
          className="h-9 bg-card"
          onClick={() => setDialogOpen(true)}
          aria-label={chips.length ? `Filters, ${chips.length} applied` : "Filters"}
          data-testid="filters-open"
        >
          <SlidersHorizontal data-icon="inline-start" />
          Filters
          {chips.length > 0 && (
            <span className="tabular text-muted-foreground">· {chips.length}</span>
          )}
        </Button>
        <OrderControl
          filters={filters}
          positions={positionIndex}
          onSort={(sort) => update({ sort })}
          own={ownControl}
          className="max-md:order-last max-md:w-full md:w-52"
        />
        <ViewToggle
          value={filters.view}
          onChange={(view) =>
            update({
              view,
              pageSize:
                view === "cards" ? Math.min(filters.pageSize, MOST_CARDS) : filters.pageSize,
            })
          }
        />
        <Button
          variant="ghost"
          size="icon"
          className="h-9 md:hidden"
          aria-label="Describe who you are looking for"
          onClick={() => setDescribing((open) => !open)}
        >
          <MessageSquareText />
        </Button>
      </div>

      {chips.length > 0 && (
        <ul
          className="flex flex-wrap items-center gap-1.5"
          aria-label="Applied filters"
          data-testid="applied"
        >
          {chips.map((chip) => (
            <li
              key={chip.id}
              className="inline-flex h-7 items-center gap-0.5 rounded-md border bg-card pr-0.5 pl-2 text-xs"
            >
              {chip.label}
              <button
                type="button"
                onClick={() => update(chip.remove)}
                aria-label={`Remove ${chip.label}`}
                className="relative rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground pointer-coarse:after:absolute pointer-coarse:after:-inset-2"
              >
                <X className="size-3" />
              </button>
            </li>
          ))}
          <li>
            <Button
              variant="link"
              size="xs"
              className="text-xs text-muted-foreground"
              onClick={() => update(withoutAdvanced())}
            >
              Clear filters
            </Button>
          </li>
        </ul>
      )}

      {(results.data || results.isPending) && (
        <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-1">
          <div className="flex items-center gap-2.5">
            {results.data && total > 0 && (
              <Checkbox
                checked={pageSelected}
                onCheckedChange={(on) => selectPage(on === true)}
                aria-label="Select this page"
                className={table ? "hidden" : ""}
              />
            )}
            <p
              className="tabular text-[13px] text-muted-foreground"
              data-testid="result-count"
              aria-live="polite"
            >
              {results.data ? (
                <>
                  <span className="font-semibold text-foreground">{total.toLocaleString()}</span>
                  {corpus !== undefined && <> of {corpus.toLocaleString()} CVs</>} match
                  {total > filters.pageSize && (
                    <>
                      {" "}
                      · {(filters.page - 1) * filters.pageSize + 1}–
                      {(filters.page - 1) * filters.pageSize + items.length}
                    </>
                  )}
                  {fellBack && !hasPosition(filters) && (
                    <> · best match needs search text, so ranked by score</>
                  )}
                </>
              ) : (
                "Loading…"
              )}
            </p>
            {results.isFetching && results.data && (
              <span
                className="inline-flex items-center gap-1 text-xs text-muted-foreground"
                data-testid="updating"
              >
                <Loader2 className="size-3 animate-spin" aria-hidden />
                Updating
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <div className={total > 0 ? "max-sm:hidden" : "hidden"}>
              <PageSize
                value={filters.pageSize}
                max={table ? 250 : MOST_CARDS}
                onChange={(pageSize) => update({ pageSize })}
              />
            </div>
            <Pager page={filters.page} pages={pages} onPage={(page) => update({ page })} />
            {results.data && (
              <ListActions filters={filters} total={total} items={items} stale={stale} />
            )}
          </div>
        </div>
      )}

      {results.data?.hidden_for_you ? (
        <HiddenForYouLine count={results.data.hidden_for_you} />
      ) : null}
      {hidden.data ? (
        <LeftOutLine
          count={hidden.data}
          shown={total}
          onShow={() => update({ includeOutOfField: true })}
        />
      ) : null}
      {showingNotAssessed ? (
        <ShowingNotAssessed onBack={() => update({ notAssessedLeftOut: false })} />
      ) : notAssessed.data ? (
        <NotAssessedLine
          count={notAssessed.data}
          shown={total}
          onShow={() => update({ notAssessedLeftOut: true })}
        />
      ) : null}

      {results.isError && !results.data ? (
        <LoadError error={results.error} onRetry={() => results.refetch()} />
      ) : results.isPending ? (
        <CardSkeletons />
      ) : corpus === 0 ? (
        <EmptyStore />
      ) : total === 0 ? (
        <NoMatches
          onClearSearch={filters.q.trim() ? () => update({ q: "" }) : undefined}
          onReset={resetAll}
        />
      ) : (
        <div className="space-y-2" aria-busy={results.isFetching}>
          {results.isError && <LoadError error={results.error} onRetry={() => results.refetch()} />}
          {table ? (
            <CandidatesTable
              items={items}
              filters={filters}
              hrefOf={hrefOf}
              tags={tags}
              positions={positionIndex}
              employment={employment.data}
              isSelected={isSelected}
              onSelect={select}
              pageSelected={pageSelected}
              onSelectPage={selectPage}
            />
          ) : (
            items.map((candidate) => (
              <CandidateCard
                key={candidate.id}
                candidate={candidate}
                href={hrefOf(candidate.id)}
                tags={tags[candidate.id] ?? []}
                positions={positionIndex}
                employment={employment.data?.get(candidate.id)}
                selected={isSelected(candidate.id)}
                onSelect={(on) => select(candidate.id, on)}
              />
            ))
          )}
          <div className="flex justify-end pt-1">
            <Pager
              page={filters.page}
              pages={pages}
              onPage={(page) => {
                update({ page });
                window.scrollTo({ top: 0 });
              }}
            />
          </div>
        </div>
      )}

      <SelectionBar
        filters={filters}
        total={total}
        pageIds={ids}
        query={key}
        stale={stale}
        version={results.dataUpdatedAt}
      />

      <FiltersDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        filters={filters}
        onApply={(change: Partial<Filters>) => update(change)}
        facets={facets.data}
        fields={fields.data}
      />
    </div>
  );
}
