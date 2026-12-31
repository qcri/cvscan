"use client";

import { useQuery } from "@tanstack/react-query";
import { BriefcaseBusiness, ChevronRight, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Notice } from "@/components/candidates/states";
import { IconButton } from "@/components/icon-button";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useSession } from "@/lib/queries";
import { cn } from "@/lib/utils";

import { DeleteCaseDialog } from "./delete-case";

import { day, ROLE_LABEL, STAGE_STATE, STAGE_TONE, type StageState } from "./words";

type CaseSummary = components["schemas"]["CaseSummary"];
type StageLine = components["schemas"]["StageLine"];

/** A case's stages in order, each a chip in its state's tone: where the case stands at a glance. */
export function StageStrip({ stages, caseId }: { stages: StageLine[]; caseId?: string }) {
  if (stages.length === 0) return null;
  return (
    <ol className="flex flex-wrap items-center gap-1" aria-label="Stages">
      {stages.map((stage, i) => {
        const state = stage.state as StageState;
        const chip = (
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs",
              STAGE_TONE[state] ?? STAGE_TONE.waiting,
            )}
          >
            <span className="tabular-nums opacity-70">{stage.idx + 1}</span>
            {stage.name}
            <span className="sr-only">: {STAGE_STATE[state] ?? stage.state}</span>
          </span>
        );
        return (
          <li
            key={stage.idx}
            className="flex items-center gap-1"
            title={STAGE_STATE[state] ?? stage.state}
          >
            {i > 0 && <ChevronRight className="size-3 text-muted-foreground" aria-hidden />}
            {caseId ? (
              <Link href={`/cases/${caseId}/stages/${stage.idx}`} className="hover:opacity-80">
                {chip}
              </Link>
            ) : (
              chip
            )}
          </li>
        );
      })}
    </ol>
  );
}

/** The candidate sheet's Process tab: the hiring cases about this candidate that you can see. */
export function ProcessTab({
  candidateId,
  active,
  onStart,
}: {
  candidateId: string;
  active: boolean;
  onStart: () => void;
}) {
  const admin = useSession().data?.user?.role === "admin";
  const cases = useQuery({
    queryKey: ["cases", { candidate: candidateId }],
    queryFn: async () =>
      unwrap(await api.GET("/cases", { params: { query: { candidate_id: candidateId } } })),
    enabled: active,
  });
  if (cases.isPending)
    return (
      <div className="space-y-3">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  if (cases.isError) return <p className="text-sm text-muted-foreground">{cases.error.message}</p>;
  const start = (
    <Button variant="outline" onClick={onStart}>
      <BriefcaseBusiness data-icon="inline-start" />
      Start a hiring case
    </Button>
  );
  if (cases.data.length === 0)
    return (
      <Notice icon={<BriefcaseBusiness />} title="No hiring case for this candidate" action={start}>
        A case takes the candidate through a template&apos;s stages: evaluators assess them
        independently, see each other&apos;s views only when the stage reveals, and someone records
        each decision with a reason.
      </Notice>
    );
  const open = cases.data.filter((one) => one.state === "open");
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          {open.length === cases.data.length
            ? `${cases.data.length} open ${cases.data.length === 1 ? "case" : "cases"}`
            : `${open.length} open, ${cases.data.length - open.length} closed`}
        </p>
        {start}
      </div>
      <ul className="space-y-3">
        {cases.data.map((one) => (
          <CaseCard
            key={one.id}
            one={one}
            elsewhere={one.candidate_id !== candidateId}
            admin={admin}
          />
        ))}
      </ul>
    </div>
  );
}

function CaseCard({
  one,
  elsewhere,
  admin,
}: {
  one: CaseSummary;
  elsewhere: boolean;
  admin: boolean;
}) {
  const closed = one.state !== "open";
  const [deleting, setDeleting] = useState(false);
  return (
    <li className={cn("space-y-3 rounded-lg border bg-card p-4", closed && "bg-muted/30")}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-0.5">
          <Link href={`/cases/${one.id}`} className="font-medium hover:underline">
            {one.title}
          </Link>
          <p className="text-xs text-muted-foreground">
            {one.position_ref ? `${one.position_ref} · ` : ""}
            {one.template_name} v{one.template_number} · opened {day(one.opened_at)}
          </p>
          {elsewhere && (
            <p className="text-xs">
              Opened on{" "}
              <Link href={`/candidates/${one.candidate_id}`} className="underline">
                another CV of theirs
              </Link>{" "}
              (the same email).
            </p>
          )}
        </div>
        <div className="flex items-center gap-1">
          {closed ? (
            <Badge variant="outline">Closed{one.outcome ? `: ${one.outcome}` : ""}</Badge>
          ) : (
            <Badge variant="secondary">Open</Badge>
          )}
          {admin && (
            <IconButton
              label="Delete this case"
              size="icon-sm"
              className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
              onClick={() => setDeleting(true)}
              data-testid="delete-case"
            >
              <Trash2 />
            </IconButton>
          )}
        </div>
      </div>
      <StageStrip stages={one.stages ?? []} caseId={one.must_declare ? undefined : one.id} />
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {one.must_declare ? (
          <Button size="sm" asChild>
            <Link href={`/cases/${one.id}`}>Answer the conflict question</Link>
          </Button>
        ) : one.my_roles.length > 0 ? (
          <>
            <span className="text-muted-foreground">Your part:</span>
            {one.my_roles.map((role) => (
              <Badge key={role} variant="outline">
                {ROLE_LABEL[role]}
              </Badge>
            ))}
          </>
        ) : (
          <span className="text-muted-foreground">You have no part in this case.</span>
        )}
      </div>
      {admin && (
        <DeleteCaseDialog
          caseId={one.id}
          title={one.title}
          open={deleting}
          onOpenChange={setDeleting}
        />
      )}
    </li>
  );
}
