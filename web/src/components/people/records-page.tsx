"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Lock, LockOpen, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { HoldDialog, type HoldView } from "@/components/erasure/hold-dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, unwrap } from "@/lib/api/client";
import { useSession } from "@/lib/queries";

function day(at: string | null | undefined) {
  return at ? at.slice(0, 10) : "";
}

/** A list that could not be read: said so, with a retry -- never shown as an empty list. With
 * `shown`, an earlier copy is still on screen below it, and is said to be possibly out of date. */
export function LoadFailed({
  what,
  error,
  retry,
  shown = false,
}: {
  what: string;
  error: Error;
  retry: () => void;
  shown?: boolean;
}) {
  return (
    <Alert variant="destructive">
      <ShieldAlert />
      <AlertTitle>{shown ? `Could not refresh ${what}` : `Could not load ${what}`}</AlertTitle>
      <AlertDescription className="flex flex-wrap items-center gap-3">
        <span>
          {error.message}
          {shown && " What is shown below may be out of date."}
        </span>
        <Button variant="outline" size="sm" onClick={retry}>
          Try again
        </Button>
      </AlertDescription>
    </Alert>
  );
}

/** Where an erasure stands, when it is not simply done. */
function ErasureState({
  one,
}: {
  one: { files_pending: number; storage_pending: boolean; deferred?: boolean };
}) {
  if (one.deferred)
    return (
      <Badge variant="outline" title="Re-applied after a restore; part is covered by a legal hold.">
        Held back by a hold
      </Badge>
    );
  if (one.files_pending > 0 || one.storage_pending)
    return (
      <Badge
        variant="outline"
        title="Some files or space are still being cleaned up; cvscan retries daily."
      >
        Finishing
      </Badge>
    );
  return null;
}

export function Rows({ count }: { count: number }) {
  return (
    <div className="space-y-2">
      {Array.from({ length: count }, (_, index) => (
        <Skeleton key={index} className="h-8 w-full" />
      ))}
    </div>
  );
}

function subjectHref(hold: HoldView) {
  if (hold.kind === "case") return `/cases/${encodeURIComponent(hold.subject_id)}`;
  return `/candidates/${encodeURIComponent(hold.subject_id)}`;
}

