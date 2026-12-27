"use client";

// A coordinator's controls for one stage: open it, close it, skip it, reopen it. Each is a
// confirmation that says plainly what happens and what can never be undone, because a reveal and
// an early close are permanent.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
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
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

type StageWork = components["schemas"]["StageWork"];
type Action = "open" | "close" | "skip" | "reopen";

export interface StageSummary {
  caseId: string;
  idx: number;
  name: string;
  reveal: components["schemas"]["Reveal"];
  quorum?: number | null;
  evaluators: number;
  submitted?: number | null;
  rosterSize?: number | null;
  /** `closed` or `closed_early`, when the stage can be closed now. */
  close?: string | null;
}

function useStageAction(summary: StageSummary, onDone: () => void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ action, body }: { action: Action; body: Record<string, unknown> }) => {
      const params = { path: { case_id: summary.caseId, idx: summary.idx } };
      switch (action) {
        case "open":
          return unwrap(
            await api.POST("/cases/{case_id}/stages/{idx}/open", {
              params,
              body: body as components["schemas"]["Opening"],
            }),
          );
        case "close":
          return unwrap(
            await api.POST("/cases/{case_id}/stages/{idx}/close", {
              params,
              body: body as components["schemas"]["StageClosing"],
            }),
          );
        case "skip":
          return unwrap(
            await api.POST("/cases/{case_id}/stages/{idx}/skip", {
              params,
              body: body as components["schemas"]["Reasoned"],
            }),
          );
        case "reopen":
          return unwrap(
            await api.POST("/cases/{case_id}/stages/{idx}/reopen", {
              params,
              body: body as components["schemas"]["Reasoned"],
            }),
          );
      }
    },
    onSuccess: (work: StageWork) => {
      client.setQueryData(["stage", summary.caseId, summary.idx], work);
      void client.invalidateQueries({ queryKey: ["case", summary.caseId] });
      void client.invalidateQueries({ queryKey: ["case-events", summary.caseId] });
      void client.invalidateQueries({ queryKey: ["assignments-mine"] });
      onDone();
    },
    onError: (error) => toast.error(error.message),
  });
}

