"use client";

import { useQueryClient } from "@tanstack/react-query";
import { FileWarning, LoaderCircle, Lock, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, api, detailOf, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { erasureWords, type Scope } from "./words";

type Plan = components["schemas"]["PlanView"];
type Erased = components["schemas"]["ErasedView"];

/** The word typed to confirm: an erasure cannot be undone, and a click is too easy. */
export const CONFIRM_WORD = "erase";

/** What a successful erasure leaves stale in the browser: data about the person, and lists of it. */
const AFTER_ERASURE = [
  "candidates",
  "candidate",
  "facets",
  "cases",
  "case",
  "case-events",
  "chats",
  "chat",
  "holds",
  "erasures",
];

/** Refusals that mean nothing was erased; any other failure leaves the outcome unknown. */
const REFUSED = new Set([400, 403, 404, 409, 412, 422]);

/** The conversations an admin may tick: mentioned elsewhere, and listing no one on hold. */
function deletable(plan: Plan): Set<string> {
  return new Set(
    plan.incidental.filter((one) => one.id && !one.held).map((one) => one.id as string),
  );
}

function isPlan(body: unknown): body is Plan {
  const found = body as Partial<Plan> | null;
  return Boolean(
    found && Array.isArray(found.records) && Array.isArray(found.cases) && found.fingerprint,
  );
}

/** Where an id first appeared; one never seen goes last. */
function rank(order: string[], id: string) {
  const at = order.indexOf(id);
  return at < 0 ? order.length : at;
}

async function fetchPlan(scope: Scope): Promise<Plan> {
  return unwrap(
    await api.POST("/erasures/plan", {
      body: { candidate_ids: scope.candidates, case_ids: scope.cases },
    }),
  );
}

/**
 * Erasure on request, for admins: what is in scope, what cvscan suggests adding and why, what it
 * found elsewhere and will not change, and the erasure itself, bound to the plan that was read.
 * Shows names, emails and case titles -- never evaluations, notes or hold reasons.
 */
export function EraseDialog(props: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** What the admin chose to erase: a record, or a case whose record is gone. */
  initial: Scope;
  onErased?: (result: Erased) => void;
}) {
  // The body mounts only while open: nothing ticked carries over from the last person.
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      {props.open && <EraseBody {...props} />}
    </Dialog>
  );
}