function Holds() {
  const [released, setReleased] = useState(false);
  const [releasing, setReleasing] = useState<HoldView | null>(null);
  const holds = useQuery({
    queryKey: ["holds", "list", { released }],
    queryFn: async () =>
      unwrap(await api.GET("/holds", { params: { query: released ? {} : { active: true } } })),
  });
  return (
    <section aria-labelledby="holds-heading" className="space-y-3">
      <div className="flex items-end justify-between gap-3">
        <div>
          <h2 id="holds-heading" className="text-sm font-semibold">
            Legal holds
          </h2>
          <p className="text-sm text-muted-foreground">
            What nothing may delete, erase or expire. Place a hold from a candidate&apos;s or a
            case&apos;s menu.
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={() => setReleased((now) => !now)}>
          {released ? "Active only" : "Show released"}
        </Button>
      </div>
      {holds.isError && Boolean(holds.data?.length) && (
        <LoadFailed shown what="the holds" error={holds.error} retry={() => void holds.refetch()} />
      )}
      {holds.isPending ? (
        <Rows count={2} />
      ) : holds.isError && !holds.data?.length ? (
        <LoadFailed what="the holds" error={holds.error} retry={() => void holds.refetch()} />
      ) : !holds.data?.length ? (
        <p className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">
          {released ? "No holds yet." : "Nothing is on hold."}
        </p>
      ) : (
        <>
          <ul className="divide-y rounded-md border sm:hidden">
            {holds.data.map((hold) => (
              <li key={hold.id} className="space-y-1.5 p-3 text-sm" data-testid="hold-card">
                <div className="flex items-center gap-2">
                  {hold.active ? (
                    <Lock
                      className="size-3.5 text-amber-700 dark:text-amber-400"
                      aria-label="Active"
                    />
                  ) : (
                    <LockOpen className="size-3.5 text-muted-foreground" aria-label="Released" />
                  )}
                  <Link href={subjectHref(hold)} className="font-medium hover:underline">
                    {hold.subject}
                  </Link>
                  <Badge variant="secondary">{hold.kind}</Badge>
                </div>
                <p>{hold.reason}</p>
                <p className="text-xs text-muted-foreground">
                  Placed {day(hold.placed_at)} by {hold.placed_by}
                  {!hold.active &&
                    ` · released ${day(hold.released_at)}${hold.released_by ? ` by ${hold.released_by}` : ""}: ${hold.release_reason}`}
                </p>
                {hold.active && (
                  <Button variant="outline" size="sm" onClick={() => setReleasing(hold)}>
                    Release…
                  </Button>
                )}
              </li>
            ))}
          </ul>
          <div className="overflow-x-auto rounded-md border max-sm:hidden">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>On</TableHead>
                  <TableHead>Why</TableHead>
                  <TableHead className="whitespace-nowrap">Placed</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {holds.data.map((hold) => (
                  <TableRow key={hold.id} data-testid="hold-row">
                    <TableCell className="align-top">
                      <div className="flex items-center gap-2">
                        {hold.active ? (
                          <Lock
                            className="size-3.5 text-amber-700 dark:text-amber-400"
                            aria-label="Active"
                          />
                        ) : (
                          <LockOpen
                            className="size-3.5 text-muted-foreground"
                            aria-label="Released"
                          />
                        )}
                        <Link href={subjectHref(hold)} className="font-medium hover:underline">
                          {hold.subject}
                        </Link>
                        <Badge variant="secondary">{hold.kind}</Badge>
                      </div>
                    </TableCell>
                    <TableCell className="max-w-[28rem] align-top whitespace-normal">
                      <p>{hold.reason}</p>
                      {!hold.active && (
                        <p className="mt-1 text-xs text-muted-foreground">
                          Released {day(hold.released_at)}
                          {hold.released_by ? ` by ${hold.released_by}` : ""}: {hold.release_reason}
                        </p>
                      )}
                    </TableCell>
                    <TableCell className="align-top text-xs whitespace-nowrap text-muted-foreground">
                      {day(hold.placed_at)}
                      <br />
                      {hold.placed_by}
                    </TableCell>
                    <TableCell className="text-right align-top">
                      {hold.active && (
                        <Button variant="outline" size="sm" onClick={() => setReleasing(hold)}>
                          Release…
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </>
      )}
      {releasing && (
        <HoldDialog
          open
          onOpenChange={(open) => !open && setReleasing(null)}
          mode="release"
          kind={releasing.kind}
          subjectId={releasing.subject_id}
          subjectName={releasing.subject}
          covering={[releasing]}
        />
      )}
    </section>
  );
}

function Erasures() {
  const erasures = useQuery({
    queryKey: ["erasures"],
    queryFn: async () => unwrap(await api.GET("/erasures")),
  });
  return (
    <section aria-labelledby="erasures-heading" className="space-y-3">
      <div>
        <h2 id="erasures-heading" className="text-sm font-semibold">
          Erasures
        </h2>
        <p className="text-sm text-muted-foreground">
          Every erasure done, with counts only: no one erased is named here. Erase someone from
          their candidate menu.
        </p>
      </div>
      {erasures.isError && Boolean(erasures.data?.length) && (
        <LoadFailed
          shown
          what="the erasures"
          error={erasures.error}
          retry={() => void erasures.refetch()}
        />
      )}
      {erasures.isPending ? (
        <Rows count={2} />
      ) : erasures.isError && !erasures.data?.length ? (
        <LoadFailed
          what="the erasures"
          error={erasures.error}
          retry={() => void erasures.refetch()}
        />
      ) : !erasures.data?.length ? (
        <p className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">
          No erasures yet.
        </p>
      ) : (
        <>
          <ul className="divide-y rounded-md border sm:hidden">
            {erasures.data.map((one) => (
              <li key={one.id} className="space-y-1 p-3 text-sm" data-testid="erasure-card">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="tabular-nums">{one.at.slice(0, 16).replace("T", " ")}</span>
                  <ErasureState one={one} />
                </div>
                <p className="text-muted-foreground">
                  {one.by}
                  {one.request_ref ? ` · ${one.request_ref}` : ""}
                </p>
                <p className="tabular-nums">
                  {one.candidate_count} record{one.candidate_count === 1 ? "" : "s"} ·{" "}
                  {one.case_count} case
                  {one.case_count === 1 ? "" : "s"} · {one.conversation_count} conversation
                  {one.conversation_count === 1 ? "" : "s"}
                </p>
              </li>
            ))}
          </ul>
          <div className="overflow-x-auto rounded-md border max-sm:hidden">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>When</TableHead>
                  <TableHead>By</TableHead>
                  <TableHead>Reference</TableHead>
                  <TableHead className="text-right">Records</TableHead>
                  <TableHead className="text-right">Cases</TableHead>
                  <TableHead className="text-right">Conversations</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody className="tabular-nums">
                {erasures.data.map((one) => (
                  <TableRow key={one.id} data-testid="erasure-row">
                    <TableCell className="whitespace-nowrap">
                      {one.at.slice(0, 16).replace("T", " ")}
                    </TableCell>
                    <TableCell>{one.by}</TableCell>
                    <TableCell className="font-mono text-xs">{one.request_ref || "—"}</TableCell>
                    <TableCell className="text-right">{one.candidate_count}</TableCell>
                    <TableCell className="text-right">{one.case_count}</TableCell>
                    <TableCell className="text-right">{one.conversation_count}</TableCell>
                    <TableCell>
                      <ErasureState one={one} />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </>
      )}
    </section>
  );
}

/** Admins: legal holds and the erasures done. */
export function RecordsPage() {
  const session = useSession();
  const role = session.data?.user?.role;
  if (session.data && role !== "admin") {
    return (
      <main className="mx-auto w-full max-w-xl flex-1 px-4 py-16 text-sm text-muted-foreground sm:px-6">
        Only admins see this page.
      </main>
    );
  }
  return (
    <main className="mx-auto w-full max-w-[960px] flex-1 space-y-8 px-4 py-6 sm:px-6">
      <div className="space-y-1">
        <Button variant="ghost" size="sm" asChild className="-ml-2 text-muted-foreground">
          <Link href="/people">
            <ArrowLeft data-icon="inline-start" />
            People
          </Link>
        </Button>
        <h1 className="text-lg font-semibold tracking-tight">Holds &amp; erasures</h1>
        <p className="text-sm text-muted-foreground">
          Keeping what must be kept, and forgetting those who ask. See{" "}
          <a
            className="underline underline-offset-2"
            href="https://github.com/qcri/cvscan/blob/main/docs/erasure.md"
            target="_blank"
            rel="noreferrer"
          >
            how erasure works
          </a>
          .
        </p>
      </div>
      {role === "admin" && (
        <>
          <Holds />
          <Erasures />
        </>
      )}
    </main>
  );
}