/** The local date and time a week from now, on the hour, as a datetime-local input wants it. */
function inAWeek(): string {
  const at = new Date(Date.now() + 7 * 24 * 3600 * 1000);
  at.setMinutes(0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:00`;
}

export function StageAction({
  summary,
  action,
  open,
  onClose,
}: {
  summary: StageSummary;
  action: Action | null;
  open: boolean;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [deadline, setDeadline] = useState(summary.reveal === "deadline" ? inAWeek() : "");
  const run = useStageAction(summary, () => {
    setReason("");
    onClose();
  });
  if (action === null) return null;
  const sealed = summary.reveal === "sealed";
  const early = action === "close" && summary.close === "closed_early";
  const needsReason = action === "skip" || action === "reopen" || early;
  const ready =
    !run.isPending &&
    (!needsReason || reason.trim().length > 0) &&
    (action !== "open" || summary.reveal !== "deadline" || deadline !== "");
  const submittedLine =
    summary.submitted != null && summary.rosterSize != null
      ? `${summary.submitted} of ${summary.rosterSize} evaluators have submitted.`
      : "";

  const copy: Record<Action, { title: string; body: React.ReactNode; confirm: string }> = {
    open: {
      title: `Open “${summary.name}” for evaluation`,
      body: (
        <>
          <p>
            Evaluators can start writing. Opening fixes who evaluates:{" "}
            <strong>
              {summary.evaluators} evaluator{summary.evaluators === 1 ? "" : "s"}
            </strong>
            . From then on an evaluator can only be <em>replaced</em>, with a reason, never added.
          </p>
          {summary.reveal === "deadline" && (
            <p>Evaluations are revealed at the deadline, with whatever is in by then.</p>
          )}
        </>
      ),
      confirm: "Open for evaluation",
    },
    close: {
      title: early
        ? `${sealed ? "Close" : "Reveal"} “${summary.name}” early`
        : `${sealed ? "Close" : "Reveal"} “${summary.name}”`,
      body: early ? (
        <>
          <p>
            {submittedLine} {sealed ? "Closing" : "Revealing"} now is permanent, and the stage will
            say <strong>{sealed ? "closed" : "revealed"} early</strong>, with that count, for good.
          </p>
          <p>Anyone who has not submitted can still do so later, marked as after the reveal.</p>
        </>
      ) : (
        <p>
          {submittedLine} The quorum of {summary.quorum} is in.{" "}
          {sealed
            ? "The decider and observers will read the evaluations; evaluators never read each other's."
            : "Everyone on the stage will read every evaluation. This cannot be undone."}
        </p>
      ),
      confirm: early ? (sealed ? "Close early" : "Reveal early") : sealed ? "Close" : "Reveal",
    },
    skip: {
      title: `Skip “${summary.name}”`,
      body: <p>Nobody evaluates in this stage, and the next one can open. The reason is kept.</p>,
      confirm: "Skip stage",
    },
    reopen: {
      title: `Reopen “${summary.name}”`,
      body: (
        <p>
          The stage goes back to discussion and a new decision. Submitted evaluations stay exactly
          as they are; the current decision stays on record, marked as superseded.
        </p>
      ),
      confirm: "Reopen stage",
    },
  };
  const { title, body, confirm } = copy[action];
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-2 text-sm text-muted-foreground">{body}</div>
          </DialogDescription>
        </DialogHeader>
        <form
          id={`stage-${action}`}
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (!ready) return;
            const body: Record<string, unknown> =
              action === "open"
                ? { deadline: deadline ? new Date(deadline).toISOString() : null }
                : { reason: reason.trim() || null };
            run.mutate({ action, body });
          }}
        >
          {action === "open" && (
            <div className="space-y-1.5">
              <Label htmlFor="stage-deadline">
                Stage deadline{summary.reveal === "deadline" ? "" : " (optional)"}
              </Label>
              <Input
                id="stage-deadline"
                type="datetime-local"
                value={deadline}
                required={summary.reveal === "deadline"}
                onChange={(event) => setDeadline(event.target.value)}
                className="h-9 w-[16rem]"
              />
              <p className="text-xs text-muted-foreground">In your time zone.</p>
            </div>
          )}
          {needsReason && (
            <div className="space-y-1.5">
              <Label htmlFor={`stage-reason-${action}`}>Reason</Label>
              <Textarea
                id={`stage-reason-${action}`}
                value={reason}
                maxLength={1000}
                required
                onChange={(event) => setReason(event.target.value)}
                placeholder={
                  action === "reopen"
                    ? "For example: a new reference letter arrived."
                    : action === "skip"
                      ? "For example: the candidate was already interviewed for another post."
                      : "For example: one evaluator is unreachable and the deadline has passed."
                }
              />
              <p className="text-xs text-muted-foreground">
                Seen by the people on this stage and the coordinators.
              </p>
            </div>
          )}
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            form={`stage-${action}`}
            variant={early ? "destructive" : "default"}
            disabled={!ready}
          >
            {run.isPending && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            {confirm}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The buttons a coordinator sees for a stage, and the dialog behind each. */
export function StageControls({
  summary,
  allowed,
  size = "sm",
}: {
  summary: StageSummary;
  allowed: { open: boolean; close?: string | null; skip: boolean; reopen: boolean };
  size?: "sm" | "default";
}) {
  const [action, setAction] = useState<Action | null>(null);
  const sealed = summary.reveal === "sealed";
  const buttons: { action: Action; label: string; variant: "default" | "outline" }[] = [];
  if (allowed.open)
    buttons.push({ action: "open", label: "Open for evaluation", variant: "default" });
  if (allowed.close)
    buttons.push({
      action: "close",
      label:
        allowed.close === "closed_early"
          ? sealed
            ? "Close early…"
            : "Reveal early…"
          : sealed
            ? "Close"
            : "Reveal",
      variant: allowed.close === "closed" ? "default" : "outline",
    });
  if (allowed.skip) buttons.push({ action: "skip", label: "Skip", variant: "outline" });
  if (allowed.reopen) buttons.push({ action: "reopen", label: "Reopen…", variant: "outline" });
  if (buttons.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {buttons.map((one) => (
        <Button
          key={one.action}
          size={size}
          variant={one.variant}
          onClick={() => setAction(one.action)}
        >
          {one.label}
        </Button>
      ))}
      <StageAction
        key={action ?? "none"}
        summary={{ ...summary, close: allowed.close }}
        action={action}
        open={action !== null}
        onClose={() => setAction(null)}
      />
    </div>
  );
}
