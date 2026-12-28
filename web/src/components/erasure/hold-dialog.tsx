"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Lock } from "lucide-react";
import { useState } from "react";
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
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

export type HoldView = components["schemas"]["HoldView"];

/** The active holds covering one candidate or case. Admins only: anyone else asks nothing. */
export function useHoldsOn(subject: { candidate?: string; case?: string }, enabled: boolean) {
  return useQuery({
    queryKey: ["holds", "on", subject],
    enabled,
    queryFn: async () =>
      unwrap(
        await api.GET("/holds", {
          params: { query: { candidate_id: subject.candidate, case_id: subject.case } },
        }),
      ),
  });
}

/** "On legal hold", beside a name: admins see it; the reason stays on the Holds page. */
export function HeldBadge({ holds }: { holds: HoldView[] | undefined }) {
  if (!holds?.length) return null;
  return (
    <Badge
      variant="outline"
      className="gap-1 border-amber-600/50 text-amber-800 dark:text-amber-300"
    >
      <Lock className="size-3" />
      On legal hold
    </Badge>
  );
}

/**
 * Place a legal hold, or release one. Placing keeps a copy of what it covers as it is now (the
 * record, its documents and CV) so a later re-import cannot change the evidence; releasing
 * deletes that copy.
 *
 * What the dialog does is fixed when it opens: the action the admin chose, and -- for a release --
 * the holds covering the subject at that moment, one of which the admin picks by what it is on and
 * when it was placed. A refresh while it is open changes neither.
 */
interface HoldProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mode: "place" | "release";
  kind: "candidate" | "case";
  subjectId: string;
  subjectName: string;
  /** For a release: the active holds covering the subject (on it, or on its candidate or a case). */
  covering?: HoldView[];
}

export function HoldDialog(props: HoldProps) {
  // Mounted only while open, so the reason starts empty each time.
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      {props.open && <HoldBody {...props} />}
    </Dialog>
  );
}

function HoldBody({ onOpenChange, mode, kind, subjectId, subjectName, covering }: HoldProps) {
  const client = useQueryClient();
  // Snapshotted on open: a refresh must not swap the hold being released, or turn a release into a
  // placement, under an admin who is typing the reason.
  const [choices] = useState<HoldView[]>(() => (mode === "release" ? (covering ?? []) : []));
  const [chosen, setChosen] = useState<string | null>(() =>
    choices.length === 1 ? choices[0].id : null,
  );
  const releasing = mode === "release" ? (choices.find((one) => one.id === chosen) ?? null) : null;
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    if (mode === "release" && !releasing) return;
    setBusy(true);
    try {
      if (releasing) {
        unwrap(
          await api.POST("/holds/{hold_id}/release", {
            params: { path: { hold_id: releasing.id } },
            body: { reason: reason.trim() },
          }),
        );
        toast.success(`Hold on ${subjectName} released`);
      } else {
        unwrap(
          await api.POST("/holds", {
            body: { kind, subject_id: subjectId, reason: reason.trim() },
          }),
        );
        toast.success(`${subjectName} is on legal hold`, {
          description:
            "Nothing it covers can be deleted, erased or expired until the hold is released.",
        });
      }
      void client.invalidateQueries({ queryKey: ["holds"] });
      onOpenChange(false);
    } catch (error) {
      toast.error(mode === "release" ? "Not released" : "Hold not placed", {
        description: (error as Error).message,
      });
    } finally {
      setBusy(false);
    }
  }

  const stay = (event: Event) => busy && event.preventDefault();
  return (
    <>
      <DialogContent
        className="sm:max-w-lg"
        data-testid="hold-dialog"
        onEscapeKeyDown={stay}
        onInteractOutside={stay}
      >
        <DialogHeader>
          <DialogTitle>
            {mode === "release"
              ? `Release a legal hold covering ${subjectName}?`
              : `Place a legal hold on ${subjectName}`}
          </DialogTitle>
          <DialogDescription>
            {mode === "release"
              ? "Deleting, erasing and retention apply again once no hold covers it. The copy kept when this hold was placed is deleted."
              : kind === "case"
                ? "For a complaint, an appeal or a legal request. Nothing in this case, nor the candidate's record, can be deleted, erased or expired until the hold is released. A copy of the record as it is now is kept with the hold."
                : "For a complaint, an appeal or a legal request. Nothing about this candidate can be deleted, erased or expired until the hold is released. A copy of the record and documents as they are now is kept with the hold."}
          </DialogDescription>
        </DialogHeader>
        {mode === "release" && (
          <fieldset className="space-y-2" data-testid="hold-choices">
            <legend className="text-sm font-medium">
              {choices.length > 1 ? "Which hold" : "The hold"}
            </legend>
            {choices.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No hold covers this any more. Close this and check the Holds &amp; erasures page.
              </p>
            ) : (
              <ul className="divide-y rounded-md border">
                {choices.map((one) => (
                  <li key={one.id}>
                    <label className="flex cursor-pointer items-start gap-3 px-3 py-2 text-sm">
                      <input
                        type="radio"
                        name="hold"
                        className="mt-1 accent-primary"
                        checked={chosen === one.id}
                        disabled={busy}
                        onChange={() => setChosen(one.id)}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block font-medium">
                          {one.kind === "case" ? "Case" : "Record"}: {one.subject || "—"}
                        </span>
                        {/* The reason tells two holds on one record apart; only admins see it. */}
                        <span className="line-clamp-2 block text-muted-foreground">
                          {one.reason}
                        </span>
                        <span className="block text-xs text-muted-foreground">
                          Placed {one.placed_at.slice(0, 10)} by {one.placed_by}
                        </span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </fieldset>
        )}
        <div className="space-y-1.5">
          <Label htmlFor="hold-reason">{mode === "release" ? "Why it is released" : "Why"}</Label>
          <Textarea
            id="hold-reason"
            value={reason}
            maxLength={2000}
            rows={3}
            disabled={busy}
            placeholder={
              mode === "release"
                ? "e.g. Complaint closed 2026-12-20"
                : "e.g. Complaint received 2026-12-01, ref C-17"
            }
            onChange={(event) => setReason(event.target.value)}
          />
          <p className="text-xs text-muted-foreground">Only admins see this.</p>
        </div>
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={busy || !reason.trim() || (mode === "release" && !releasing)}
            onClick={submit}
            data-testid="hold-go"
          >
            {busy && <LoaderCircle className="animate-spin" data-icon="inline-start" />}
            {mode === "release" ? "Release the hold" : "Place the hold"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </>
  );
}
