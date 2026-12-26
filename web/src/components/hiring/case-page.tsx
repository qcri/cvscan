"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, LoaderCircle, ShieldAlert, Trash2, UserPlus } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api, ApiError, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { useSession } from "@/lib/queries";
import { day, describeRules, moment, ROLE_HINT, ROLE_LABEL, type CaseRole } from "./words";

type CaseDetail = components["schemas"]["CaseDetail"];
type Assignment = components["schemas"]["AssignmentView"];

function useCase(id: string) {
  return useQuery({
    queryKey: ["case", id],
    queryFn: async () =>
      unwrap(await api.GET("/cases/{case_id}", { params: { path: { case_id: id } } })),
    retry: (count, error) => !(error instanceof ApiError && error.status === 404) && count < 2,
  });
}

/** Asked before anything about the candidate is shown: the only thing a new assignee can do. */
function Declare({ detail, onConflict }: { detail: CaseDetail; onConflict: () => void }) {
  const client = useQueryClient();
  const [answer, setAnswer] = useState<"none" | "conflict" | null>(null);
  const [note, setNote] = useState("");
  const declare = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/cases/{case_id}/declaration", {
          params: { path: { case_id: detail.id } },
          body: { conflict: answer === "conflict", note: note.trim() || null },
        }),
      ),
    onSuccess: () => {
      if (answer === "conflict") onConflict();
      void client.invalidateQueries({ queryKey: ["case", detail.id] });
      void client.invalidateQueries({ queryKey: ["assignments-mine"] });
      void client.invalidateQueries({ queryKey: ["cases"] });
    },
    onError: (error) => toast.error(error.message),
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    declare.mutate();
  }
  return (
    <section
      aria-labelledby="declare-heading"
      className="space-y-4 rounded-lg border border-amber-300 bg-amber-50/60 p-4 dark:border-amber-700/60 dark:bg-amber-950/20"
    >
      <div className="space-y-1">
        <h2 id="declare-heading" className="flex items-center gap-2 text-base font-semibold">
          <ShieldAlert className="size-4" aria-hidden /> Before you see the candidate
        </h2>
        <p className="text-sm text-muted-foreground">
          Do you have a conflict of interest with <strong>{detail.candidate_name}</strong>? For
          example: a relative or partner, a current or recent student, supervisor or close
          collaborator, a co-author in the last few years, or anything that would make your view
          less than independent.
        </p>
      </div>
      <form onSubmit={submit} className="space-y-3">
        <RadioGroup
          value={answer ?? ""}
          onValueChange={(value) => setAnswer(value as "none" | "conflict")}
          className="gap-2"
        >
          <Label className="flex items-start gap-2 font-normal">
            <RadioGroupItem value="none" className="mt-0.5" />
            <span>I have no conflict of interest</span>
          </Label>
          <Label className="flex items-start gap-2 font-normal">
            <RadioGroupItem value="conflict" className="mt-0.5" />
            <span>
              I have a conflict of interest{" "}
              <span className="text-muted-foreground">
                — you leave the case for good and see nothing more of it
              </span>
            </span>
          </Label>
        </RadioGroup>
        {answer === "conflict" && (
          <div className="space-y-1.5">
            <Label htmlFor="conflict-note">What it is (optional)</Label>
            <Textarea
              id="conflict-note"
              value={note}
              maxLength={1000}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Seen by the case's coordinators only."
            />
          </div>
        )}
        <Button type="submit" disabled={answer === null || declare.isPending}>
          {declare.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
          Confirm
        </Button>
      </form>
    </section>
  );
}

/** For anyone in the case after they have answered, or anyone who can see it: a relationship
 * noticed later. Irreversible, so it asks again. */
