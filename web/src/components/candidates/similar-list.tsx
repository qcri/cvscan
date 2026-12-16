"use client";

import { X } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useJobs, useRunning } from "@/components/jobs";
import { api, unwrap } from "@/lib/api/client";
import { useSelection } from "@/components/selection";
import { candidateHref } from "@/hooks/use-filters";
import type { PositionIndex } from "@/lib/present";
import { useCandidate, useCapabilities, useEmployment, useSimilar } from "@/lib/queries";
import { CandidateCard } from "./card";
import { CardSkeletons, LoadError, Notice } from "./states";
import { Users } from "lucide-react";

/**
 * "Similar to X": the list replaced by the candidates most like one, with why, under a scope
 * that one click removes. The other filters do not apply to it, and it says so.
 */
export function SimilarList({
  id,
  positions,
  onClear,
}: {
  id: string;
  positions: PositionIndex;
  onClear: () => void;
}) {
  const selection = useSelection();
  const like = useCandidate(id);
  const similar = useSimilar(id);
  const matches = useMemo(() => similar.data?.matches ?? [], [similar.data]);
  const employment = useEmployment(matches.map((one) => one.candidate.id));
  const name = like.data?.display_name ?? "this candidate";
  const embedding = useEmbedOnce(similar.data?.pending ?? 0);
  // Relative to the best match, not a percentage: two subjects' scores are not on one scale, and a
  // bar that says "closest" is honest where "86%" is not. No positive best, no bars.
  const best = Math.max(0, ...matches.map((one) => one.score));
  return (
    <div className="space-y-3" data-testid="similar-list">
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex h-7 items-center gap-1 rounded-md border border-primary/25 bg-primary/5 pr-0.5 pl-2 text-[13px]">
          Similar to {name}
          <button
            type="button"
            onClick={onClear}
            aria-label="Back to the whole list"
            className="relative rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground pointer-coarse:after:absolute pointer-coarse:after:-inset-2"
          >
            <X className="size-3" />
          </button>
        </span>
        <span className="text-[13px] text-muted-foreground">
          Ranked on what they do: how close the profiles read, shared skills and the shape of the
          career. Search and filters do not apply here.
        </span>
      </div>
      {similar.data && similar.data.pending > 0 && (
        <p className="text-[13px] text-muted-foreground">
          {embedding
            ? `Embedding the store so meaning counts too (${similar.data.pending} to go); the list updates when it is done.`
            : `${similar.data.pending} CVs are not embedded, so for them only shared skills and the shape of the career count.`}
        </p>
      )}
      {matches[0]?.weak && (
        <p className="text-[13px] text-muted-foreground">
          Nothing in the store is much like this candidate. The closest are below, but read the
          reasons rather than the order.
        </p>
      )}
      {similar.isPending ? (
        <CardSkeletons count={3} />
      ) : similar.isError ? (
        <LoadError error={similar.error} onRetry={() => similar.refetch()} />
      ) : matches.length === 0 ? (
        <Notice icon={<Users />} title="Nobody else in the store to compare with yet." />
      ) : (
        matches.map((match) => (
          <CandidateCard
            key={match.candidate.id}
            candidate={match.candidate}
            href={candidateHref(match.candidate.id)}
            tags={[]}
            positions={positions}
            employment={employment.data?.get(match.candidate.id)}
            selected={selection.ids.has(match.candidate.id)}
            onSelect={(on) => selection.toggle(match.candidate.id, on)}
            note={
              <span className="block space-y-1">
                {best > 0 && (
                  <span
                    className="block h-[3px] w-40 overflow-hidden rounded-full bg-muted"
                    role="meter"
                    aria-label="Closeness, relative to the closest"
                    aria-valuenow={Math.round(Math.min(Math.max(match.score / best, 0), 1) * 100)}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <span
                      className="block h-full rounded-full bg-primary/70"
                      style={{ width: `${Math.min(Math.max(match.score / best, 0), 1) * 100}%` }}
                    />
                  </span>
                )}
                {match.why && <span className="block">{match.why}</span>}
              </span>
            }
          />
        ))
      )}
    </div>
  );
}

/**
 * Embeds the store the first time a similar list finds it unembedded, as the Similar tab always
 * has: a GET never computes vectors, so the list asks once, in the background, and refreshes.
 */
function useEmbedOnce(pending: number): boolean {
  const client = useQueryClient();
  const capabilities = useCapabilities();
  const { start } = useJobs();
  const label = "Embedding the store";
  const running = useRunning(label);
  const asked = useRef(false);
  const ready = capabilities.data?.embeddings.ready ?? false;
  useEffect(() => {
    if (!pending || !ready || asked.current || running) return;
    asked.current = true;
    void start(label, async () => {
      const done = unwrap(await api.POST("/embeddings"));
      await client.invalidateQueries({ queryKey: ["similar"] });
      return { summary: `${done.computed} of ${done.candidates} CVs embedded.` };
    });
  }, [pending, ready, running, start, client]);
  return running;
}
