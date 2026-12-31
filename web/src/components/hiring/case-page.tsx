"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowRight,
  LoaderCircle,
  Lock,
  LockOpen,
  ShieldAlert,
  Trash2,
  TriangleAlert,
  UserPlus,
  UserX,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";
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
import { Checkbox } from "@/components/ui/checkbox";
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
import { EraseDialog } from "@/components/erasure/erase-dialog";
import { HeldBadge, HoldDialog, useHoldsOn } from "@/components/erasure/hold-dialog";
import { cn } from "cn";
import { IndependenceWarning, OtherCasesNote } from "./independence";
import { DeleteCaseDialog } from "./delete-case";
import { StageControls } from "./stage-controls";
import {
  day,
  describeRules,
  moment,
  MY_EVALUATION,
  revealedLine,
  ROLE_HINT,
  sentence,
  ROLE_LABEL,
  STAGE_STATE,
  STAGE_TONE,
  type CaseRole,
  type MyEvaluation,
} from "./words";

type CaseDetail = components["schemas"]["CaseDetail"];
type Assignment = components["schemas"]["AssignmentView"];
type StageView = components["schemas"]["StageView"];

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
  const [replaces, setReplaces] = useState("");
  const [reason, setReason] = useState("");
  const chosen = detail.stages.find((one) => String(one.idx) === stage);
  // Once a stage has opened its evaluators are fixed, until its decision: one can only take the
  // place of one who left -- someone on the roster when it opened, or who replaced such a person
  // -- and each place is refilled from its latest holder. The API checks the same.
  const replacing =
    role === "evaluator" && (chosen?.state === "evaluating" || chosen?.state === "revealed");
  const replaceable = replacing
    ? detail.assignments.filter(
        (one) =>
          one.role === "evaluator" &&
          one.stage_idx === chosen.idx &&
          one.removed_at &&
          chosen.opened_at &&
          (one.replaces || one.assigned_at <= chosen.opened_at) &&
          one.removed_at >= chosen.opened_at &&
          !detail.assignments.some((other) => other.replaces === one.id),
      )
    : [];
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
            replaces: replacing ? replaces || null : null,
            reason: replacing ? reason.trim() || null : null,
          },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(["case", detail.id], updated);
      void client.invalidateQueries({ queryKey: ["case-events", detail.id] });
      setUserId("");
      setReplaces("");
      setReason("");
      onClose();
    },
    onError: (error) => toast.error(error.message),
  });
  const people = (users.data ?? []).filter((one) => one.active);
  const ready = userId && (!replacing || (replaces && reason.trim()));
  // Before assigning an evaluator: would they be independent? What cvscan has already shown them
  // that this stage withholds, so the coordinator decides knowing it.
  const preview = useQuery({
    queryKey: ["independence", detail.id, stage, userId],
    queryFn: async () =>
      unwrap(
        await api.GET("/cases/{case_id}/stages/{idx}/independence", {
          params: { path: { case_id: detail.id, idx: Number(stage) }, query: { user_id: userId } },
        }),
      ),
    enabled: open && role === "evaluator" && Boolean(userId),
    // Asked afresh each time: what someone has been shown changes, and a remembered answer must
    // not stand in for this one.
    staleTime: 0,
    gcTime: 0,
  });
  // Any part: a part here and one in another open case about the same person can pull apart.
  const elsewhere = useQuery({
    queryKey: ["other-cases", detail.id, userId],
    queryFn: async () =>
      unwrap(
        await api.GET("/cases/{case_id}/other-cases", {
          params: { path: { case_id: detail.id }, query: { user_id: userId } },
        }),
      ),
    enabled: open && Boolean(userId),
    staleTime: 0,
    gcTime: 0,
  });
  const chosenName = people.find((one) => one.id === userId)?.name ?? "This person";
  // The checks are what the form is for: assigning waits for them. One that fails says so, and
  // assigning then takes a deliberate choice; no warning never stands in for a check that failed.
  const checks = role === "evaluator" ? [preview, elsewhere] : [elsewhere];
  const checking =
    Boolean(userId) && checks.some((one) => one.isPending || one.isFetching || one.isPaused);
  const failed = Boolean(userId) && !checking && checks.some((one) => one.isError);
  const choice = `${userId}|${role}|${stage}`;
  const [uncheckedFor, setUncheckedFor] = useState("");
  const settled = !checking && (!failed || uncheckedFor === choice);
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
            if (ready && settled && !add.isPending) add.mutate();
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
          {replacing && (
            <div className="space-y-3 rounded-md border border-amber-300 bg-amber-50/60 p-3 dark:border-amber-700/60 dark:bg-amber-950/20">
              <p className="text-sm">
                This stage has opened, so its evaluators are fixed. Someone can join only to replace
                an evaluator who left, and never someone who already had a part in the stage. The
                replacement is shown to everyone on the stage
                {chosen?.state === "revealed"
                  ? ". They read the others' evaluations only once they have submitted their own."
                  : "."}
              </p>
              {replaceable.length === 0 ? (
                <p className="text-sm text-muted-foreground">No evaluator place is open.</p>
              ) : (
                <>
                  <div className="space-y-1.5">
                    <Label htmlFor="assign-replaces">Replaces</Label>
                    <Select value={replaces} onValueChange={setReplaces}>
                      <SelectTrigger id="assign-replaces" className="w-full">
                        <SelectValue placeholder="Choose who left" />
                      </SelectTrigger>
                      <SelectContent>
                        {replaceable.map((one) => (
                          <SelectItem key={one.id} value={one.id}>
                            {one.user_name}
                            {one.remove_reason ? ` · ${one.remove_reason}` : ""}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="assign-reason">Reason</Label>
                    <Textarea
                      id="assign-reason"
                      value={reason}
                      maxLength={1000}
                      onChange={(event) => setReason(event.target.value)}
                    />
                  </div>
                </>
              )}
            </div>
          )}
          {role === "evaluator" && preview.data && (
            <IndependenceWarning notes={preview.data} who={chosenName} />
          )}
          {elsewhere.data && <OtherCasesNote overlap={elsewhere.data} who={chosenName} />}
          {checking && (
            <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
              <LoaderCircle className="size-3.5 animate-spin" aria-hidden />
              Checking what cvscan has shown {chosenName} and their other cases…
            </p>
          )}
          {failed && !checking && (
            <div role="alert" className="space-y-2 rounded-md border border-amber-400 p-3 text-sm">
              <p className="font-medium">
                Could not check whether {chosenName} would be independent here.
              </p>
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => checks.forEach((one) => one.isError && one.refetch())}
                >
                  Try again
                </Button>
                <Label className="flex items-center gap-2 text-xs font-normal">
                  <Checkbox
                    checked={uncheckedFor === choice}
                    onCheckedChange={(next) => setUncheckedFor(next === true ? choice : "")}
                  />
                  Assign without the check
                </Label>
              </div>
            </div>
          )}
          <p className="text-xs text-muted-foreground">{ROLE_HINT[role]}</p>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="add-person" disabled={!ready || !settled || add.isPending}>
            {replacing ? "Replace" : "Assign"}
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
  started = false,
}: {
  one: Assignment;
  manages: boolean;
  open: boolean;
  caseId: string;
  me: string | undefined;
  /** Shown to coordinators: assigned, and not yet asked-and-answered about conflicts. */
  owes?: boolean;
  /** Their stage has opened: a removal then needs a reason, and leaves a gap the stage shows. */
  started?: boolean;
}) {
  const client = useQueryClient();
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const remove = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.DELETE("/assignments/{assignment_id}", {
          params: {
            path: { assignment_id: one.id },
            query: { reason: reason.trim() || null },
          },
        }),
      ),
    onSuccess: (updated) => {
      client.setQueryData(["case", caseId], updated);
      void client.invalidateQueries({ queryKey: ["case-events", caseId] });
      setAsking(false);
      setReason("");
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
      {owes && !removed && open && (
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
          onClick={() => (started ? setAsking(true) : remove.mutate())}
        >
          <Trash2 />
        </Button>
      )}
      {started && (
        <Dialog open={asking} onOpenChange={setAsking}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Remove {one.user_name}?</DialogTitle>
              <DialogDescription>
                {one.role === "evaluator"
                  ? "The stage has opened. Removing an evaluator who has not submitted leaves a gap: the stage cannot reveal on its own until you replace them, or you close it early. Someone who has submitted cannot be removed."
                  : "The stage has opened. The removal and its reason stay on the record."}
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-1.5">
              <Label htmlFor={`remove-reason-${one.id}`}>Reason</Label>
              <Textarea
                id={`remove-reason-${one.id}`}
                value={reason}
                maxLength={500}
                onChange={(event) => setReason(event.target.value)}
                placeholder="For example: has not responded for two weeks."
              />
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setAsking(false)}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                disabled={!reason.trim() || remove.isPending}
                onClick={() => remove.mutate()}
              >
                Remove
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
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
      case "case.ended":
        return detail.how === "erasure"
          ? "ended the case, with no outcome, when the candidate asked to be forgotten"
          : "ended the case, with no outcome";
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
      case "assignment.replaced":
        return `brought in ${part} as a replacement`;
      case "stage.opened":
        return `opened ${stage ?? "a stage"} with ${String(detail.roster ?? "?")} evaluators`;
      case "stage.revealed":
      case "stage.closed": {
        const how =
          revealedLine(
            String(detail.how ?? ""),
            detail.submitted as number,
            detail.roster as number,
            kind === "stage.closed",
          ) ?? "";
        // "Revealed when every evaluator had submitted." -> "revealed Interview when every …"
        return `${how.replace(/^(Revealed|Closed)/, (verb) => `${verb.toLowerCase()} ${stage ?? "a stage"}`).replace(/\.$/, "")}`;
      }
      case "stage.skipped":
        return `skipped ${stage ?? "a stage"}`;
      case "stage.decided":
        return `recorded the decision for ${stage ?? "a stage"}: ${String(detail.outcome ?? "")}`;
      case "stage.reopened":
        return `reopened ${stage ?? "a stage"}`;
      case "evaluation.submitted":
        return `submitted an evaluation in ${stage ?? "a stage"}${detail.after_reveal ? ", after the reveal" : ""}`;
      case "evaluation.amended":
        return `amended their evaluation in ${stage ?? "a stage"}`;
      case "evaluations.read_early":
        return `read ${String(detail.count ?? "")} evaluation(s) in ${stage ?? "a stage"} before the reveal`;
      case "comment.posted":
        return `posted in the discussion of ${stage ?? "a stage"}`;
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
                  {event.actor_name ??
                    (event.actor_kind === "service"
                      ? "A script"
                      : event.actor_kind === "system"
                        ? "Automatically:"
                        : "System")}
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

function StageCard({
  stage,
  detail,
  me,
  declared,
}: {
  stage: StageView;
  detail: CaseDetail;
  me: string | undefined;
  declared: Set<string>;
}) {
  const open = detail.state === "open";
  const people = detail.assignments.filter((one) => one.stage_idx === stage.idx);
  const active = people.filter((one) => !one.removed_at);
  const evaluators = active.filter((one) => one.role === "evaluator").length;
  const started = stage.state !== "waiting";
  const sealed = stage.rules.reveal === "sealed";
  const stamp = revealedLine(
    stage.revealed_how,
    stage.revealed_submitted,
    stage.roster_size,
    sealed,
  );
  const href = `/cases/${encodeURIComponent(detail.id)}/stages/${stage.idx}`;
  return (
    <article className="space-y-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-medium">
          {stage.idx + 1}. {stage.name}
        </h3>
        <Badge
          variant="outline"
          className={cn("font-medium", STAGE_TONE[stage.state as keyof typeof STAGE_TONE])}
        >
          {STAGE_STATE[stage.state as keyof typeof STAGE_STATE] ?? stage.state}
        </Badge>
        {stage.mine && (
          <Badge
            variant={stage.mine === "to_do" || stage.mine === "draft" ? "default" : "secondary"}
            className="font-normal"
          >
            You: {MY_EVALUATION[stage.mine as MyEvaluation].toLowerCase()}
          </Badge>
        )}
        {stage.readable && (
          <Button size="sm" variant="ghost" asChild className="ml-auto">
            <Link href={href}>
              {stage.mine === "to_do" || stage.mine === "draft" ? "Evaluate" : "Go to stage"}
              <ArrowRight data-icon="inline-end" />
            </Link>
          </Button>
        )}
      </div>
      {stage.description && <p className="text-sm text-muted-foreground">{stage.description}</p>}
      <p className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground tabular-nums">
        {stage.submitted != null && stage.roster_size != null && (
          <span>
            {stage.submitted} of {stage.roster_size} submitted
          </span>
        )}
        {stage.deadline && <span>Stage deadline {moment(stage.deadline)}</span>}
        {stamp && <span>{stamp}</span>}
        {stage.outcome && (
          <span>
            Decision:{" "}
            <strong className="font-medium text-foreground">{sentence(stage.outcome)}</strong>
          </span>
        )}
      </p>
      {stage.needs_intervention.map((line) => (
        <p
          key={line}
          className="flex items-start gap-1.5 rounded-md border border-amber-300 bg-amber-50/60 p-2 text-sm dark:border-amber-700/60 dark:bg-amber-950/20"
        >
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {line}
        </p>
      ))}
      <details className="group text-xs text-muted-foreground">
        <summary className="cursor-pointer font-medium select-none">Rules of this stage</summary>
        <ul className="mt-1.5 list-disc space-y-0.5 pl-4">
          {describeRules(stage.rules).map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </details>
      <ul className="divide-y border-t">
        {people
          .filter((one) => !one.removed_at || detail.manages)
          .map((one) => (
            <Person
              key={one.id}
              one={one}
              manages={detail.manages && stage.state !== "decided" && stage.state !== "skipped"}
              open={open}
              caseId={detail.id}
              me={me}
              owes={detail.manages && !declared.has(one.user_id)}
              started={started}
            />
          ))}
        {people.length === 0 && (
          <li className="py-1.5 text-sm text-muted-foreground">No one assigned yet.</li>
        )}
      </ul>
      {detail.manages && open && (
        <StageControls
          summary={{
            caseId: detail.id,
            idx: stage.idx,
            name: stage.name,
            reveal: stage.rules.reveal,
            quorum: stage.rules.quorum,
            evaluators,
            submitted: stage.submitted,
            rosterSize: stage.roster_size,
          }}
          allowed={{
            open: stage.state === "waiting",
            skip: stage.state === "waiting",
            reopen: stage.state === "decided",
            // Closing early needs the counts and the reason in front of the coordinator: it lives
            // on the stage's own page.
            close: null,
          }}
        />
      )}
      {detail.manages && open && stage.state === "evaluating" && (
        <p className="text-xs text-muted-foreground">
          To reveal before the stage&apos;s rule does,{" "}
          <Link href={href} className="font-medium text-foreground underline underline-offset-2">
            go to the stage
          </Link>
          .
        </p>
      )}
    </article>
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
  const [holding, setHolding] = useState<"place" | "release" | null>(null);
  const [erasing, setErasing] = useState(false);
  const [minimising, setMinimising] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const router = useRouter();
  const admin = session.data?.user?.role === "admin";
  const holds = useHoldsOn({ case: caseId }, admin);
  const held = Boolean(holds.data?.length);

  const back = (
    <Button variant="ghost" size="sm" asChild className="-ml-2 text-muted-foreground">
      <Link href={member ? "/" : "/cases"}>
        <ArrowLeft data-icon="inline-start" />
        {member ? "Your assignments" : "Cases"}
      </Link>
    </Button>
  );

  // At the same place in every branch below (`framed`), so the erasure's result survives the case
  // being minimised underneath it; the case shows again, minimised, once the dialog is closed.
  const eraseDialog = admin ? (
    <EraseDialog
      open={erasing}
      onOpenChange={(open) => {
        setErasing(open);
        if (!open) setMinimising(false);
      }}
      initial={{ candidates: [], cases: [caseId] }}
      onErased={() => setMinimising(true)}
    />
  ) : null;
  const framed = (page: ReactNode) => (
    <>
      {page}
      {eraseDialog}
    </>
  );

  if (minimising)
    return framed(
      <main className="mx-auto w-full max-w-[1000px] flex-1 px-4 py-6 text-sm text-muted-foreground sm:px-6">
        {back}
        <p className="pt-3">This case was minimised.</p>
      </main>,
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
    return framed(
      <main className="mx-auto w-full max-w-[1000px] flex-1 px-4 py-6 sm:px-6">{back}</main>,
    );
  if (detail.isError || detail.data.sight === "none")
    return framed(
      <main className="mx-auto w-full max-w-[1000px] flex-1 space-y-3 px-4 py-6 sm:px-6">
        {back}
        <h1 className="text-lg font-semibold">This case is not available</h1>
        <p className="text-sm text-muted-foreground">
          It does not exist, or you are not part of it.
        </p>
      </main>,
    );

  const data = detail.data;
  const open = data.state === "open";
  const declareFirst = data.sight === "declare_first";
  const declared = new Set((data.declarations ?? []).map((one) => one.user_id));
  const stageNames = new Map(data.stages.map((one) => [one.idx, one.name]));
  return framed(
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
          {data.minimised && <Badge variant="outline">Minimised</Badge>}
          <HeldBadge holds={holds.data} />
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
            data.candidate_name || "Candidate removed"
          )}
          {" · "}
          {data.template_name} (version {data.template_number})
          {data.position_ref ? ` · ${data.position_ref}` : ""} · opened {day(data.opened_at)}
        </p>
      </header>

      {data.minimised && (
        <p
          className="rounded-lg border bg-muted/40 p-3 text-sm text-muted-foreground"
          data-testid="minimised-note"
        >
          {data.minimised === "request"
            ? "The candidate asked to be forgotten, so this case was minimised: who they were, every note, comment and rationale are gone. The form's scores, the outcome and the dates remain, so the decision can still be accounted for."
            : "This case passed its retention period and was minimised: who the candidate was, every note, comment and rationale are gone. The form's scores, the outcome and the dates remain."}
        </p>
      )}

      {admin && (
        <div className="flex flex-wrap gap-2">
          {!data.minimised && (
            <Button variant="outline" size="sm" onClick={() => setHolding("place")}>
              <Lock data-icon="inline-start" />
              Place a legal hold…
            </Button>
          )}
          {!data.minimised && held && (
            <Button variant="outline" size="sm" onClick={() => setHolding("release")}>
              <LockOpen data-icon="inline-start" />
              Release a legal hold…
            </Button>
          )}
          {!data.minimised && !data.candidate_present && (
            <Button
              variant="outline"
              size="sm"
              className="text-destructive"
              disabled={held}
              onClick={() => setErasing(true)}
              title="The candidate's record is already deleted; this minimises the case on their request."
            >
              <UserX data-icon="inline-start" />
              Erase on request…
            </Button>
          )}
          <Button
            variant="outline"
            size="sm"
            className="text-destructive"
            disabled={held}
            onClick={() => setDeleting(true)}
            title={held ? "A legal hold covers this case, so it cannot be deleted." : undefined}
            data-testid="delete-case"
          >
            <Trash2 data-icon="inline-start" />
            Delete this case…
          </Button>
        </div>
      )}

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

      {!declareFirst && !data.minimised && (
        <Recuse caseId={data.id} candidate={data.candidate_name} onDone={() => setLeftCase(true)} />
      )}

      <section aria-labelledby="stages-heading" className="space-y-3">
        <h2 id="stages-heading" className="text-sm font-semibold">
          Stages
        </h2>
        {data.stages.map((stage) => (
          <StageCard key={stage.idx} stage={stage} detail={data} me={me} declared={declared} />
        ))}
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

      {admin && (
        <>
          <HoldDialog
            open={holding !== null}
            onOpenChange={(open) => !open && setHolding(null)}
            mode={holding ?? "place"}
            kind="case"
            subjectId={data.id}
            subjectName={data.title}
            covering={holds.data}
          />
          <DeleteCaseDialog
            caseId={data.id}
            title={data.title}
            open={deleting}
            onOpenChange={setDeleting}
            onDeleted={() =>
              router.replace(
                data.candidate_id && data.candidate_present
                  ? `/candidates/${encodeURIComponent(data.candidate_id)}`
                  : "/cases",
              )
            }
          />
        </>
      )}

      {data.manages && (
        <>
          <AddPerson detail={data} open={adding} onClose={() => setAdding(false)} />
          <EnterConflict detail={data} open={conflicting} onClose={() => setConflicting(false)} />
          <CloseCase detail={data} open={closing} onClose={() => setClosing(false)} />
        </>
      )}
    </main>,
  );
}