function Recuse({
  caseId,
  candidate,
  onDone,
}: {
  caseId: string;
  candidate: string;
  onDone: () => void;
}) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const recuse = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/cases/{case_id}/declaration", {
          params: { path: { case_id: caseId } },
          body: { conflict: true, note: note.trim() || null },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["assignments-mine"] });
      void client.invalidateQueries({ queryKey: ["cases"] });
      onDone();
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <>
      <p className="text-xs text-muted-foreground">
        Noticed a conflict of interest with {candidate}?{" "}
        <button
          type="button"
          className="font-medium text-foreground underline underline-offset-2"
          onClick={() => setOpen(true)}
        >
          Declare a conflict
        </button>
      </p>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Declare a conflict of interest</DialogTitle>
            <DialogDescription>
              You leave this case for good: your assignments in it end, and you see nothing more of
              it. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="recuse-note">What it is (optional)</Label>
            <Textarea
              id="recuse-note"
              value={note}
              maxLength={1000}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Seen by the case's coordinators only."
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={recuse.isPending}
              onClick={() => recuse.mutate()}
            >
              Declare conflict and leave
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function AddPerson({
  detail,
  open,
  onClose,
}: {
  detail: CaseDetail;
  open: boolean;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const users = useQuery({
    queryKey: ["users"],
    queryFn: async () => unwrap(await api.GET("/users")),
    enabled: open,
  });
  const [userId, setUserId] = useState("");
  const [role, setRole] = useState<CaseRole>("evaluator");
  const [stage, setStage] = useState("0");
  const [deadline, setDeadline] = useState("");
  const add = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/assignments", {
          params: { path: { case_id: detail.id } },
          body: {
            user_id: userId,
            role,
            stage_idx: role === "coordinator" ? null : Number(stage),
            deadline: deadline || null,
          },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(["case", detail.id], updated);
      void client.invalidateQueries({ queryKey: ["case-events", detail.id] });
      setUserId("");
      onClose();
    },
    onError: (error) => toast.error(error.message),
  });
  const people = (users.data ?? []).filter((one) => one.active);
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Assign someone</DialogTitle>
          <DialogDescription>
            Evaluators, chairs and observers are asked about conflicts of interest before they see
            anything more than the candidate&apos;s name and the stage&apos;s rules.
          </DialogDescription>
        </DialogHeader>
        <form
          id="add-person"
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            add.mutate();
          }}
        >
          <div className="space-y-1.5">
            <Label htmlFor="assign-person">Person</Label>
            <Select value={userId} onValueChange={setUserId}>
              <SelectTrigger id="assign-person" className="w-full">
                <SelectValue placeholder="Choose an account" />
              </SelectTrigger>
              <SelectContent>
                {people.map((one) => (
                  <SelectItem key={one.id} value={one.id}>
                    {one.name} · {one.email}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="flex flex-wrap items-start gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="assign-role">Role</Label>
              <Select value={role} onValueChange={(value) => setRole(value as CaseRole)}>
                <SelectTrigger id="assign-role" className="w-[10rem]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(["evaluator", "chair", "observer", "coordinator"] as const).map((value) => (
                    <SelectItem key={value} value={value}>
                      {ROLE_LABEL[value]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {role !== "coordinator" && (
              <div className="space-y-1.5">
                <Label htmlFor="assign-stage">Stage</Label>
                <Select value={stage} onValueChange={setStage}>
                  <SelectTrigger id="assign-stage" className="w-[12rem]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {detail.stages.map((one) => (
                      <SelectItem key={one.idx} value={String(one.idx)}>
                        {one.idx + 1}. {one.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}
            {role !== "coordinator" && (
              <div className="space-y-1.5">
                <Label htmlFor="assign-deadline">Deadline</Label>
                <Input
                  id="assign-deadline"
                  type="date"
                  value={deadline}
                  onChange={(event) => setDeadline(event.target.value)}
                  className="h-9 w-[10rem]"
                />
              </div>
            )}
          </div>
          <p className="text-xs text-muted-foreground">{ROLE_HINT[role]}</p>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="add-person" disabled={!userId || add.isPending}>
            Assign
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function EnterConflict({
  detail,
  open,
  onClose,
}: {
  detail: CaseDetail;
  open: boolean;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const users = useQuery({
    queryKey: ["users"],
    queryFn: async () => unwrap(await api.GET("/users")),
    enabled: open,
  });
  const [userId, setUserId] = useState("");
  const [note, setNote] = useState("");
  const enter = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/conflicts", {
          params: { path: { case_id: detail.id } },
          body: { user_id: userId, note: note.trim() || null },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(["case", detail.id], updated);
      void client.invalidateQueries({ queryKey: ["case-events", detail.id] });
      setUserId("");
      setNote("");
      onClose();
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Record a conflict of interest</DialogTitle>
          <DialogDescription>
            For a conflict you already know of. It is permanent: they are taken off the case and
            cannot be assigned to it again. Only the person themself can declare that they have no
            conflict.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="conflict-person">Person</Label>
            <Select value={userId} onValueChange={setUserId}>
              <SelectTrigger id="conflict-person" className="w-full">
                <SelectValue placeholder="Choose an account" />
              </SelectTrigger>
              <SelectContent>
                {(users.data ?? [])
                  .filter((one) => one.active)
                  .map((one) => (
                    <SelectItem key={one.id} value={one.id}>
                      {one.name} · {one.email}
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="conflict-why">What it is (optional)</Label>
            <Textarea id="conflict-why" value={note} onChange={(e) => setNote(e.target.value)} />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            disabled={!userId || enter.isPending}
            onClick={() => enter.mutate()}
          >
            Record conflict
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function CloseCase({
  detail,
  open,
  onClose,
}: {
  detail: CaseDetail;
  open: boolean;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [outcome, setOutcome] = useState("");
  const [reason, setReason] = useState("");
  const close = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/cases/{case_id}/close", {
          params: { path: { case_id: detail.id } },
          body: { outcome, reason: reason.trim() || null },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(["case", detail.id], updated);
      void client.invalidateQueries({ queryKey: ["cases"] });
      void client.invalidateQueries({ queryKey: ["case-events", detail.id] });
      onClose();
    },
    onError: (error) => toast.error(error.message),
  });
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Close the case</DialogTitle>
          <DialogDescription>
            A closed case can no longer change. Its record stays.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="close-outcome">Outcome</Label>
            <Select value={outcome} onValueChange={setOutcome}>
              <SelectTrigger id="close-outcome" className="w-[14rem]">
                <SelectValue placeholder="Choose" />
              </SelectTrigger>
              <SelectContent>
                {detail.outcomes.map((one) => (
                  <SelectItem key={one} value={one}>
                    {one}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="close-reason">Note (optional, coordinators only)</Label>
            <Textarea
              id="close-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!outcome || close.isPending} onClick={() => close.mutate()}>
            Close case
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Person({
  one,
  manages,
  open,
  caseId,
  me,
  owes = false,
}: {
  one: Assignment;
  manages: boolean;
  open: boolean;
  caseId: string;
  me: string | undefined;
  /** Shown to coordinators: assigned, and not yet asked-and-answered about conflicts. */
  owes?: boolean;
}) {
  const client = useQueryClient();
  const remove = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.DELETE("/assignments/{assignment_id}", {
          params: { path: { assignment_id: one.id } },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(["case", caseId], updated);
      void client.invalidateQueries({ queryKey: ["case-events", caseId] });
    },
    onError: (error) => toast.error(error.message),
  });
  const removed = one.removed_at !== null && one.removed_at !== undefined;
  return (
    <li className="flex items-center gap-2 py-1.5 text-sm">
      <span className={removed ? "text-muted-foreground line-through" : undefined}>
        {one.user_name}
        {one.user_id === me && <span className="text-muted-foreground"> (you)</span>}
      </span>
      <Badge variant="outline" className="font-normal">
        {ROLE_LABEL[one.role]}
      </Badge>
      {one.deadline && !removed && (
        <span className="text-xs text-muted-foreground tabular-nums">due {day(one.deadline)}</span>
      )}
      {owes && !removed && (
        <span className="text-xs text-amber-700 dark:text-amber-400">no declaration yet</span>
      )}
      {removed && one.remove_reason && (
        <span className="text-xs text-muted-foreground">{one.remove_reason}</span>
      )}
      {manages && open && !removed && (
        <Button
          size="icon-sm"
          variant="ghost"
          className="ml-auto"
          aria-label={`Remove ${one.user_name} as ${ROLE_LABEL[one.role].toLowerCase()}`}
          disabled={remove.isPending}
          onClick={() => remove.mutate()}
        >
          <Trash2 />
        </Button>
      )}
    </li>
  );
}

function Events({ id, stageNames }: { id: string; stageNames: Map<number, string> }) {
  const events = useQuery({
    queryKey: ["case-events", id],
    queryFn: async () =>
      unwrap(await api.GET("/cases/{case_id}/events", { params: { path: { case_id: id } } })),
  });
  if (!events.data?.length) return null;
  const say = (kind: string, detail: Record<string, unknown>, subject?: string | null): string => {
    const who = subject ?? "someone";
    const role = typeof detail.role === "string" ? detail.role : "";
    const stage = typeof detail.stage === "number" ? stageNames.get(detail.stage) : undefined;
    const part = `${who} as ${role}${stage ? ` (${stage})` : ""}`;
    switch (kind) {
      case "case.opened":
        return "opened the case";
      case "case.closed":
        return `closed the case: ${String(detail.outcome ?? "")}`;
      case "assignment.added":
        return `assigned ${part}`;
      case "assignment.removed":
        return `removed ${part}`;
      case "assignment.deadline":
        return "changed a deadline";
      case "conflict.declared":
        return "declared a conflict of interest";
      case "conflict.entered":
        return `recorded a conflict of interest for ${who}`;
      case "declared.no_conflict":
        return "declared no conflict of interest";
      default:
        return kind;
    }
  };
  return (
    <section aria-labelledby="events-heading" className="space-y-2">
      <h2 id="events-heading" className="text-sm font-semibold">
        History
      </h2>
      <ol className="space-y-1 text-xs">
        {events.data.map((event) => {
          return (
            <li key={event.id} className="flex flex-wrap gap-x-2">
              <span className="w-36 shrink-0 text-muted-foreground tabular-nums">
                {moment(event.at)}
              </span>
              <span>
                <strong className="font-medium">
                  {event.actor_name ?? (event.actor_kind === "service" ? "A script" : "System")}
                </strong>{" "}
                {say(event.kind, event.detail, event.subject_name)}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

export function CasePage() {
  const { id } = useParams<{ id: string }>();
  const caseId = decodeURIComponent(id);
  const detail = useCase(caseId);
  const session = useSession();
  const me = session.data?.user?.id;
  const member = session.data?.user?.role === "member";
  const [adding, setAdding] = useState(false);
  const [conflicting, setConflicting] = useState(false);
  const [closing, setClosing] = useState(false);
  const [leftCase, setLeftCase] = useState(false);

  const back = (
    <Button variant="ghost" size="sm" asChild className="-ml-2 text-muted-foreground">
      <Link href={member ? "/" : "/cases"}>
        <ArrowLeft data-icon="inline-start" />
        {member ? "Your assignments" : "Cases"}
      </Link>
    </Button>
  );

  if (leftCase)
    return (
      <main className="mx-auto w-full max-w-[1000px] flex-1 space-y-3 px-4 py-6 sm:px-6">
        {back}
        <h1 className="text-lg font-semibold">Your conflict of interest is recorded</h1>
        <p className="text-sm text-muted-foreground">
          You are no longer part of this case, and it is gone from your assignments. The case&apos;s
          coordinators see that you declared a conflict, and your note if you left one.
        </p>
      </main>
    );
  if (detail.isPending)
    return <main className="mx-auto w-full max-w-[1000px] flex-1 px-4 py-6 sm:px-6">{back}</main>;
  if (detail.isError || detail.data.sight === "none")
    return (
      <main className="mx-auto w-full max-w-[1000px] flex-1 space-y-3 px-4 py-6 sm:px-6">
        {back}
        <h1 className="text-lg font-semibold">This case is not available</h1>
        <p className="text-sm text-muted-foreground">
          It does not exist, or you are not part of it.
        </p>
      </main>
    );

  const data = detail.data;
  const open = data.state === "open";
  const declareFirst = data.sight === "declare_first";
  const declared = new Set((data.declarations ?? []).map((one) => one.user_id));
  const stageNames = new Map(data.stages.map((one) => [one.idx, one.name]));
  return (
    <main className="mx-auto w-full max-w-[1000px] flex-1 space-y-6 px-4 py-6 sm:px-6">
      {back}
      <header className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-xl font-semibold tracking-tight">{data.title}</h1>
          {open ? (
            <Badge variant="secondary">Open</Badge>
          ) : (
            <Badge variant="outline">Closed{data.outcome ? `: ${data.outcome}` : ""}</Badge>
          )}
        </div>
        <p className="text-sm text-muted-foreground">
          {data.candidate_id && !member ? (
            <Link
              className="underline-offset-2 hover:underline"
              href={`/candidates/${encodeURIComponent(data.candidate_id)}`}
            >
              {data.candidate_name}
            </Link>
          ) : (
            data.candidate_name
          )}
          {" · "}
          {data.template_name} (version {data.template_number})
          {data.position_ref ? ` · ${data.position_ref}` : ""} · opened {day(data.opened_at)}
        </p>
      </header>

      {declareFirst && <Declare detail={data} onConflict={() => setLeftCase(true)} />}

      {data.needs_coordinator && data.manages && (
        <p className="rounded-lg border border-amber-300 bg-amber-50/60 p-3 text-sm dark:border-amber-700/60 dark:bg-amber-950/20">
          This case has no coordinator: its coordinator declared a conflict of interest. Assign
          someone as coordinator to carry it on.
        </p>
      )}

      {data.manages && open && (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setAdding(true)}>
            <UserPlus data-icon="inline-start" />
            Assign someone
          </Button>
          <Button variant="outline" onClick={() => setConflicting(true)}>
            Record a conflict
          </Button>
          <Button variant="outline" onClick={() => setClosing(true)}>
            Close case
          </Button>
        </div>
      )}

      {!declareFirst && (
        <Recuse caseId={data.id} candidate={data.candidate_name} onDone={() => setLeftCase(true)} />
      )}

      <section aria-labelledby="stages-heading" className="space-y-3">
        <h2 id="stages-heading" className="text-sm font-semibold">
          Stages
        </h2>
        {data.stages.map((stage) => {
          const people = data.assignments.filter((one) => one.stage_idx === stage.idx);
          return (
            <article key={stage.idx} className="rounded-lg border p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="font-medium">
                  {stage.idx + 1}. {stage.name}
                </h3>
                <span className="text-xs text-muted-foreground">
                  {stage.state === "waiting" ? "Not started" : stage.state}
                </span>
              </div>
              {stage.description && (
                <p className="mt-1 text-sm text-muted-foreground">{stage.description}</p>
              )}
              <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
                {describeRules(stage.rules).map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
              <ul className="mt-3 divide-y border-t">
                {people.map((one) => (
                  <Person
                    key={one.id}
                    one={one}
                    manages={data.manages}
                    open={open}
                    caseId={data.id}
                    me={me}
                    owes={data.manages && !declared.has(one.user_id)}
                  />
                ))}
                {people.length === 0 && (
                  <li className="py-1.5 text-sm text-muted-foreground">No one assigned yet.</li>
                )}
              </ul>
            </article>
          );
        })}
      </section>

      {!declareFirst && (
        <section aria-labelledby="coordinators-heading" className="space-y-1">
          <h2 id="coordinators-heading" className="text-sm font-semibold">
            Coordinators
          </h2>
          <ul className="divide-y">
            {data.assignments
              .filter((one) => one.role === "coordinator")
              .map((one) => (
                <Person
                  key={one.id}
                  one={one}
                  manages={data.manages}
                  open={open}
                  caseId={data.id}
                  me={me}
                />
              ))}
          </ul>
        </section>
      )}

      {data.manages && (data.declarations ?? []).length > 0 && (
        <section aria-labelledby="declarations-heading" className="space-y-2">
          <h2 id="declarations-heading" className="text-sm font-semibold">
            Conflict-of-interest declarations
          </h2>
          <ul className="space-y-1 text-sm">
            {(data.declarations ?? []).map((one) => (
              <li key={one.user_id} className="flex flex-wrap items-baseline gap-x-2">
                <span>{one.user_name}</span>
                {one.conflict ? (
                  <Badge variant="destructive">
                    Conflict{one.kind === "entered" ? " (recorded by a coordinator)" : ""}
                  </Badge>
                ) : (
                  <Badge variant="outline">No conflict</Badge>
                )}
                {one.note && <span className="text-xs text-muted-foreground">{one.note}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {data.manages && <Events id={data.id} stageNames={stageNames} />}

      {data.manages && (
        <>
          <AddPerson detail={data} open={adding} onClose={() => setAdding(false)} />
          <EnterConflict detail={data} open={conflicting} onClose={() => setConflicting(false)} />
          <CloseCase detail={data} open={closing} onClose={() => setClosing(false)} />
        </>
      )}
    </main>
  );
}