function EraseBody({
  onOpenChange,
  initial,
  onErased,
}: {
  onOpenChange: (open: boolean) => void;
  initial: Scope;
  onErased?: (result: Erased) => void;
}) {
  const client = useQueryClient();
  const [scope, setScope] = useState<Scope>(initial);
  const [plan, setPlan] = useState<Plan | null>(null);
  // The scope the plan on screen was worked out for: until it matches, the plan is being redone.
  const [planFor, setPlanFor] = useState<string | null>(null);
  // Rows keep the place they first appeared in: ticking a suggestion must not reshuffle the list.
  const [order, setOrder] = useState<string[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);
  const [ending, setEnding] = useState<Set<string>>(new Set());
  const [conversations, setConversations] = useState<Set<string>>(new Set());
  const [ref, setRef] = useState("");
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Erased | null>(null);
  const [adding, setAdding] = useState("");

  const keyOf = (one: Scope) => `${one.candidates.join(",")}|${one.cases.join(",")}`;
  const scopeKey = keyOf(scope);

  /** Show a plan for `forKey`: rows keep their places, and ticked conversations it no longer
   * offers are unticked -- what is sent is only ever what is on screen. */
  function adopt(found: Plan, forKey: string) {
    setPlan(found);
    setPlanFor(forKey);
    setLoadError(null);
    setOrder((now) => {
      const seen = new Set(now);
      const fresh = [...found.records, ...found.cases]
        .map((one) => one.id)
        .filter((id) => !seen.has(id));
      return fresh.length ? [...now, ...fresh] : now;
    });
    const offered = deletable(found);
    setConversations((now) => new Set([...now].filter((id) => offered.has(id))));
  }

  useEffect(() => {
    let live = true;
    fetchPlan(scope).then(
      (found) => live && adopt(found, scopeKey),
      (error: Error) => live && setLoadError(error.message),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- scopeKey stands for scope
  }, [scopeKey]);

  const toggle = (kind: "record" | "case", id: string, on: boolean) => {
    if (busy) return;
    setChanged(false);
    // Until the new scope's plan arrives, nothing on screen is its plan: confirming is off, even
    // when the scope goes back to one whose plan was shown before.
    setPlanFor(null);
    setLoadError(null);
    setScope((now) => {
      const key = kind === "record" ? "candidates" : "cases";
      const list = on ? [...now[key], id] : now[key].filter((one) => one !== id);
      return { ...now, [key]: list };
    });
  };
  const flip = (set: Set<string>, id: string, on: boolean) => {
    const next = new Set(set);
    if (on) next.add(id);
    else next.delete(id);
    return next;
  };

  const openCases = (plan?.cases ?? []).filter((one) => one.chosen && one.state === "open");
  const unended = openCases.filter((one) => !ending.has(one.id));
  const blocked = Boolean(plan && plan.holds.length);
  const placed = <T extends { id: string }>(rows: T[]) =>
    [...rows].sort((a, b) => rank(order, a.id) - rank(order, b.id));
  const stale = planFor !== scopeKey;
  const ready =
    plan !== null &&
    !stale &&
    loadError === null &&
    !blocked &&
    unended.length === 0 &&
    typed.trim().toLowerCase() === CONFIRM_WORD;

  async function erase() {
    if (!plan) return;
    // Everything is frozen while the request runs (`busy`), and the answer is about this scope.
    const sent = scope;
    const sentKey = keyOf(sent);
    const offered = deletable(plan);
    setBusy(true);
    try {
      const answer = await api.POST("/erasures", {
        body: {
          candidate_ids: sent.candidates,
          case_ids: sent.cases,
          fingerprint: plan.fingerprint,
          end_cases: openCases.map((one) => one.id).filter((id) => ending.has(id)),
          conversations: [...conversations].filter((id) => offered.has(id)),
          request_ref: ref.trim(),
        },
      });
      if (answer.response.status === 412) {
        // Something changed since the plan was read: show the new one, and ask again. The body is
        // the new plan; if it is not readable, ask for it afresh rather than show nothing.
        const body: unknown = answer.error;
        adopt(isPlan(body) ? body : await fetchPlan(sent), sentKey);
        setChanged(true);
        setTyped("");
        return;
      }
      if (!answer.response.ok || !answer.data)
        throw new ApiError(detailOf(answer.error, answer.response.status), answer.response.status);
      setResult(answer.data);
      // The page underneath stops showing the person first (it keeps this dialog where it is), then
      // every cached copy goes: reset, not invalidated, so a query on screen loses its data at once
      // rather than keeping it while it refetches -- or keeping it for good when the refetch 404s.
      onErased?.(answer.data);
      for (const key of AFTER_ERASURE) {
        await client.cancelQueries({ queryKey: [key] });
        client.removeQueries({ queryKey: [key], type: "inactive" });
        void client.resetQueries({ queryKey: [key] });
      }
    } catch (error) {
      if (error instanceof ApiError && REFUSED.has(error.status)) {
        toast.error("Not erased", { description: error.message });
      } else {
        // The request may have committed before the answer was lost: say so, and where to look.
        toast.error("Could not confirm the erasure", {
          description:
            "The answer did not arrive, so cvscan cannot say whether it finished. Check the Holds & erasures page before trying again.",
          duration: 15000,
        });
      }
    } finally {
      setBusy(false);
    }
  }

  function addById() {
    const id = adding.trim();
    if (!id || busy) return;
    setAdding("");
    if (!scope.candidates.includes(id)) toggle("record", id, true);
  }

  const words = erasureWords;
  const stay = (event: Event) => busy && event.preventDefault();
  return (
    <>
      <DialogContent
        className="max-h-[90vh] overflow-y-auto sm:max-w-2xl"
        data-testid="erase-dialog"
        onEscapeKeyDown={stay}
        onInteractOutside={stay}
      >
        <DialogHeader>
          <DialogTitle>{result ? words.doneTitle : words.title}</DialogTitle>
          <DialogDescription>{result ? words.doneLead : words.lead}</DialogDescription>
        </DialogHeader>

        {result ? (
          <Done result={result} />
        ) : loadError ? (
          <Alert variant="destructive">
            <ShieldAlert />
            <AlertTitle>Cannot plan this erasure</AlertTitle>
            <AlertDescription>{loadError}</AlertDescription>
          </Alert>
        ) : !plan ? (
          <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
            <LoaderCircle className="animate-spin" /> Working out what this erasure covers…
          </div>
        ) : (
          <div className="space-y-5 text-sm">
            {changed && (
              <Alert>
                <FileWarning />
                <AlertTitle>Something changed while you read this</AlertTitle>
                <AlertDescription>
                  Nothing was erased. Here is the plan as it stands now: check it, then confirm
                  again.
                </AlertDescription>
              </Alert>
            )}
            {blocked && (
              <Alert variant="destructive" data-testid="erase-held">
                <Lock />
                <AlertTitle>On legal hold</AlertTitle>
                <AlertDescription>
                  {plan.holds.length === 1
                    ? "A legal hold covers"
                    : `${plan.holds.length} legal holds cover`}{" "}
                  something in this erasure, placed{" "}
                  {plan.holds.map((one) => one.placed_at.slice(0, 10)).join(", ")}. Nothing can be
                  erased until it is released, on the Holds &amp; erasures page.
                </AlertDescription>
              </Alert>
            )}

            <section aria-labelledby="erase-records" className="space-y-2">
              <h3 id="erase-records" className="font-medium">
                People&apos;s records
              </h3>
              {plan.records.length > 0 ? (
                <ul className="divide-y rounded-md border">
                  {placed(plan.records).map((one) => (
                    <li key={one.id} className="flex items-start gap-3 px-3 py-2">
                      <Checkbox
                        id={`rec-${one.id}`}
                        checked={scope.candidates.includes(one.id)}
                        disabled={busy || initial.candidates.includes(one.id)}
                        onCheckedChange={(on) => toggle("record", one.id, on === true)}
                        aria-label={`Erase ${one.name || "this record"}`}
                      />
                      <label htmlFor={`rec-${one.id}`} className="min-w-0 flex-1 space-y-0.5">
                        <span className="block font-medium">{one.name || "Unnamed"}</span>
                        <span className="block text-xs text-muted-foreground">
                          {[
                            one.email || "No email",
                            one.units?.length ? one.units.join(", ") : null,
                            one.present ? null : words.gone,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </span>
                        <span
                          className="block font-mono text-[11px] break-all text-muted-foreground/80"
                          title="Record id"
                        >
                          {one.id}
                        </span>
                        {!one.chosen && (
                          <span className="block text-xs text-amber-700 dark:text-amber-400">
                            {one.reason}
                          </span>
                        )}
                      </label>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-muted-foreground">{words.noRecord}</p>
              )}
              <div className="flex gap-2 pt-1">
                <Input
                  aria-label="Add a record by its id"
                  placeholder="Add a record matching missed: paste its id"
                  value={adding}
                  disabled={busy}
                  className="font-mono text-xs placeholder:font-sans"
                  onChange={(event) => setAdding(event.target.value)}
                  onKeyDown={(event) => event.key === "Enter" && addById()}
                />
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy || !adding.trim()}
                  onClick={addById}
                >
                  Add
                </Button>
              </div>
            </section>

            {plan.cases.length > 0 && (
              <section aria-labelledby="erase-cases" className="space-y-2">
                <h3 id="erase-cases" className="font-medium">
                  Hiring cases
                </h3>
                <p className="text-xs text-muted-foreground">{words.cases}</p>
                <ul className="divide-y rounded-md border">
                  {placed(plan.cases).map((one) => (
                    <li key={one.id} className="space-y-2 px-3 py-2">
                      <div className="flex items-start gap-3">
                        <Checkbox
                          id={`case-${one.id}`}
                          checked={scope.cases.includes(one.id) || one.covered === true}
                          // Fixed: the case this dialog was opened on, and a chosen record's cases
                          // (they go with the record). A case you ticked can be unticked.
                          disabled={busy || initial.cases.includes(one.id) || one.covered === true}
                          onCheckedChange={(on) => toggle("case", one.id, on === true)}
                          aria-label={`Minimise ${one.title}`}
                        />
                        <label htmlFor={`case-${one.id}`} className="min-w-0 flex-1">
                          <span className="font-medium">{one.title}</span>{" "}
                          <Badge variant={one.state === "open" ? "default" : "secondary"}>
                            {one.state}
                          </Badge>
                          {one.unit_name && (
                            <span className="block text-xs text-muted-foreground">
                              {one.unit_name}
                            </span>
                          )}
                          <span
                            className="block font-mono text-[11px] break-all text-muted-foreground/80"
                            title="Case id"
                          >
                            {one.id}
                          </span>
                          {!one.chosen && (
                            <span className="block text-xs text-amber-700 dark:text-amber-400">
                              {one.reason}
                            </span>
                          )}
                        </label>
                      </div>
                      {one.chosen && one.state === "open" && (
                        <div className="ml-7 flex items-start gap-2 rounded bg-muted/60 p-2 text-xs">
                          <Checkbox
                            id={`end-${one.id}`}
                            checked={ending.has(one.id)}
                            disabled={busy}
                            onCheckedChange={(on) =>
                              setEnding((now) => flip(now, one.id, on === true))
                            }
                          />
                          <label htmlFor={`end-${one.id}`}>{words.endCase}</label>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section aria-labelledby="erase-also" className="space-y-2">
              <h3 id="erase-also" className="font-medium">
                Also deleted
              </h3>
              <p className="text-muted-foreground">
                {plan.conversations
                  ? `${plan.conversations} conversation${plan.conversations === 1 ? "" : "s"} about them, and their`
                  : "Their"}{" "}
                CV copy, documents, research, virtual interviews, tags and every derived score. The
                erasure is recorded with counts only; no name is kept.
              </p>
            </section>

            {plan.incidental.length > 0 && (
              <section aria-labelledby="erase-elsewhere" className="space-y-2">
                <h3 id="erase-elsewhere" className="font-medium">
                  Mentioned elsewhere — not changed
                </h3>
                <p className="text-xs text-muted-foreground">{words.incidental}</p>
                <ul className="space-y-1">
                  {plan.incidental.map((one, index) => (
                    <li
                      key={`${one.kind}-${one.where}-${index}`}
                      className="flex items-start gap-2"
                    >
                      {one.id ? (
                        <>
                          <Checkbox
                            id={`conv-${one.id}`}
                            checked={conversations.has(one.id)}
                            disabled={busy || one.held}
                            onCheckedChange={(on) =>
                              setConversations((now) => flip(now, one.id as string, on === true))
                            }
                          />
                          <label htmlFor={`conv-${one.id}`}>
                            {one.where} ({one.count} mention{one.count === 1 ? "" : "s"}) —{" "}
                            {one.held ? (
                              <span className="text-amber-700 dark:text-amber-400">
                                {words.heldConversation}
                              </span>
                            ) : (
                              "delete this conversation too"
                            )}
                          </label>
                        </>
                      ) : (
                        <span className="pl-6">
                          {one.count} {words.kind(one.kind, one.count)} {one.where}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {plan.outside_files.length > 0 && (
              <Alert>
                <FileWarning />
                <AlertTitle>Files cvscan does not own</AlertTitle>
                <AlertDescription>
                  <p>{words.outside}</p>
                  <ul className="mt-1 list-disc pl-5 font-mono text-xs break-all">
                    {plan.outside_files.map((path) => (
                      <li key={path}>{path}</li>
                    ))}
                  </ul>
                </AlertDescription>
              </Alert>
            )}

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="erase-ref">Request reference (optional)</Label>
                <Input
                  id="erase-ref"
                  value={ref}
                  maxLength={200}
                  disabled={busy}
                  placeholder="e.g. DSR-2026-014"
                  onChange={(event) => setRef(event.target.value)}
                />
                <p className="text-xs text-muted-foreground">
                  Kept with the erasure. Please, no names.
                </p>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="erase-confirm">
                  Type <span className="font-mono">{CONFIRM_WORD}</span> to confirm
                </Label>
                <Input
                  id="erase-confirm"
                  value={typed}
                  autoComplete="off"
                  disabled={busy || blocked || unended.length > 0}
                  onChange={(event) => setTyped(event.target.value)}
                  data-testid="erase-confirm"
                />
                {unended.length > 0 && (
                  <p className="text-xs text-amber-700 dark:text-amber-400">
                    Tick “end this case” on each open case first.
                  </p>
                )}
              </div>
            </div>
          </div>
        )}

        <DialogFooter>
          {result ? (
            <Button onClick={() => onOpenChange(false)}>Close</Button>
          ) : (
            <>
              <Button variant="outline" disabled={busy} onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                disabled={!ready || busy}
                onClick={erase}
                data-testid="erase-go"
              >
                {(busy || (stale && plan !== null)) && (
                  <LoaderCircle className="animate-spin" data-icon="inline-start" />
                )}
                Erase for good
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </>
  );
}

function Done({ result }: { result: Erased }) {
  const parts = [
    result.candidates || !result.cases
      ? `${result.candidates} record${result.candidates === 1 ? "" : "s"} erased`
      : null,
    result.cases ? `${result.cases} case${result.cases === 1 ? "" : "s"} minimised` : null,
    result.conversations
      ? `${result.conversations} conversation${result.conversations === 1 ? "" : "s"} deleted`
      : null,
  ].filter(Boolean);
  return (
    <div className="space-y-3 text-sm" data-testid="erase-done">
      <p>{parts.join(", ")}.</p>
      {(result.files_pending > 0 || result.storage_pending) && (
        <p className="text-muted-foreground">
          {result.files_pending > 0 &&
            `${result.files_pending} file${result.files_pending === 1 ? "" : "s"} could not be deleted yet; cvscan tries again daily. `}
          {result.storage_pending &&
            "The database was busy, so the space the data used is cleaned up on a later pass. "}
          The Holds &amp; erasures page shows when this is finished.
        </p>
      )}
      {result.outside_files.length > 0 && (
        <Alert>
          <FileWarning />
          <AlertTitle>Still to do by hand</AlertTitle>
          <AlertDescription>
            <p>
              These files are in folders cvscan reads but does not own. Delete them where they are:
            </p>
            <ul className="mt-1 list-disc pl-5 font-mono text-xs break-all">
              {result.outside_files.map((path) => (
                <li key={path}>{path}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
    </div>
  );
}
